import asyncio
import html as html_module
import re
import zipfile
from collections.abc import Awaitable
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from re import Match
from typing import Any, ClassVar
from urllib.parse import quote, urlencode

import httpx
from PIL import Image

from ..config import PluginConfig
from ..constants import COMMON_HEADER
from ..downloaders import AiohttpDownloader
from ..exception import ParseException
from ..models import (
    Author,
    Comment,
    Content,
    FileContent,
    ImageContent,
    MediaSource,
    ParseResult,
    Platform,
    SearchResult,
    SendGroup,
    StickerContent,
    TextContent,
)
from ..utils.comments import comment_media_url, parse_comment_count
from ..utils.cookie import CookieJar
from ..utils.url import is_trusted_https_url
from .base import BaseParser, handle

PIXIV_BASE = "https://www.pixiv.net"
PIXIV_THUMBNAIL_HOSTS = ("i.pximg.net",)
PIXIV_PREVIEW_HOSTS = (*PIXIV_THUMBNAIL_HOSTS, "s.pximg.net")
PIXIV_TIMEZONE = timezone(timedelta(hours=9))
PIXIV_IMG_HEADERS: dict[str, str] = {
    "Referer": f"{PIXIV_BASE}/",
    "User-Agent": COMMON_HEADER["User-Agent"],
}


class PixivAPI:
    """Pixiv api"""

    def __init__(
        self,
        cookiejar: CookieJar,
        proxy: str | None,
        timeout: float,
    ) -> None:
        self._proxy = proxy
        self._timeout = timeout
        self._headers: dict[str, str] = {
            "Referer": f"{PIXIV_BASE}/",
            "User-Agent": COMMON_HEADER["User-Agent"],
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        }
        if cookiejar.cookies_str:
            self._headers["Cookie"] = cookiejar.cookies_str
        self._client: httpx.AsyncClient | None = None

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                proxy=self._proxy,
                follow_redirects=True,
                timeout=self._timeout,
                headers=self._headers,
            )
        return self._client

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def _get(self, path: str) -> Any:
        url = f"{PIXIV_BASE}{path}"
        try:
            resp = await self.client.get(url)
        except httpx.HTTPError as e:
            raise ParseException(f"Pixiv API 请求失败: {e}") from e
        if resp.status_code != 200:
            raise ParseException(f"Pixiv API 返回 HTTP {resp.status_code}")
        try:
            data = resp.json()
        except ValueError as exc:
            raise ParseException("Pixiv API 返回了无效的 JSON") from exc
        if not isinstance(data, dict):
            raise ParseException("Pixiv API 返回了无效的响应")
        if data.get("error"):
            msg = data.get("message", "未知错误")
            raise ParseException(f"Pixiv API 错误: {msg}")
        if "body" not in data:
            raise ParseException("Pixiv API 响应缺少 body")
        return data["body"]

    async def get_raw(self, url: str) -> httpx.Response:
        """直接 GET（用于获取 HTML 页面）"""
        return await self.client.get(url)

    # ---- 作品 ----

    async def search_artworks(self, keyword: str, page: int) -> list[Any]:
        """Request a page of all-ages works from Pixiv's web search.

        Args:
            keyword: Search tags.
            page: One-based Pixiv result page.

        Returns:
            Raw illustration, manga, and ugoira search entries.

        Raises:
            ParseException: The request failed or the result list is missing.
        """
        tag = quote(keyword, safe="")
        if tag in {".", ".."}:
            tag = tag.replace(".", "%2E")
        query = urlencode(
            {
                "word": keyword,
                "order": "date_d",
                "mode": "safe",
                "p": page,
                "s_mode": "s_tag",
                "type": "all",
            }
        )
        body = await self._get(f"/ajax/search/artworks/{tag}?{query}")
        match body:
            case {"illustManga": {"data": list(rows)}}:
                return rows
            case _:
                raise ParseException("Pixiv API 返回了无效的作品搜索结果")

    async def get_illust_detail(self, pid: str) -> dict[str, Any]:
        return await self._get(f"/ajax/illust/{pid}")  # type: ignore[return-value]

    async def get_pages(self, pid: str) -> list[dict[str, Any]]:
        return await self._get(f"/ajax/illust/{pid}/pages")  # type: ignore[return-value]

    async def get_ugoira_meta(self, pid: str) -> dict[str, Any]:
        return await self._get(f"/ajax/illust/{pid}/ugoira_meta")  # type: ignore[return-value]

    async def get_ugoira_meta_safe(self, pid: str) -> dict[str, Any] | None:
        """获取动图元数据，404 或其他错误时返回 None（调用方可回退为普通插画）"""
        url = f"{PIXIV_BASE}/ajax/illust/{pid}/ugoira_meta"
        try:
            resp = await self.client.get(url)
        except httpx.HTTPError:
            return None
        if resp.status_code != 200:
            return None
        data = resp.json()
        if data.get("error"):
            return None
        return data["body"]  # type: ignore[return-value]

    # ---- 用户 ----

    async def get_user_detail(self, uid: str) -> dict[str, Any]:
        return await self._get(f"/ajax/user/{uid}")  # type: ignore[return-value]

    # ---- 小说 ----

    async def get_novel_detail(self, nid: str) -> dict[str, Any]:
        return await self._get(f"/ajax/novel/{nid}")  # type: ignore[return-value]

    async def get_comments(
        self, kind: str, level: str, params: dict[str, str | int]
    ) -> list[Any]:
        """Read an optional page of Pixiv comments.

        Args:
            kind: Pixiv's artwork or novel resource name.
            level: The roots or replies endpoint.
            params: Page and resource identifiers for that endpoint.

        Returns:
            Raw comment rows, or an empty list if the request fails.
        """
        try:
            body = await self._get(f"/ajax/{kind}/comments/{level}?{urlencode(params)}")
        except (ParseException, RecursionError):
            return []
        match body:
            case {"comments": list(rows)}:
                return rows
            case _:
                return []

    # ---- 系列 ----

    async def get_novel_series_total(self, series_id: str) -> int | None:
        """小说系列总话数：/ajax/novel/series/{id} → body.total"""
        try:
            body = await self._get(f"/ajax/novel/series/{series_id}")
            if isinstance(body, dict):
                total = body.get("total")
                if total is not None:
                    return int(total)
        except ParseException:
            pass
        return None

    async def get_manga_series_total(self, series_id: str, user_id: str) -> int | None:
        """取漫画系列总话数"""
        url = f"{PIXIV_BASE}/user/{user_id}/series/{series_id}"
        try:
            resp = await self.client.get(url)
            if resp.status_code != 200:
                return None
            match = re.search(r"(\d+)部作品", resp.text)
            if match:
                return int(match.group(1))
        except httpx.HTTPError:
            pass
        return None


class PixivHelper:
    """utils"""

    # ---- 文本格式化 ----

    @staticmethod
    def clean_html(text: str) -> str:
        text = re.sub(r"<[^>]+>", "", text)
        return html_module.unescape(text).strip()

    @staticmethod
    def format_tags(tags_data: dict[str, Any]) -> str:
        """格式化标签：#原文(翻译) 或 #原文"""
        tags = tags_data.get("tags", [])
        parts: list[str] = []
        for tag_info in tags:
            tag = tag_info.get("tag", "")
            if not tag:
                continue
            translation_obj = tag_info.get("translation")
            if isinstance(translation_obj, dict):
                translation = translation_obj.get("en", "")
            else:
                translation = translation_obj or ""
            if translation:
                parts.append(f"#{tag}({translation})")
            else:
                parts.append(f"#{tag}")
        return ", ".join(parts)

    @staticmethod
    def build_text(body: dict[str, Any]) -> str:
        description = PixivHelper.clean_html(body.get("description", ""))
        tags_text = PixivHelper.format_tags(body.get("tags", {}))
        parts: list[str] = []
        if description:
            parts.append(f"简介: {description}")
        if tags_text:
            parts.append(f"标签: {tags_text}")
        return "\n".join(parts)

    @staticmethod
    def clean_novel_text(text: str) -> str:
        text = text.replace("[newpage]", "\n\n---\n\n")
        text = re.sub(r"\[\[jumpuri:\s*([^>]+?)\s*>[^\]]*\]\]", r"\1", text)
        text = re.sub(r"\[\[rb:\s*([^>]+?)\s*>[^\]]*\]\]", r"\1", text)
        text = re.sub(r"\[\[jump:[^\]]*\]\]", "", text)
        return text

    @staticmethod
    def parse_timestamp(date_str: object) -> int | None:
        if not isinstance(date_str, str) or not date_str:
            return None
        try:
            dt = datetime.fromisoformat(date_str.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=PIXIV_TIMEZONE)
            return int(dt.timestamp())
        except (ValueError, OverflowError, OSError):
            return None

    # ---- 文件构建 ----

    @staticmethod
    def imgs_to_pdf(img_paths: list[Path], save_path: Path) -> Path:
        if not img_paths:
            raise ParseException("图片列表为空")
        images: list[Image.Image] = []
        for img_path in img_paths:
            with Image.open(img_path) as img:
                images.append(img.convert("RGB"))
        images[0].save(
            save_path,
            "PDF",
            save_all=True,
            append_images=images[1:],
        )
        return save_path

    @staticmethod
    def build_gif_sync(
        zip_path: Path, frames: list[dict[str, Any]], gif_path: Path
    ) -> None:
        images: list[Image.Image] = []
        durations: list[int] = []
        with zipfile.ZipFile(zip_path) as zf:
            for frame in frames:
                file_name = frame.get("file", "")
                delay = frame.get("delay", 100)
                if not file_name:
                    continue
                with zf.open(file_name) as f:
                    img = Image.open(f)
                    img.load()
                    images.append(img)
                    durations.append(delay)
        if not images:
            raise ParseException("动图帧提取失败")
        images[0].save(
            gif_path,
            "GIF",
            save_all=True,
            append_images=images[1:],
            duration=durations,
            loop=0,
        )


class PixivParser(BaseParser):
    """Pixiv 解析器"""

    platform: ClassVar[Platform] = Platform(name="pixiv", display_name="Pixiv")
    COMMENT_REPLY_LIMIT = 3

    def __init__(self, config: PluginConfig):
        super().__init__(config)
        self.downloader = AiohttpDownloader(
            config, headers=PIXIV_IMG_HEADERS, proxy=self.proxy
        )
        self._resources.push_async_callback(self.downloader.close)
        self.preview_downloader = AiohttpDownloader(
            config,
            headers=PIXIV_IMG_HEADERS,
            proxy=self.proxy,
            trusted_hosts=PIXIV_PREVIEW_HOSTS,
        )
        self._resources.push_async_callback(self.preview_downloader.close)
        self.mycfg = config.parser.pixiv
        self.cookiejar = CookieJar(config, self.mycfg, domain="pixiv.net")
        self.api = PixivAPI(
            cookiejar=self.cookiejar,
            proxy=self.proxy,
            timeout=self.cfg.network.common_timeout,
        )

        self._resources.push_async_callback(self.api.close)

    async def search(
        self, keyword: str, *, page: int = 1, count: int = 10
    ) -> list[SearchResult]:
        """Search all-ages artworks by tag.

        Args:
            keyword: Tags to search for.
            page: One-based Pixiv result page.
            count: Maximum number of candidates from that page.

        Returns:
            Candidates in Pixiv's search order, with parseable artwork URLs.
        """
        keyword = keyword.strip()
        if not keyword or count < 1:
            return []

        results: list[SearchResult] = []
        rows = await self.api.search_artworks(keyword, max(1, page))
        for row in rows:
            if not isinstance(row, dict) or self._nsfw_action(
                str(row.get("xRestrict"))
            ):
                continue
            pid = str(row.get("id", ""))
            title = row.get("title")
            if (
                not re.fullmatch(r"[0-9]+", pid)
                or not isinstance(title, str)
                or not title.strip()
            ):
                continue
            author = row.get("userName")
            author = author.strip() if isinstance(author, str) else ""
            thumbnail = row.get("url")
            if not isinstance(thumbnail, str) or not is_trusted_https_url(
                thumbnail, PIXIV_THUMBNAIL_HOSTS
            ):
                thumbnail = ""
            results.append(
                SearchResult(
                    platform=self.platform.name,
                    item_id=pid,
                    title=title.strip(),
                    url=f"{PIXIV_BASE}/artworks/{pid}",
                    subtitle=author,
                    thumbnail=thumbnail,
                    author=author,
                    thumbnail_via_server=bool(thumbnail),
                )
            )
            if len(results) == count:
                break
        return results

    def search_thumbnail(self, result: SearchResult) -> ImageContent | None:
        """Load a search thumbnail with Pixiv's required Referer.

        Args:
            result: Search candidate whose thumbnail should be loaded.

        Returns:
            Deferred thumbnail from Pixiv's CDN, if available.
        """
        if not is_trusted_https_url(result.thumbnail, PIXIV_THUMBNAIL_HOSTS):
            return None
        return ImageContent(
            self.preview_downloader.download(result.thumbnail, default_suffix=".jpg")
        )

    async def _fetch_comments(
        self, work_id: str, detail: dict[str, Any], *, novel: bool = False
    ) -> tuple[list[Comment], int | None]:
        limit = self.cfg.rules.max_comments or 0
        if limit <= 0 or detail.get("commentOff") in (1, "1"):
            return [], None
        total = parse_comment_count(detail.get("commentCount"))
        if total == 0:
            return [], total

        kind, id_param = ("novels", "novel_id") if novel else ("illusts", "illust_id")
        rows = await self.api.get_comments(
            kind, "roots", {id_param: work_id, "offset": 0, "limit": limit}
        )
        sticker_sources: dict[str, MediaSource] = {}

        async def read_thread(row: Any) -> Comment | None:
            comment = self._read_comment(row, sticker_sources)
            if comment is None or row.get("hasReplies") is not True:
                return comment
            comment_id = str(row.get("id", ""))
            if not re.fullmatch(r"[0-9]+", comment_id):
                return comment
            replies = await self.api.get_comments(
                kind, "replies", {"comment_id": comment_id, "page": 1}
            )
            return replace(
                comment,
                replies=tuple(
                    reply
                    for item in replies[: self.COMMENT_REPLY_LIMIT]
                    if (reply := self._read_comment(item, sticker_sources)) is not None
                ),
            )

        threads = await asyncio.gather(*(read_thread(row) for row in rows[:limit]))
        return [comment for comment in threads if comment is not None], total

    def _read_comment(
        self, row: object, sticker_sources: dict[str, MediaSource]
    ) -> Comment | None:
        if not isinstance(row, dict):
            return None

        raw_text = row.get("comment")
        text = (
            html_module.unescape(raw_text).strip() if isinstance(raw_text, str) else ""
        )
        stamp_id = parse_comment_count(row.get("stampId"))
        if not text and not stamp_id:
            return None

        body: list[TextContent | StickerContent] = []
        if stamp_id:
            if text:
                body.append(TextContent(f"{text} "))
            stamp_url = f"https://s.pximg.net/common/images/stamp/generated-stamps/{stamp_id}_s.jpg"
            if (source := sticker_sources.get(stamp_url)) is None:
                source = self.preview_downloader.download(
                    stamp_url, default_suffix=".jpg"
                )
                sticker_sources[stamp_url] = source
            body.append(StickerContent(source, "[贴纸]"))

        author = row.get("userName")
        reply_to = row.get("replyToUserName")
        avatar_url = comment_media_url(row.get("img"), PIXIV_PREVIEW_HOSTS)
        return Comment(
            author=(author.strip() or "匿名用户")
            if isinstance(author, str)
            else "匿名用户",
            text=text,
            timestamp=PixivHelper.parse_timestamp(row.get("commentDate")),
            avatar=self.preview_downloader.download(avatar_url, default_suffix=".jpg")
            if avatar_url
            else None,
            body=tuple(body),
            reply_to=reply_to.strip() if isinstance(reply_to, str) else "",
        )

    async def _build_pdf(self, img_paths_task: Awaitable[list[Path]], pid: str) -> Path:
        paths = await img_paths_task
        if not paths:
            raise ParseException("漫画图片下载失败")
        pdf_path = self.cfg.temp_dir / f"pixiv_{pid}.pdf"
        await asyncio.to_thread(PixivHelper.imgs_to_pdf, paths, pdf_path)
        return pdf_path

    async def _build_gif(self, pid: str, meta_body: dict[str, Any]) -> Path:
        zip_url = meta_body.get("originalSrc") or meta_body.get("src", "")
        if not zip_url:
            raise ParseException("动图元数据缺少 zip 地址")
        frames = meta_body.get("frames", [])
        if not frames:
            raise ParseException("动图帧数据为空")

        zip_path = await self.downloader.download(
            zip_url, file_name=f"ugoira_{pid}.zip"
        )
        gif_path = self.cfg.temp_dir / f"pixiv_{pid}.gif"
        await asyncio.to_thread(PixivHelper.build_gif_sync, zip_path, frames, gif_path)
        return gif_path

    def _nsfw_action(self, x_restrict: Any) -> str | None:
        """Block Pixiv R18 and R18G works before media downloads.

        Args:
            x_restrict: Pixiv's content restriction level. Missing or invalid
                values are treated as restricted.

        Returns:
            ``"ignore"`` for restricted content, otherwise ``None``.
        """
        try:
            restriction_level = int(x_restrict)
        except (TypeError, ValueError):
            return "ignore"
        return None if restriction_level == 0 else "ignore"

    async def _get_author(self, uid: str) -> Author:
        """获取作者信息"""
        body = await self.api.get_user_detail(uid)
        name = body.get("name", "未知作者")
        avatar_url = body.get("imageBig") or body.get("image")
        return Author(
            name,
            avatar=self.downloader.download(avatar_url, default_suffix=".jpg")
            if avatar_url
            else None,
        )

    def _cover_contents(self, cover_url: str) -> list[Content]:
        """Describe a cover image for unrestricted Pixiv content.

        Args:
            cover_url: URL of the cover image.

        Returns:
            Cover content, or an empty list when unavailable.
        """
        if not cover_url:
            return []
        return [
            ImageContent(self.downloader.download(cover_url, default_suffix=".jpg"))
        ]

    async def _get_series_info(self, body: dict[str, Any], user_id: str) -> str:
        """从 seriesNavData 提取系列进度信息"""
        series_nav = body.get("seriesNavData")
        if not series_nav or not isinstance(series_nav, dict):
            return ""

        series_id = series_nav.get("seriesId", "")
        order = series_nav.get("order", 0)
        series_title = series_nav.get("title", "")
        series_type = series_nav.get("seriesType", "manga")
        series_url = (
            f"{PIXIV_BASE}/user/{user_id}/series/{series_id}"
            if series_id and user_id
            else ""
        )
        series_label = "小说系列" if series_type == "novel" else "漫画系列"

        total: int | None = None
        if series_id:
            if series_type == "novel":
                total = await self.api.get_novel_series_total(series_id)
            else:
                total = await self.api.get_manga_series_total(series_id, user_id)

        if total is not None:
            return (
                f"总共 {total} 话，现在下载第 {order} 话\n{series_label}: {series_url}"
            )
        return (
            f"系列: {series_title}\n当前下载第 {order} 话\n{series_label}: {series_url}"
        )

    @handle("pixiv.net/artworks", r"pixiv\.net/artworks/(?P<pid>\d+)")
    async def _handle_artworks(self, searched: Match[str]) -> ParseResult:
        pid = searched.group("pid")
        body = await self.api.get_illust_detail(pid)
        illust_type = int(body.get("illustType", 0))
        if illust_type == 1:
            return await self._handle_manga(pid, body)
        return await self._handle_illust(pid, body)

    @handle("pid", r"(?<![a-zA-Z])pid\s*(?P<pid>\d+)")
    @handle("pixivid", r"(?<![a-zA-Z])pixivid\s*(?P<pid>\d+)")
    async def _handle_pid(self, searched: Match[str]) -> ParseResult:
        pid = searched.group("pid")
        # 先尝试插画/漫画 API
        try:
            body = await self.api.get_illust_detail(pid)
        except ParseException:
            body = None
        if body is not None:
            illust_type = int(body.get("illustType", 0))
            if illust_type == 1:
                return await self._handle_manga(pid, body)
            return await self._handle_illust(pid, body)
        # 再尝试小说 API
        try:
            body = await self.api.get_novel_detail(pid)
        except ParseException:
            raise ParseException(f"PID {pid} 不是有效的插画/漫画/小说 ID")
        return await self._handle_novel_core(pid, body)

    @handle("pixiv.net/novel/show", r"pixiv\.net/novel/show\.php\?id=(?P<nid>\d+)")
    @handle("pixiv.net/novel/", r"pixiv\.net/novel/(?P<nid>\d+)")
    async def _handle_novel(self, searched: Match[str]) -> ParseResult:
        nid = searched.group("nid")
        body = await self.api.get_novel_detail(nid)
        return await self._handle_novel_core(nid, body)

    async def _handle_novel_core(self, nid: str, body: dict[str, Any]) -> ParseResult:
        if self._nsfw_action(body.get("xRestrict")) == "ignore":
            return self.result(extra={"info": "R18/R18G 内容已忽略"})

        user_id = body.get("userId", "")
        author = await self._get_author(user_id)

        title = body.get("title") or ""
        text = PixivHelper.build_text(body)
        character_count = int(body.get("characterCount", 0))

        # 封面
        cover_contents = self._cover_contents(body.get("coverUrl", ""))

        # 小说正文：直接从 API 的 content 字段获取
        novel_text = body.get("content", "")
        if not novel_text:
            raise ParseException("小说正文为空")
        novel = TextContent(
            PixivHelper.clean_novel_text(novel_text),
            export_filename=f"pixiv_{nid}.txt",
        )

        extra: dict[str, Any] = {}
        if character_count > 0:
            extra["info"] = f"字数: {character_count}"

        comments, comment_count = await self._fetch_comments(nid, body, novel=True)
        return self.result(
            author=author,
            title=title,
            text=text,
            url=f"{PIXIV_BASE}/novel/show.php?id={nid}",
            contents=[*cover_contents, novel],
            send_groups=[SendGroup(contents=[novel], render_card=True)],
            extra=extra,
            comments=comments,
            comment_count=comment_count,
        )

    async def _handle_illust(self, pid: str, body: dict[str, Any]) -> ParseResult:
        if self._nsfw_action(body.get("xRestrict")) == "ignore":
            return self.result(extra={"info": "R18/R18G 内容已忽略"})

        user_id = body.get("userId", "")
        author = await self._get_author(user_id)

        title = body.get("title") or ""
        text = PixivHelper.build_text(body)
        page_count = int(body.get("pageCount", 1))
        illust_type = int(body.get("illustType", 0))
        cover_url = body.get("urls", {}).get("regular", "")
        create_date = body.get("createDate", "")

        cover_contents = self._cover_contents(cover_url)

        # 动图：尝试获取 ugoira meta，失败时回退为普通插画
        ugoira_meta: dict[str, Any] | None = None
        if illust_type == 2:
            ugoira_meta = await self.api.get_ugoira_meta_safe(pid)
            if ugoira_meta is None:
                illust_type = 0  # 回退为普通插画处理

        content_contents: list[Content] = []
        if illust_type == 2 and ugoira_meta is not None:
            content_contents.append(
                ImageContent(
                    MediaSource(lambda: self._build_gif(pid, ugoira_meta)),
                    format="gif",
                )
            )
        else:
            pages = await self.api.get_pages(pid)
            for page in pages:
                url = page.get("urls", {}).get("original")
                if not url:
                    continue
                width, height = page.get("width"), page.get("height")
                dimensions = (
                    (width, height)
                    if isinstance(width, int)
                    and isinstance(height, int)
                    and min(width, height) > 0
                    else None
                )
                content_contents.append(
                    ImageContent(
                        self.downloader.download(url, default_suffix=".jpg"),
                        dimensions=dimensions,
                    )
                )
            if not content_contents:
                raise ParseException("未找到插画图片")
        send_groups = [SendGroup(contents=content_contents, render_card=True)]

        extra: dict[str, Any] = {}
        if page_count > 1:
            extra["info"] = f"共 {page_count} 张"
        if ugoira_meta is None and int(body.get("illustType", 0)) == 2:
            fallback_msg = "动图元数据获取失败，已回退为静态图片"
            extra["info"] = (
                f"{extra['info']}\n{fallback_msg}"
                if extra.get("info")
                else fallback_msg
            )

        comments, comment_count = await self._fetch_comments(pid, body)
        return self.result(
            author=author,
            title=title,
            text=text,
            url=f"{PIXIV_BASE}/artworks/{pid}",
            contents=cover_contents,
            send_groups=send_groups,
            timestamp=PixivHelper.parse_timestamp(create_date),
            extra=extra,
            comments=comments,
            comment_count=comment_count,
        )

    async def _handle_manga(self, pid: str, body: dict[str, Any]) -> ParseResult:
        if self._nsfw_action(body.get("xRestrict")) == "ignore":
            return self.result(extra={"info": "R18/R18G 内容已忽略"})

        user_id = body.get("userId", "")
        author = await self._get_author(user_id)

        title = body.get("title") or ""
        text = PixivHelper.build_text(body)
        page_count = int(body.get("pageCount", 1))
        cover_url = body.get("urls", {}).get("regular", "")
        create_date = body.get("createDate", "")

        # 系列信息
        extra_info = await self._get_series_info(body, user_id)
        comments, comment_count = await self._fetch_comments(pid, body)

        # max_page 限制
        max_page = self.mycfg.max_page or 0
        if max_page > 0 and page_count > max_page:
            cover_contents = self._cover_contents(cover_url)
            max_page_msg = (
                f"漫画共 {page_count} 页，超过最大页数 {max_page}，跳过下载。"
            )
            extra: dict[str, Any] = {}
            if extra_info:
                extra["info"] = f"{extra_info}\n{max_page_msg}"
            else:
                extra["info"] = max_page_msg
            return self.result(
                author=author,
                title=title,
                text=text,
                url=f"{PIXIV_BASE}/artworks/{pid}",
                contents=cover_contents,
                send_groups=[SendGroup(contents=cover_contents, render_card=True)],
                timestamp=PixivHelper.parse_timestamp(create_date),
                extra=extra,
                comments=comments,
                comment_count=comment_count,
            )

        # 封面
        cover_contents = self._cover_contents(cover_url)

        # 下载漫画页并构建 PDF
        pages = await self.api.get_pages(pid)
        img_urls = [p.get("urls", {}).get("original", "") for p in pages]
        img_urls = [u for u in img_urls if u]
        if not img_urls:
            raise ParseException("未找到漫画图片")

        pdf_source = MediaSource(
            lambda: self._build_pdf(
                self.downloader.download_imgs_without_raise(img_urls),
                pid,
            )
        )

        send_groups: list[SendGroup] = [
            SendGroup(
                contents=[FileContent(pdf_source, name=f"pixiv_{pid}.pdf")],
                render_card=True,
            )
        ]

        extra: dict[str, Any] = {}
        if extra_info:
            extra["info"] = extra_info

        return self.result(
            author=author,
            title=title,
            text=text,
            url=f"{PIXIV_BASE}/artworks/{pid}",
            contents=cover_contents,
            send_groups=send_groups,
            timestamp=PixivHelper.parse_timestamp(create_date),
            extra=extra,
            comments=comments,
            comment_count=comment_count,
        )

"""Search and parse public Hupu threads."""

import json
from hashlib import md5
from html import unescape
from re import Match, fullmatch
from typing import ClassVar
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from ..config import PluginConfig
from ..downloaders import AiohttpDownloader, YtDlpDownloader
from ..exception import ContentUnavailableError
from ..models import (
    Author,
    Comment,
    ImageContent,
    ParseResult,
    Platform,
    SearchResult,
    SendGroup,
    TextContent,
    VideoContent,
)
from ..utils.article import article_contents
from ..utils.comments import (
    comment_media_url,
    fetch_comment_json,
    html_comment_content,
    parse_comment_count,
)
from ..utils.media_files import generate_file_name
from ..utils.url import is_trusted_https_url
from ..utils.webpage import MOBILE_PAGE_HEADERS, fetch_public_page, read_page_body
from .base import BaseParser, handle


class HupuParser(BaseParser):
    """Read the main post from the public thread page state."""

    platform: ClassVar[Platform] = Platform("hupu", "虎扑")
    SEARCH_URL = "https://m.hupu.com/api/v2/search2"
    THREAD_ID = r"(?P<id>[1-9]\d{0,19})(?:_\d+)?(?:\.html)?"
    MEDIA_DOMAINS = ("hupu.com", "hoopchina.com.cn")

    def __init__(self, config: PluginConfig):
        super().__init__(config)
        self.downloader = AiohttpDownloader(config, proxy=self.proxy)
        self._resources.push_async_callback(self.downloader.close)
        self.ytdlp = YtDlpDownloader(config, proxy=self.proxy)

    async def search(
        self, keyword: str, *, page: int = 1, count: int = 10
    ) -> list[SearchResult]:
        """Search public Hupu threads through the mobile website.

        Args:
            keyword: Text to search for.
            page: One-based page from the upstream search.
            count: Maximum number of candidates to return from the page.

        Returns:
            Public thread candidates in the order returned by Hupu.

        Raises:
            ContentUnavailableError: The search response failed or was invalid.
        """
        keyword = keyword.strip()
        if not keyword or count <= 0:
            return []
        async with self.session.get(
            self.SEARCH_URL,
            params={
                "keyword": keyword,
                "puid": 0,
                "type": "posts",
                "topicId": 0,
                "page": max(page, 1),
            },
            headers=MOBILE_PAGE_HEADERS,
            allow_redirects=False,
        ) as response:
            if response.status != 200:
                raise ContentUnavailableError("虎扑搜索暂不可用")
            try:
                payload = json.loads(await read_page_body(response))
            except (ValueError, RecursionError) as exc:
                raise ContentUnavailableError("虎扑搜索数据无效") from exc

        match payload:
            case {"status": "200" | 200, "data": {"result": None}}:
                return []
            case {"status": "200" | 200, "data": {"result": {"data": list(rows)}}}:
                pass
            case _:
                raise ContentUnavailableError("虎扑搜索暂不可用")

        results: dict[str, SearchResult] = {}
        for row in rows:
            match row:
                case {"id": int() | str() as post_id, "title": str(title)}:
                    post_id = str(post_id)
                case _:
                    continue
            if (
                post_id in results
                or not fullmatch(r"[1-9][0-9]{0,19}", post_id)
                or row.get("display_type", "threads") != "threads"
            ):
                continue

            title = (
                BeautifulSoup(title, "html.parser").get_text()
                if "<" in title
                else unescape(title)
            ).strip()
            if not title:
                continue

            author = row.get("username")
            forum = row.get("forum_name")
            thumbnail = row.get("picture")
            if not isinstance(thumbnail, str) or not is_trusted_https_url(
                thumbnail, self.MEDIA_DOMAINS
            ):
                thumbnail = ""
            results[post_id] = SearchResult(
                platform=self.platform.name,
                item_id=post_id,
                title=title,
                url=f"https://bbs.hupu.com/{post_id}.html",
                author=author.strip() if isinstance(author, str) else "",
                subtitle=forum.strip() if isinstance(forum, str) else "",
                thumbnail=thumbnail,
                thumbnail_via_server=bool(thumbnail),
            )
            if len(results) == count:
                break
        return list(results.values())

    def search_thumbnail(self, result: SearchResult) -> ImageContent | None:
        """Build a deferred download for a Hupu search cover.

        Args:
            result: Search result whose cover should be loaded.

        Returns:
            The deferred cover image when available.
        """
        if not is_trusted_https_url(result.thumbnail, self.MEDIA_DOMAINS):
            return None
        return ImageContent(
            self.downloader.download(
                result.thumbnail, default_suffix=".jpg", headers={"Referer": result.url}
            )
        )

    @handle(
        "hupu.com/",
        rf"(?<![\w.@/-])https?://(?:bbs\.hupu\.com/|m\.hupu\.com/bbs(?:-share)?/){THREAD_ID}"
        r"(?=$|[\s?#<>\])，。！？])",
    )
    async def _parse_thread(self, searched: Match[str]) -> ParseResult:
        """Extract the public main post, images and direct video attachments.

        Args:
            searched: The matched desktop or mobile Hupu thread URL.

        Returns:
            The public main post and deferred media.
        """
        thread_id = searched["id"]
        url = f"https://bbs.hupu.com/{thread_id}.html"
        html, final_url = await fetch_public_page(
            self.session,
            f"https://m.hupu.com/bbs/{thread_id}.html",
            ("bbs.hupu.com", "m.hupu.com"),
            headers=MOBILE_PAGE_HEADERS,
        )
        final = urlsplit(final_url)
        route = fullmatch(rf"/(?:bbs/)?{self.THREAD_ID}", final.path)
        if route is None or route["id"] != thread_id:
            raise ContentUnavailableError("虎扑链接未指向同一个主帖")
        state = BeautifulSoup(html, "html.parser").select_one("script#__NEXT_DATA__")
        if state is None or not state.string:
            raise ContentUnavailableError("虎扑主帖正文不可访问")
        props = json.loads(state.string).get("props") or {}
        page_props = props.get("pageProps") or {}
        thread = (page_props.get("detail") or {}).get("thread") or {}
        avatar_url = None
        mobile_video = {}
        if not thread:
            mobile = (page_props.get("threadData") or {}).get("data") or {}
            info = page_props.get("threadInfo") or {}
            basic = mobile.get("basicInfo") or {}
            thread = (info.get("t_detail") or {}).copy()
            if not basic or str(thread.get("tid")) != str(basic.get("tid")):
                raise ContentUnavailableError("虎扑主帖标识不一致")
            thread["status"] = basic.get("status")
            thread["visibleRange"] = mobile.get("visibleRange")
            mobile_author = info.get("t_author") or {}
            thread["author"] = {
                "puname": mobile_author.get("username"),
                "header": mobile_author.get("header"),
            }
            match mobile.get("moduleConfigList"):
                case {"user": {"moduleContent": {"header": str(header)}}}:
                    avatar_url = comment_media_url(header, self.MEDIA_DOMAINS)
            mobile_video = mobile.get("video_info") or {}
        if (
            str(thread.get("tid")) != thread_id
            or str(thread.get("status", 0)) != "0"
            or thread.get("visibleRange") not in (None, "", "ALL_SEE")
            or any(
                thread.get(key) in (True, 1, "1", "true")
                for key in (
                    "isAudit",
                    "isHidden",
                    "isDelete",
                    "isSelfDelete",
                    "hidePost",
                )
            )
        ):
            raise ContentUnavailableError("虎扑主帖不存在或无法公开访问")
        body = BeautifulSoup(thread.get("content") or "", "html.parser")
        contents = article_contents(body, url, self.MEDIA_DOMAINS, self.downloader)
        videos = [
            (thread.get("video"), thread.get("videoCover")),
            (mobile_video.get("url"), mobile_video.get("cover"))
            if isinstance(mobile_video, dict)
            else (None, None),
        ]
        videos.extend(
            (
                tag.get("src")
                or tag.get("data-src")
                or (source.get("src") if (source := tag.find("source")) else None),
                tag.get("poster"),
            )
            for tag in body.find_all("video")
        )
        seen: set[str] = set()
        for source, poster in videos:
            if not isinstance(source, str) or not source:
                continue
            video_url = urljoin(url, source)
            if video_url.startswith("http://"):
                video_url = "https://" + video_url.removeprefix("http://")
            if video_url in seen or not is_trusted_https_url(
                video_url, self.MEDIA_DOMAINS
            ):
                continue
            video_path = urlsplit(video_url).path.lower()
            if video_path.endswith(".m3u8"):
                video = self.ytdlp.download_hls_video(
                    video_url, video_name=generate_file_name(video_url, ".mp4")
                )
            elif video_path.endswith(".mp4"):
                video = self.downloader.download(
                    video_url, default_suffix=".mp4", headers={"Referer": url}
                )
            else:
                continue
            seen.add(video_url)
            cover = urljoin(url, poster) if isinstance(poster, str) else ""
            contents.append(
                VideoContent(
                    video,
                    cover=self.downloader.download(
                        cover, default_suffix=".jpg", headers={"Referer": url}
                    )
                    if is_trusted_https_url(cover, self.MEDIA_DOMAINS)
                    else None,
                )
            )

        if not contents:
            raise ContentUnavailableError("虎扑主帖未返回正文或可用媒体")
        title = unescape(thread.get("title") or "")
        author_data = thread.get("author") or {}
        author = None
        if name := author_data.get("puname"):
            avatar_url = avatar_url or comment_media_url(
                author_data.get("header"), self.MEDIA_DOMAINS
            )
            author = Author(
                name,
                avatar=self.downloader.download(
                    avatar_url, default_suffix=".jpg", headers={"Referer": final_url}
                )
                if avatar_url
                else None,
            )
        created = str(thread.get("createdAt") or "")
        comments = []
        limit = self.cfg.rules.max_comments or 0
        if limit > 0:
            params = {"fid": "", "tid": thread_id, "order": "score", "page": "1"}
            query = "&".join(f"{key}={params[key]}" for key in sorted(params))
            signature = md5(
                f"{query}HUPU_SALT_AKJfoiwer394Jeiow4u309".encode(),
                usedforsecurity=False,
            ).hexdigest()
            payload = await fetch_comment_json(
                self.session,
                "https://bbs.mobileapi.hupu.com/1/7.5.51/threads/getsThreadPostList",
                params={**params, "sign": signature},
                headers=MOBILE_PAGE_HEADERS,
            )
            match payload:
                case {"data": {"result": {"list": list(rows)}}}:
                    for row in rows[:limit]:
                        match row:
                            case {"content": str(html), "userName": str(name)}:
                                text, pictures = html_comment_content(
                                    html, url, self.MEDIA_DOMAINS, self.downloader
                                )
                                if not text and not pictures:
                                    continue
                                avatar = comment_media_url(
                                    row.get("userImg"), self.MEDIA_DOMAINS
                                )
                                comments.append(
                                    Comment(
                                        author=name,
                                        text=text,
                                        pictures=pictures,
                                        avatar=self.downloader.download(
                                            avatar, default_suffix=".jpg"
                                        )
                                        if avatar
                                        else None,
                                        timestamp=parse_comment_count(
                                            row.get("create_time")
                                        ),
                                        like_count=parse_comment_count(
                                            row.get("light_count")
                                        ),
                                        location=str(row.get("location") or ""),
                                    )
                                )
        return self.result(
            url=url,
            title=title,
            author=author,
            timestamp=(
                int(created) // (1000 if len(created) > 10 else 1)
                if created.isdecimal()
                else None
            ),
            text="\n".join(
                item.text for item in contents if isinstance(item, TextContent)
            ),
            contents=contents,
            comments=comments,
            send_groups=[
                SendGroup(
                    contents=[TextContent(title), *contents] if title else contents,
                )
            ],
        )

"""Search and parse public TapTap community posts."""

import json
from collections.abc import Iterator
from itertools import groupby
from re import Match, fullmatch, search
from typing import Any, ClassVar
from urllib.parse import urlencode, urljoin, urlsplit

from aiohttp import ClientError

from astrbot.api import logger

from ..config import PluginConfig
from ..downloaders import AiohttpDownloader, YtDlpDownloader
from ..exception import ContentUnavailableError, ParseException
from ..models import (
    Author,
    Comment,
    Content,
    ImageContent,
    MediaSource,
    ParseResult,
    Platform,
    SearchResult,
    SendGroup,
    StickerContent,
    TextContent,
    VideoContent,
)
from ..utils.comments import parse_comment_count
from ..utils.media_files import generate_file_name
from ..utils.url import is_trusted_https_url
from ..utils.webpage import fetch_public_page
from .base import BaseParser, handle

_TAPTAP_URL = (
    r"(?<![\w.@/-])https?://(?:www\.)?taptap\.(?:cn|com)/"
    r"(?:moment|explore)/(?P<id>[1-9][0-9]{0,19})/?(?=$|[\s?#<>\])，。！？])"
)
_WEB_ORIGIN = "https://www.taptap.cn"
_WEB_CLIENT = "V=1&PN=WebApp&LANG=zh_CN&VN_CODE=93&VN=0.1.0&LOC=CN&PLT=PC"
_WEB_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
}
_MEDIA_DOMAINS = ("taptap.cn", "taptap.com", "tapimg.com")


class TapTapParser(BaseParser):
    """Read a TapTap post and its attached media."""

    platform: ClassVar[Platform] = Platform("taptap", "TapTap")

    def __init__(self, config: PluginConfig):
        super().__init__(config)
        self.downloader = AiohttpDownloader(config, proxy=self.proxy)
        self._resources.push_async_callback(self.downloader.close)
        self.ytdlp = YtDlpDownloader(config, proxy=self.proxy)

    async def search(
        self, keyword: str, *, page: int = 1, count: int = 10
    ) -> list[SearchResult]:
        """Search public TapTap community posts.

        Args:
            keyword: Text to search for.
            page: One-based result page.
            count: Maximum number of results to return.

        Returns:
            Community posts in the order returned by TapTap.

        Raises:
            ParseException: The search API returned invalid or unavailable data.
        """
        keyword = keyword.strip()
        if not keyword or count <= 0:
            return []
        data = await self._fetch(
            "search/v2/community",
            kw=keyword,
            **{"from": str((max(1, page) - 1) * count), "limit": str(count)},
        )
        rows = data.get("list")
        if not isinstance(rows, list):
            raise ParseException(
                "TapTap community search returned an invalid result list"
            )

        results: list[SearchResult] = []
        seen: set[str] = set()
        for row in rows:
            match row:
                case {"type": "moment", "moment": {"id_str": str(moment_id)} as moment}:
                    if moment_id in seen or not fullmatch(
                        r"[1-9][0-9]{0,19}", moment_id
                    ):
                        continue
                case _:
                    continue
            title = ""
            thumbnail = ""
            summary = ""
            author = ""
            if isinstance(sharing := moment.get("sharing"), dict):
                if isinstance(value := sharing.get("title"), str):
                    title = value.strip()
                if isinstance(value := sharing.get("description"), str):
                    summary = value.strip()
                if isinstance(image := sharing.get("image"), dict):
                    for key in ("small_url", "url", "original_url"):
                        if isinstance(
                            url := image.get(key), str
                        ) and is_trusted_https_url(url, _MEDIA_DOMAINS):
                            thumbnail = url
                            break
            if not summary:
                match row:
                    case {"search_content": {"summary": str(value)}}:
                        summary = value.strip()
            match moment:
                case {"author": {"user": {"name": str(value)}}}:
                    author = value.strip()
            results.append(
                SearchResult(
                    platform=self.platform.name,
                    item_id=moment_id,
                    title=title or summary or f"TapTap 动态 {moment_id}",
                    url=f"{_WEB_ORIGIN}/moment/{moment_id}",
                    subtitle=summary if title and summary != title else "",
                    thumbnail=thumbnail,
                    author=author,
                    thumbnail_via_server=bool(thumbnail),
                )
            )
            seen.add(moment_id)
            if len(results) == count:
                break
        return results

    def search_thumbnail(self, result: SearchResult) -> ImageContent | None:
        """Create an on-demand cover for a community post.

        Args:
            result: Search item with its optional TapTap cover URL.

        Returns:
            The cover image if a trusted URL is available.
        """
        if source := self._image_source(result.thumbnail):
            return ImageContent(source)
        return None

    @handle("taptap.cn/", _TAPTAP_URL)
    @handle("taptap.com/", _TAPTAP_URL)
    async def _parse_moment(self, searched: Match[str]) -> ParseResult:
        moment_id = searched["id"]
        url = f"{_WEB_ORIGIN}/moment/{moment_id}"
        data = await self._fetch("moment/v3/detail", id=moment_id)
        moment = data.get("moment") or {}
        first_post = data.get("first_post") or {}
        if str(moment.get("id_str")) != moment_id:
            raise ContentUnavailableError("TapTap 动态不存在或无法公开访问")

        post_parts = self._rich_parts(
            (first_post.get("contents") or {}).get("json") or []
        )
        contents: list[Content] = []
        for is_text, items in groupby(
            post_parts, key=lambda item: isinstance(item, str)
        ):
            if is_text:
                text = "".join(str(item) for item in items).strip()
                if text:
                    contents.append(TextContent(text))
            else:
                contents.extend(
                    item for item in items if isinstance(item, ImageContent)
                )
        image_urls = {item.url for item in contents if isinstance(item, ImageContent)}
        for images in (
            first_post.get("images"),
            first_post.get("footer_images"),
        ):
            if not isinstance(images, list):
                continue
            for image in images:
                if not isinstance(image, dict):
                    continue
                url_candidate = image.get("original_url") or image.get("url")
                if isinstance(url_candidate, str) and url_candidate not in image_urls:
                    if source := self._image_source(url_candidate):
                        contents.append(ImageContent(source))
                        image_urls.add(source.url)

        topic = moment.get("topic") or {}
        if video_id := (topic.get("pin_video") or {}).get("video_id"):
            try:
                video_data = await self._fetch(
                    "video-resource/v1/multi-get", video_ids=str(video_id)
                )
            except (ParseException, ClientError, TimeoutError) as exc:
                logger.debug("TapTap video metadata unavailable: %s", exc)
            else:
                for video in video_data.get("list") or []:
                    if video.get("video_id") != video_id:
                        continue
                    source_url = (video.get("play_url") or {}).get("url")
                    if not isinstance(source_url, str) or not is_trusted_https_url(
                        source_url, _MEDIA_DOMAINS
                    ):
                        continue
                    if urlsplit(source_url).path.lower().endswith(".m3u8"):
                        try:
                            playlist = await self._select_media_playlist(source_url)
                        except (ParseException, ClientError, TimeoutError) as exc:
                            logger.debug("TapTap video playlist unavailable: %s", exc)
                            continue
                        source = self.ytdlp.download_hls_video(
                            playlist,
                            video_name=generate_file_name(
                                f"{_WEB_ORIGIN}/video/{video_id}", ".mp4"
                            ),
                        )
                    else:
                        source = self.downloader.download(
                            source_url, default_suffix=".mp4"
                        )
                    contents.append(
                        VideoContent(
                            source,
                            cover=self._image_source(
                                (video.get("raw_cover") or {}).get("url")
                            ),
                            duration=(video.get("info") or {}).get("duration") or 0,
                            format="mp4",
                        )
                    )
                    break

        title = topic.get("title") or ""
        if not (title or contents):
            raise ContentUnavailableError("TapTap 动态未返回正文或可用媒体")
        user = (moment.get("author") or {}).get("user") or {}
        name = user.get("name")
        comments = []
        total = parse_comment_count(moment.get("comments"))
        limit = self.cfg.rules.max_comments or 0
        if limit > 0:
            try:
                comment_data = await self._fetch(
                    "moment-comment/v1/by-moment",
                    moment_id=moment_id,
                    sort="rank",
                    order="desc",
                    limit=str(limit),
                )
            except (ParseException, ClientError, TimeoutError, RecursionError) as exc:
                logger.debug("TapTap comments unavailable: %s", exc)
            else:
                if (
                    reported := parse_comment_count(comment_data.get("total"))
                ) is not None:
                    total = reported
                rows = comment_data.get("list")
                if isinstance(rows, list):
                    sticker_sources: dict[str, MediaSource] = {}
                    comments = [
                        self._read_comment(row, sticker_sources, include_replies=True)
                        for row in rows[:limit]
                        if isinstance(row, dict)
                    ]
        result = self.result(
            url=url,
            title=title,
            author=Author(name, avatar=self._image_source(user.get("avatar")))
            if name
            else None,
            timestamp=moment.get("created_time"),
            text="\n".join(
                item.text for item in contents if isinstance(item, TextContent)
            ),
            contents=contents,
            comments=comments,
            comment_count=total,
        )
        if contents:
            if self.cfg.send.render_card:
                items = [item for item in contents if not isinstance(item, TextContent)]
            else:
                items = [TextContent(result.header or title), *contents]
            result.send_groups.append(SendGroup(contents=items))
        return result

    def _read_comment(
        self,
        row: dict,
        sticker_sources: dict[str, MediaSource],
        *,
        include_replies: bool = False,
    ) -> Comment:
        author = row.get("author")
        author = author if isinstance(author, dict) else {}
        contents = row.get("contents")
        nodes = contents.get("json") if isinstance(contents, dict) else None
        parts = (
            list(self._rich_parts(nodes, sticker_sources=sticker_sources))
            if isinstance(nodes, list)
            else []
        )
        pictures = {
            part.url: part.origin for part in parts if isinstance(part, ImageContent)
        }
        body: list[TextContent | StickerContent] = []
        for is_text, items in groupby(
            (part for part in parts if not isinstance(part, ImageContent)),
            key=lambda part: isinstance(part, str),
        ):
            if is_text:
                body.append(
                    TextContent(
                        "".join(part for part in items if isinstance(part, str))
                    )
                )
            else:
                body.extend(part for part in items if isinstance(part, StickerContent))
        if body and isinstance(body[0], TextContent):
            body[0].text = body[0].text.lstrip()
        if body and isinstance(body[-1], TextContent):
            body[-1].text = body[-1].text.rstrip()
        if isinstance(images := row.get("images"), list):
            for image in images:
                if not isinstance(image, dict):
                    continue
                url = image.get("original_url") or image.get("url")
                if isinstance(url, str) and url not in pictures:
                    if source := self._image_source(url):
                        pictures[url] = source
        replies = row.get("child_posts")
        return Comment(
            author=str(author.get("name") or ""),
            avatar=self._image_source(author.get("avatar")),
            text="".join(part for part in parts if isinstance(part, str)).strip(),
            body=tuple(
                part for part in body if isinstance(part, StickerContent) or part.text
            )
            if any(isinstance(part, StickerContent) for part in body)
            else (),
            pictures=tuple(pictures.values()),
            timestamp=parse_comment_count(row.get("created_time")),
            like_count=parse_comment_count(row.get("ups")),
            reply_count=parse_comment_count(row.get("comments")),
            replies=tuple(
                self._read_comment(reply, sticker_sources)
                for reply in replies[:5]
                if isinstance(reply, dict)
            )
            if include_replies and isinstance(replies, list)
            else (),
        )

    async def _fetch(self, route: str, **params: str) -> dict[str, Any]:
        query = urlencode({**params, "X-UA": _WEB_CLIENT})
        raw, _ = await fetch_public_page(
            self.session,
            f"{_WEB_ORIGIN}/webapiv2/{route}?{query}",
            ("taptap.cn",),
            headers=_WEB_HEADERS,
        )
        try:
            payload = json.loads(raw)
        except ValueError as exc:
            raise ParseException("TapTap 返回了无效的动态数据") from exc
        if not isinstance(payload, dict) or payload.get("success") is False:
            raise ContentUnavailableError("TapTap 动态或视频资源不可访问")
        data = payload.get("data")
        if not isinstance(data, dict):
            raise ContentUnavailableError("TapTap 动态或视频资源不可访问")
        return data

    async def _select_media_playlist(self, url: str) -> str:
        manifest, final_url = await fetch_public_page(
            self.session, url, _MEDIA_DOMAINS, headers=_WEB_HEADERS
        )
        if not manifest.lstrip().startswith("#EXTM3U"):
            raise ParseException("TapTap 返回了无效的视频播放列表")
        lines = [line.strip() for line in manifest.splitlines() if line.strip()]
        variants: list[tuple[int, str]] = []
        for tag, uri in zip(lines, lines[1:]):
            if not tag.startswith("#EXT-X-STREAM-INF:") or uri.startswith("#"):
                continue
            candidate = urljoin(final_url, uri)
            if is_trusted_https_url(candidate, _MEDIA_DOMAINS):
                bandwidth = search(r"[:,]BANDWIDTH=([0-9]+)", tag)
                variants.append((int(bandwidth[1]) if bandwidth else 0, candidate))
        if variants:
            return max(variants, key=lambda variant: variant[0])[1]
        if any(line.startswith("#EXTINF:") for line in lines):
            return final_url
        raise ContentUnavailableError("TapTap 未返回可用的视频分档")

    def _rich_parts(
        self,
        parts: list[dict[str, Any]],
        *,
        sticker_sources: dict[str, MediaSource] | None = None,
    ) -> Iterator[str | ImageContent | StickerContent]:
        for part in parts:
            if not isinstance(part, dict):
                continue
            image = None
            match part:
                case {"info": {"img": {"original_url": str(url)}}}:
                    image = url
                case {"type": "image", "info": {"image": {"original_url": str(url)}}}:
                    image = url
                case {"type": "image", "info": {"img_url": str(url)}}:
                    image = url
            if sticker_sources is not None and part.get("type") == "tap_emoji":
                label = part.get("text")
                fallback = (label.strip() if isinstance(label, str) else "") or "[表情]"
                source = None
                if image:
                    source = sticker_sources.get(image)
                    if (
                        source is None
                        and (source := self._image_source(image)) is not None
                    ):
                        sticker_sources[image] = source
                yield (
                    StickerContent(source, fallback) if source is not None else fallback
                )
                continue
            if source := self._image_source(image):
                yield ImageContent(source)
                if part.get("type") == "tap_emoji":
                    continue
            if isinstance(text := part.get("text"), str) and text:
                yield text
            if isinstance(children := part.get("children"), list):
                yield from self._rich_parts(children, sticker_sources=sticker_sources)
            if part.get("type") in {
                "paragraph",
                "heading",
                "list-item",
                "horizontal-rule",
            }:
                yield "\n"

    def _image_source(self, url: object) -> MediaSource | None:
        if isinstance(url, str) and is_trusted_https_url(url, _MEDIA_DOMAINS):
            return self.downloader.download(url, default_suffix=".jpg")
        return None

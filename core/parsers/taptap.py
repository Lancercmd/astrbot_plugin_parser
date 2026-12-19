"""Search and parse public TapTap community posts."""

import json
from collections.abc import Iterator
from itertools import groupby
from re import Match, findall, fullmatch, search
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
from ..utils.comments import catalog_comment_body, parse_comment_count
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
_TAPTAP_EMOJI_TOKEN = r"\[表情_[^\[\]\r\n]+\]"
# Built-in inline emoji from the TapTap web client.
# https://assets.tapimg.com/apps/web-app-next/_nuxt/app-shared.3R7gpB7W.js
_TAPTAP_EMOJI_URLS = {
    token: f"https://img.tapimg.com/market/images/{filename}"
    for token, filename in {
        "[表情_微笑]": "0f170d4b1ecf80c267e5a44b5992a199.png",
        "[表情_开心]": "48516f625646b5ea2c66f0cab3c9c52a.png",
        "[表情_酷]": "edd50e702f508971043f5619f686740e.png",
        "[表情_斜眼笑]": "d1b1dcc88719f6c9a639728cde152c4b.png",
        "[表情_大笑]": "926e61cb56225243b1486de286dec918.png",
        "[表情_吃瓜]": "d07b262774c8a022a7dddbc39683da6b.png",
        "[表情_吐舌头]": "945b09ff7a33dc3966007a3e87896ebf.png",
        "[表情_期待]": "d26b9c5d2d83fec7f865b827ab8bf3ac.png",
        "[表情_流口水]": "f0320a0494447e27b7123a94b6cbcecf.png",
        "[表情_尬笑]": "ec76b6afa6044c52412cb02b77ec74e0.png",
        "[表情_泪目]": "210616a5579a37160baaf2d9d0028664.png",
        "[表情_震惊]": "acb03070b88f226e32b8dcfac901617c.png",
        "[表情_豹哭]": "7a440cbe4c6a7f5ef638d4cd933e4c15.png",
        "[表情_惊恐]": "48b4972c071bcb2f7aa4090588ef01a8.png",
        "[表情_石化]": "d02944d26ae82731651316676ca6dd45.png",
        "[表情_生气]": "24f2b24c5043d63f5f2db8bd62b8e3de.png",
        "[表情_晕了]": "f3025b3b558aff43829d17bca18b7efe.png",
        "[表情_困]": "9f56132dbf2b6b78dab54d00ab2157ba.png",
        "[表情_看我的]": "68859b6a042187b719b1fed6a9c32f9a.png",
        "[表情_吐]": "59151d597c6f97e7d1d9813bdf8f635b.png",
        "[表情_汗]": "83aae3b303b53f2e05194d4ffd873132.png",
        "[表情_暗中观察]": "b344897f6039512f2a9dcdc052cf35e8.png",
        "[表情_坏笑]": "c0a1dad46508c96c7e68d437a6bbce01.png",
        "[表情_翻白眼]": "14f5ceac32aed4a0123b4c8dd0daecf1.png",
        "[表情_捂脸哭]": "83aa452eea88b5c64df710bca367b7e9.png",
        "[表情_叹气]": "9598a6cd4e4eba8470eb1520ed6a885d.png",
        "[表情_疑惑]": "aa4357ae1c8077400ac415cfee3810d9.png",
        "[表情_歪嘴笑]": "d3bbb5202770ca4a6e8c4d2f1df241fa.png",
        "[表情_致敬]": "fc1787cfdb43044c70533912ec2b76be.png",
        "[表情_举手]": "f5a3260d8fbce51f2b52df672cd9be03.png",
        "[表情_狗头]": "a5aee440f53d1d44bf40658f0983769e.png",
        "[表情_喷]": "fbe70c84077cafe9147ef69c75ef0a66.png",
        "[表情_送花]": "68b3dc8473df915ad2b85da5efef4f56.png",
        "[表情_嫌弃]": "3b98294830b76e0c70e2ce54eda41ab0.png",
        "[表情_思考]": "b619f76842238d6eb4d2f51733ac8ad3.png",
        "[表情_丑竟己]": "c5a8216903140825d6cff93e037f52e0.png",
        "[表情_柠檬]": "bb1b72ae61b5fbf866bce986461de327.png",
        "[表情_菜]": "38c9248c34f7b24ecb762e3f631653ca.png",
        "[表情_+1]": "7cbfde4f152f94a4b8e3d70bb80683e4.png",
        "[表情_猫咪举手]": "a3c0b426c5410082eae426404982cc0e.png",
        "[表情_草]": "653008b158e0c4264fa9c8bf79169d07.png",
        "[表情_ohh]": "7534bbf0cedbd72eca103f9156a84899.png",
        "[表情_星星眼]": "49174c5480690cc48faea772549a81e0.png",
        "[表情_可爱]": "86e3f28f5dddd78c532e8c470622c845.png",
        "[表情_羞涩]": "352e2ecd3ca5920bc6b3b85d039155ac.png",
        "[表情_冷漠]": "e1e1b4338e93daed92ef8caccc555f42.png",
        "[表情_委屈]": "ebc997fe92ead058d5539173915fa9b8.png",
        "[表情_怒]": "81120b7c79fab8f9b5b5784fa1fbfcec.png",
        "[表情_死机]": "ffe3a048ef7da7deefaa56b91a1be2a8.png",
        "[表情_佛了]": "94d512d1473ccfa646b123476fc2edd1.png",
        "[表情_wink]": "8aefd1b208b5e20fd64983ac7f9b8e77.png",
        "[表情_裂开]": "164f9c5ffd8d861aa20ba60bbdb4147f.png",
        "[表情_灵光一闪]": "0c2bf265bcd77cea910d717f09afd983.png",
        "[表情_比心]": "a272560c8c816575cd8af72d0df6bbf1.png",
        "[表情_点赞]": "ad046261c0249e70312f834776938fe0.png",
        "[表情_祈祷]": "464a42984b0c1f0825ba7e3d46fd755f.png",
        "[表情_加油]": "9de3085956af9905c5c28be43051a286.png",
        "[表情_惊吓]": "ce990d064d21daa469b3ad9cd9965699.png",
        "[表情_笑哭了]": "fe6f919040230da917dbf963c1cb67d4.png",
        "[表情_恶魔]": "b9d9b9f3548f95a2f42f535664c77b0c.png",
        "[表情_不好意思]": "88e686862ac96847012247fe1b5236f6.png",
    }.items()
}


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
                text = "".join(part for part in items if isinstance(part, str))
                body.extend(
                    catalog_comment_body(
                        text,
                        findall(_TAPTAP_EMOJI_TOKEN, text),
                        _TAPTAP_EMOJI_URLS,
                        self.downloader,
                        sticker_sources,
                    )
                    or (TextContent(text),)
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
                fallback = label.strip() if isinstance(label, str) else ""
                if not fallback:
                    match part:
                        case {"children": [{"text": str(label)}]}:
                            fallback = label.strip()
                        case {"info": {"identifier": str(label)}}:
                            fallback = label.strip()
                fallback = fallback or "[表情]"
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

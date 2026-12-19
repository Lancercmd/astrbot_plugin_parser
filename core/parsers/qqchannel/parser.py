"""Read public QQ Channel posts from cards and canonical post links."""

import json
import secrets
from collections.abc import Mapping
from re import Match
from typing import Any, ClassVar

from aiohttp import ClientError

from ...config import PluginConfig
from ...constants import COMMON_HEADER
from ...downloaders import AiohttpDownloader
from ...exception import ContentUnavailableError, ParseException
from ...models import (
    AudioContent,
    Author,
    Comment,
    Content,
    ImageContent,
    ParseResult,
    Platform,
    SearchResult,
    SendGroup,
    TextContent,
    VideoContent,
)
from ...utils.comments import parse_comment_count
from ...utils.share import QQChannelCard
from ...utils.url import is_trusted_https_url
from ...utils.webpage import read_page_body
from ..base import BaseParser, handle
from .content import IMAGE_HOST_SUFFIXES, parse_comment, parse_feed
from .search import ORIGIN, POST_LINK, search_posts

_GUEST_RPC = f"{ORIGIN}/qunng/guild/gotrpc/noauth/"
_READER_RPC = f"{_GUEST_RPC}trpc.qchannel.commreader.ComReader/"
_MAX_SEARCH_REQUESTS = 20


class QQChannelParser(BaseParser):
    """Expand QQ Channel cards and post links into public feed details."""

    platform: ClassVar[Platform] = Platform("qqchannel", "腾讯频道")
    DETAIL_URL = f"{_READER_RPC}GetFeedDetail?bkn&_v=1.0.1"
    COMMENTS_URL = f"{_READER_RPC}GetFeedComments?bkn&_v=1.0.1"
    SEARCH_URL = f"{_GUEST_RPC}trpc.group_pro.guild_search_aggregation.GuildSearchAggregation/Search"

    def __init__(self, config: PluginConfig):
        super().__init__(config)
        self.downloader = AiohttpDownloader(config, proxy=self.proxy)
        self._resources.push_async_callback(self.downloader.close)
        self._guest = str(144115351284613120 + secrets.randbelow(12_884_901_888))

    async def _guest_request(
        self,
        url: str,
        request: dict[str, Any],
        *,
        command: str,
        service_type: int,
        referer: str,
    ) -> dict[str, Any]:
        headers = {
            "Accept": "application/json, text/plain, */*",
            "Referer": referer,
            "Origin": ORIGIN,
            "User-Agent": COMMON_HEADER["User-Agent"],
            "Cookie": f"uuid={self._guest}; p_uin={self._guest}",
            "X-Oidb": json.dumps(
                {"uint32_command": command, "uint32_service_type": service_type}
            ),
            "X-QQ-Client-AppId": "537246381",
        }
        try:
            async with self.session.post(
                url, json=request, headers=headers, allow_redirects=False
            ) as response:
                response.raise_for_status()
                payload = json.loads(await read_page_body(response))
        except (ClientError, TimeoutError, ValueError, RecursionError) as exc:
            raise ParseException("QQ Channel guest request failed") from exc
        match payload:
            case {"retcode": 0, "data": dict(data)}:
                return data
        raise ParseException("QQ Channel guest request returned no usable data")

    @handle("pd.qq.com/g/", rf"(?<![\w.@/-]){POST_LINK}(?![\w/-])")
    async def _parse_post_link(self, searched: Match[str]) -> ParseResult:
        return await self.parse_card(
            QQChannelCard(url=searched[0], feed_id=searched["feed_id"]),
            require_detail=True,
        )

    async def parse_card(
        self, card: QQChannelCard, *, require_detail: bool = False
    ) -> ParseResult:
        """Resolve the public feed details or return the share preview.

        Args:
            card: Validated public fields from the original card.
            require_detail: Whether the input needs live detail to be useful.

        Returns:
            Ordered post contents, or a title and cover when details are unavailable.

        Raises:
            ContentUnavailableError: A direct post link returned no public detail.
        """
        title = card.title or "腾讯频道帖子"
        feed_title = ""
        author = None
        contents: list[Content] = []
        comments: list[Comment] = []
        comment_count = None
        media_headers = {"Referer": card.url, "User-Agent": COMMON_HEADER["User-Agent"]}
        if card.feed_id:
            request = {
                "feedId": card.feed_id,
                "from": 2,
                "detail_type": 1,
                "content_type": 2,
                "channelSign": {},
                "extInfo": {
                    "mapInfo": [
                        {"key": "qc-tabid", "value": "ark"},
                        {"key": "qc-pageid", "value": "pc"},
                    ]
                },
            }
            try:
                data = await self._guest_request(
                    self.DETAIL_URL,
                    request,
                    command="0x10f4",
                    service_type=14,
                    referer=card.url,
                )
                feed = data.get("feed")
                if isinstance(feed, Mapping):
                    feed_title, author_name, avatar_url, blocks = parse_feed(feed)
                    if author_name:
                        author = Author(author_name)
                        if avatar_url:
                            author.avatar = self.downloader.download(
                                avatar_url, default_suffix=".jpg", headers=media_headers
                            )
                    title = feed_title or title
                    for item in blocks:
                        if item.kind == "text":
                            contents.append(TextContent(item.value))
                        elif item.kind == "image":
                            contents.append(
                                ImageContent(
                                    self.downloader.download(
                                        item.value,
                                        default_suffix=".jpg",
                                        headers=media_headers,
                                    )
                                )
                            )
                        elif item.kind == "video":
                            contents.append(
                                VideoContent(
                                    self.downloader.download(
                                        item.value,
                                        default_suffix=".mp4",
                                        headers=media_headers,
                                    )
                                )
                            )
                        elif item.kind == "audio":
                            contents.append(
                                AudioContent(
                                    self.downloader.download(
                                        item.value,
                                        default_suffix=".mp3",
                                        headers=media_headers,
                                    )
                                )
                            )
            except (ParseException, ValueError, RecursionError):
                pass
        if require_detail and not (feed_title or contents):
            raise ContentUnavailableError("腾讯频道未返回公开帖子详情")
        if card.feed_id and (limit := self.cfg.rules.max_comments) > 0:
            comments, comment_count = await self._fetch_comments(
                card.feed_id, limit, media_headers
            )
        if not contents and is_trusted_https_url(card.cover, IMAGE_HOST_SUFFIXES):
            contents.append(
                ImageContent(
                    self.downloader.download(
                        card.cover, default_suffix=".jpg", headers=media_headers
                    )
                )
            )
        return self.result(
            url=card.url,
            title=title,
            author=author,
            text="\n".join(
                item.text for item in contents if isinstance(item, TextContent)
            ),
            contents=contents,
            comments=comments,
            comment_count=comment_count,
            send_groups=[
                SendGroup(contents=[TextContent(title), *contents], render_card=False)
            ],
        )

    async def _fetch_comments(
        self, feed_id: str, limit: int, media_headers: dict[str, str]
    ) -> tuple[list[Comment], int | None]:
        request = {
            "feedId": feed_id,
            "listNum": min(limit, 20),
            "from": 1,
            "src": 0,
            "attchInfo": "",
            "needInsertComment": [],
            "needInsertCommentID": "",
            "needInsertReplyID": "",
            "channelSign": {},
            "extInfo": {"mapInfo": []},
            "rankingType": 1,
            "replyListNum": 1,
            "render_sticker": True,
        }
        try:
            data = await self._guest_request(
                self.COMMENTS_URL,
                request,
                command="0x110d",
                service_type=15,
                referer=media_headers["Referer"],
            )
        except ParseException:
            return [], None

        comments = []
        rows = data.get("vecComment")
        if isinstance(rows, list):
            for row in rows:
                if isinstance(row, Mapping) and (
                    comment := parse_comment(row, self.downloader, media_headers)
                ):
                    comments.append(comment)
                    if len(comments) >= limit:
                        break
        return comments, parse_comment_count(data.get("totalNum"))

    async def search(
        self, keyword: str, *, page: int = 1, count: int = 10
    ) -> list[SearchResult]:
        """Find publicly searchable QQ Channel posts in site ranking order.

        Args:
            keyword: Text to search for.
            page: One-based result page.
            count: Maximum number of posts to return.

        Returns:
            A page of unique posts with URLs understood by the parser.

        Raises:
            ParseException: The guest search API returned an unusable response.
        """
        keyword = keyword.strip()
        if not keyword or count <= 0:
            return []
        offset = (max(page, 1) - 1) * count
        request = {
            "key_word": keyword,
            "tab": {"tab_name": "全部", "tab_mask": "1"},
            "device_info": {"platform": 5, "night_mode_status": False},
            "channel_condition_filter": None,
            "result_serialize": 1,
            "extension": "",
        }
        results: dict[str, SearchResult] = {}
        cursors: set[str] = set()
        for _ in range(_MAX_SEARCH_REQUESTS):
            data = await self._guest_request(
                self.SEARCH_URL,
                request,
                command="0x9610",
                service_type=2,
                referer=f"{ORIGIN}/",
            )
            if data.get("result_code") != 0:
                raise ParseException("QQ Channel search failed")
            tile = data.get("tab_content_result")
            rows = tile.get("result_items") if isinstance(tile, dict) else None
            if isinstance(rows, list):
                for result in search_posts(rows, self.platform.name):
                    results.setdefault(result.item_id, result)
            cursor = data.get("session_info")
            if (
                len(results) >= offset + count
                or data.get("is_end")
                or not isinstance(cursor, str)
                or not cursor
                or cursor in cursors
            ):
                break
            cursors.add(cursor)
            request = {**request, "session_info": cursor}
        return list(results.values())[offset : offset + count]

    def search_thumbnail(self, result: SearchResult) -> ImageContent | None:
        """Create a deferred search thumbnail from a trusted Tencent CDN.

        Args:
            result: A QQ Channel post search result.

        Returns:
            The downloadable cover when available.
        """
        if is_trusted_https_url(result.thumbnail, IMAGE_HOST_SUFFIXES):
            return ImageContent(
                self.downloader.download(
                    result.thumbnail,
                    default_suffix=".jpg",
                    headers={"Referer": result.url},
                )
            )
        return None

"""Normalize the post cards returned by public QQ Channel search."""

import json
from base64 import b64decode
from collections.abc import Iterator
from re import fullmatch
from urllib.parse import parse_qs, urlsplit

from ...downloaders import AiohttpDownloader
from ...models import Author, ImageContent, Platform, Post
from ...utils.url import is_trusted_https_url
from .content import IMAGE_HOST_SUFFIXES

ORIGIN = "https://pd.qq.com"
POST_LINK = (
    r"https://pd\.qq\.com/g/(?P<channel>[A-Za-z0-9_-]{1,128})"
    r"/post/(?P<feed_id>B_[A-Za-z0-9_-]{1,190})"
)


def search_posts(
    rows: list[object], platform: Platform, downloader: AiohttpDownloader
) -> Iterator[Post]:
    """Read post candidates from the site's mixed search result list.

    Args:
        rows: Search result cards in the platform's ranking order.
        platform: The parser platform identifier.
        downloader: The parser's downloader for search covers.

    Yields:
        Posts with validated canonical URLs, in the order returned by the API.
    """
    for row in rows:
        match row:
            case {"biz_id": 21, "layout_content": str(encoded)}:
                pass
            case _:
                continue
        try:
            # The layout and the card data are each encoded as base64 JSON.
            match json.loads(b64decode(encoded, validate=True)):
                case {"data": str(encoded_card)}:
                    card = json.loads(b64decode(encoded_card, validate=True))
                case _:
                    continue
            match card:
                case {"text": {"jump_link": {"jump_link": str(link)}}}:
                    parts = urlsplit(link)
                case _:
                    continue
            if (parts.scheme, parts.netloc, parts.path) != (
                "mqqguild",
                "guild",
                "/openfeeddetail",
            ):
                continue
            params = parse_qs(parts.query)
            channel, *_ = params.get("guild_number", [""])
            feed_id, *_ = params.get("feed_id", [""])
        except (ValueError, RecursionError):
            continue
        url = f"{ORIGIN}/g/{channel}/post/{feed_id}"
        if not fullmatch(POST_LINK, url):
            continue

        name = row.get("name")
        title = description = author = thumbnail = ""
        match card:
            case {"title": {"text": str(value)}}:
                title = " ".join(value.split())
        match card:
            case {"text": {"text": str(value)}}:
                description = " ".join(value.split())
        match card:
            case {"describe": {"sub_title": {"text": str(value)}}}:
                author = value.strip()
        if isinstance(media := card.get("content"), list):
            for item in media:
                match item:
                    case {"video": {"feed": {"cover": {"pic_url": str(image)}}}} | {
                        "picture": {"large": {"pic_link": str(image)}}
                    }:
                        if is_trusted_https_url(image, IMAGE_HOST_SUFFIXES):
                            thumbnail = image
                            break
        yield Post(
            platform=platform,
            source_id=feed_id,
            contents=None,
            title=(
                title
                or description
                or (name.strip() if isinstance(name, str) else "")
                or "腾讯频道帖子"
            ),
            url=url,
            summary=description if title and description != title else "",
            cover=ImageContent(
                downloader.download(
                    thumbnail, default_suffix=".jpg", headers={"Referer": url}
                )
            )
            if thumbnail
            else None,
            author=Author(author) if author else None,
        )

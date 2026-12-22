"""Normalize comment fields from platform responses."""

import json
import re
from collections.abc import Collection, Mapping
from typing import Any

from aiohttp import ClientError, ClientSession

from ..downloaders import AiohttpDownloader
from ..exception import ParseException
from ..models import ImageContent, MediaSource, StickerContent, TextContent
from .article import article_contents
from .counts import parse_count
from .url import is_trusted_https_url
from .webpage import read_page_body

parse_comment_count = parse_count


def parse_comment_id(value: object) -> str | None:
    """Normalize a comment identifier, treating empty and zero IDs as absent.

    Args:
        value: Platform comment ID.

    Returns:
        The ID as a string, or None if it is missing or invalid.
    """
    if isinstance(value, str):
        cleaned = value.strip()
        return cleaned if cleaned and cleaned != "0" else None
    if type(value) is int and value > 0:
        return str(value)
    return None


async def fetch_comment_json(
    session: ClientSession, url: str, method: str = "GET", **kwargs: Any
) -> dict[str, Any]:
    """Read an optional comment response without following redirects.

    Args:
        session: The platform's HTTP session.
        url: The platform's comment endpoint.
        method: The endpoint's HTTP method.
        **kwargs: Request parameters, headers, or JSON body.

    Returns:
        The response object, or an empty mapping if comments are unavailable.
    """
    try:
        async with session.request(
            method, url, allow_redirects=False, **kwargs
        ) as response:
            if response.status != 200:
                return {}
            payload = json.loads(await read_page_body(response))
    except (ClientError, TimeoutError, ValueError, RecursionError, ParseException):
        return {}
    return payload if isinstance(payload, dict) else {}


def html_comment_content(
    html: str, url: str, hosts: tuple[str, ...], downloader: AiohttpDownloader
) -> tuple[TextContent | ImageContent, ...]:
    """Extract visible comment text followed by trusted image attachments.

    Args:
        html: Comment HTML.
        url: The containing post URL.
        hosts: Approved image hosts.
        downloader: Owner of the deferred media requests.

    Returns:
        The comment components in display order.
    """
    contents = article_contents(html, url, hosts, downloader)
    text = "\n".join(
        item.text.strip() for item in contents if isinstance(item, TextContent)
    )
    return (
        *((TextContent(text),) if text else ()),
        *(item for item in contents if isinstance(item, ImageContent)),
    )


def split_comment_body(
    text: str, stickers: Mapping[str, StickerContent]
) -> tuple[TextContent | StickerContent, ...]:
    """Preserve the order of text and platform stickers in a comment."""
    if not stickers:
        return (TextContent(text),) if text else ()
    pattern = (
        "("
        + "|".join(re.escape(key) for key in sorted(stickers, key=len, reverse=True))
        + ")"
    )
    return tuple(
        sticker if (sticker := stickers.get(part)) is not None else TextContent(part)
        for part in re.split(pattern, text)
        if part
    )


def catalog_comment_body(
    text: str,
    tokens: Collection[str],
    urls: Mapping[str, str],
    downloader: AiohttpDownloader,
    sources: dict[str, MediaSource],
) -> tuple[TextContent | StickerContent, ...]:
    """Resolve catalog tokens while reusing sticker sources within a parse result.

    Args:
        text: Plain comment text.
        tokens: Candidate tokens recognized by the platform.
        urls: Validated sticker URLs keyed by token.
        downloader: Downloader for the platform's public stickers.
        sources: Sticker sources already used in this result, keyed by URL.

    Returns:
        Ordered text and sticker components.
    """
    stickers = {}
    for token in tokens:
        if not (url := urls.get(token)):
            continue
        if (source := sources.get(url)) is None:
            source = downloader.download(url, default_suffix=".png")
            sources[url] = source
        stickers[token] = StickerContent(source, token)
    return split_comment_body(text, stickers)


def comment_media_url(value: object, hosts: Collection[str]) -> str | None:
    """Resolve comment media on a platform CDN over HTTPS.

    Args:
        value: Raw media URL from a comment.
        hosts: Allowed host suffixes.

    Returns:
        A validated HTTPS URL when available, or None.
    """
    if not isinstance(value, str):
        return None
    url = re.sub(r"^(?:http:)?//", "https://", value)
    return url if is_trusted_https_url(url, hosts) else None

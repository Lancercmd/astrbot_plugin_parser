"""Parse Xiaoheihe post bodies into ordered text, images, and live photos."""

import html
import json
import re
from urllib.parse import urlsplit

from bs4.element import Tag

from ...downloaders import AiohttpDownloader
from ...models import (
    Content,
    ImageContent,
    LivePhotoContent,
    MarkdownContent,
    TextContent,
)
from ...utils.article import article_contents
from ...utils.live_photo import live_photo
from ...utils.url import is_trusted_https_url
from .constants import POST_IMAGE_HOSTS


def parse_body_contents(
    raw_text: object,
    url: str,
    downloader: AiohttpDownloader,
    *,
    use_original_image: bool = True,
) -> list[Content]:
    """Extract a post's Markdown and media in source order.

    Args:
        raw_text: The platform's ordered blocks or a plain-text fallback.
        url: Canonical post URL.
        downloader: Downloader for the post's image CDN.
        use_original_image: Whether to remove image resizing parameters.

    Returns:
        The body components in their original order.
    """
    if isinstance(raw_text, str):
        try:
            blocks = json.loads(raw_text)
        except json.JSONDecodeError:
            blocks = None
        if not isinstance(blocks, list):
            text = clean_text(raw_text)
            return [TextContent(text)] if text else []
    elif isinstance(raw_text, list):
        blocks = raw_text
    else:
        return []

    contents: list[Content] = []
    seen_images: set[str] = set()

    def read_image(
        source: str, clip_url: str = ""
    ) -> ImageContent | LivePhotoContent | None:
        image_url = _normalize_image_url(source.strip(), use_original_image)
        if not image_url:
            return None
        key = _image_dedup_key(image_url)
        if key in seen_images:
            return None
        seen_images.add(key)
        preview = ImageContent(downloader.download(image_url, default_suffix=".jpg"))
        if is_image_url(clip_url):
            return live_photo(downloader, clip_url, preview)
        return preview

    def parse_image(node: Tag) -> ImageContent | LivePhotoContent | None:
        if node.name == "img":
            source = node.get("data-original") or node.get("src")
            if isinstance(source, str):
                return read_image(source)
        return None

    for block in blocks:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "img":
            clip_url = html.unescape(str(block.get("live_url") or "").strip())
            if image := read_image(str(block.get("url") or ""), clip_url):
                contents.append(image)
            continue

        text = block.get("text")
        if not isinstance(text, str) or not text.strip():
            continue
        if block.get("type") == "text":
            if plain_text := clean_text(text):
                contents.append(TextContent(plain_text))
            continue

        for item in article_contents(
            text, url, (), downloader, markdown=True, parse_special=parse_image
        ):
            if (
                isinstance(item, MarkdownContent)
                and contents
                and isinstance(previous := contents[-1], MarkdownContent)
            ):
                previous.text += "\n\n" + item.text
            else:
                contents.append(item)
    return contents


def is_image_url(url: str) -> bool:
    """Check whether a post image or live clip uses a known HTTPS CDN.

    Args:
        url: Media URL returned by the post API.

    Returns:
        Whether the URL is allowed for post media downloads.
    """
    return (
        is_trusted_https_url(url, POST_IMAGE_HOSTS)
        and urlsplit(url).hostname in POST_IMAGE_HOSTS
    )


def _normalize_image_url(url: str, use_original_image: bool) -> str:
    if not url:
        return ""
    url = html.unescape(url)
    if not is_image_url(url):
        return ""
    if "/bbs/" not in url and "/live/" not in url:
        return ""
    # Drop the CDN resize and compression parameters to retrieve the original.
    if "imageMogr2" in url and use_original_image:
        url = url.split("?", 1)[0]
    return url


def _image_dedup_key(url: str) -> str:
    if not url:
        return ""
    base = url.split("?", 1)[0]
    base = base.replace("imgheybox1.max-c.com", "imgheybox.max-c.com")
    return base


def clean_text(text: str) -> str:
    text = html.unescape(text.replace("\xa0", " "))
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()

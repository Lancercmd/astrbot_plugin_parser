"""Convert public article HTML to ordered content."""

import re
from collections.abc import Callable, Iterator
from copy import copy
from html import escape
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup
from bs4.element import Comment, NavigableString, PageElement, Tag
from markdownify import MarkdownConverter

from ..downloaders import AiohttpDownloader
from ..models import Content, ImageContent, MarkdownContent, MediaContent, TextContent
from .url import is_trusted_https_url

_BLOCK_TAGS = {
    "blockquote",
    "br",
    "div",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "li",
    "p",
    "pre",
    "section",
    "tr",
}


class _MarkdownFragment(NavigableString):
    """Carry Markdown already converted by the platform callback."""


class _ArticleMarkdownConverter(MarkdownConverter):
    def process_text(
        self, el: NavigableString, parent_tags: set[str] | None = None
    ) -> str:
        if isinstance(el, _MarkdownFragment):
            return str(el)
        # These conversion hooks are missing from the markdownify stubs.
        text: str = super().process_text(el, parent_tags)  # pyright: ignore[reportAttributeAccessIssue]
        if isinstance(el.parent, BeautifulSoup) and el.previous_sibling is None:
            return text.lstrip()
        return text

    def convert_br(self, el: Tag, text: str, parent_tags: set[str]) -> str:
        if "pre" in parent_tags:
            return "\n"
        return super().convert_br(el, text, parent_tags)  # pyright: ignore[reportAttributeAccessIssue]

    def convert_pre(self, el: Tag, text: str, parent_tags: set[str]) -> str:
        if not text.strip():
            return ""
        code = el.find("code", recursive=False)
        language = next(
            (
                name.removeprefix("language-")
                for tag in (code, el)
                if isinstance(tag, Tag)
                for name in tag.get_attribute_list("class")
                if isinstance(name, str) and re.fullmatch(r"language-[\w+#.-]+", name)
            ),
            "",
        )
        # Keep embedded backticks from closing the code block.
        fence = "`" * max(3, 1 + max(map(len, re.findall(r"`+", text)), default=0))
        if not text.endswith("\n"):
            text += "\n"
        return f"\n\n{fence}{language}\n{text}{fence}\n\n"


def article_contents(
    body: Tag | str,
    url: str,
    image_domains: tuple[str, ...],
    downloader: AiohttpDownloader,
    *,
    markdown: bool = False,
    preserve_links: bool = False,
    parse_special: Callable[[Tag], MediaContent | str | None] | None = None,
) -> list[Content]:
    """Extract visible article content in reading order.

    Args:
        body: The article body or an HTML fragment.
        url: Canonical article URL for relative images and the Referer.
        image_domains: Allowed image hosts and their subdomains.
        downloader: Downloader that owns the deferred media requests.
        markdown: Convert article text and supported HTML blocks to Markdown.
        preserve_links: Include HTTP links in Markdown output.
        parse_special: Optional reader for platform-specific media (including
            recognized iframes) or Markdown fragments.

    Returns:
        The article components in their original order.
    """
    fragment = BeautifulSoup("", "html.parser")
    if isinstance(body, str):
        body = BeautifulSoup(body, "html.parser")
    for node in body.select(
        "script, style, noscript, template, button, [hidden], [aria-hidden=true]"
    ):
        node.decompose()
    if markdown and preserve_links:
        for anchor in body.select("a[href]"):
            href = str(anchor["href"]).strip()
            try:
                target = urlsplit(urljoin(url, href))
                if (
                    href
                    and target.scheme in ("http", "https")
                    and target.hostname
                    and target.username is None
                    and target.password is None
                ):
                    href = target.geturl()
                    # Protect literal parentheses and entities in Markdown destinations.
                    if re.search(r"[()<>]|&[^&;\s]+;", href):
                        href = f"<{escape(href, quote=False)}>"
                    anchor["href"] = href
                    continue
            except ValueError:
                pass
            del anchor["href"]
    contents: list[Content] = []
    images: set[str] = set()
    converter = (
        _ArticleMarkdownConverter(
            heading_style="ATX",
            escape_misc=True,
            wrap=True,
            wrap_width=None,
            strip=["audio", "video"] if preserve_links else ["a", "audio", "video"],
        )
        if markdown
        else None
    )

    def read_image(node: Tag) -> ImageContent | None:
        source = node.get("data-src") or node.get("data-original") or node.get("src")
        if not isinstance(source, str) or not source.strip():
            return None
        try:
            image_url = urljoin(url, source.strip())
        except ValueError:
            return None
        if image_url.startswith("http://"):
            image_url = "https://" + image_url.removeprefix("http://")
        if image_url in images or not is_trusted_https_url(image_url, image_domains):
            return None
        images.add(image_url)
        alt = node.get("alt")
        return ImageContent(
            downloader.download(
                image_url, default_suffix=".jpg", headers={"Referer": url}
            ),
            alt=alt.strip() if isinstance(alt, str) else "",
        )

    def split_node(
        node: PageElement,
    ) -> Iterator[Tag | NavigableString | MediaContent]:
        if isinstance(node, NavigableString):
            yield copy(node)
            return
        if not isinstance(node, Tag):
            return
        special = parse_special(node) if parse_special else None
        if isinstance(special, MediaContent):
            yield special
        elif isinstance(special, str):
            yield _MarkdownFragment(special)
        elif node.name == "img":
            if image := read_image(node):
                yield image
        elif node.name != "iframe":
            # Reopen the surrounding markup on either side of embedded media.
            wrapper = node.copy_self()
            for child in node.children:
                for part in split_node(child):
                    if isinstance(part, MediaContent):
                        if wrapper.contents:
                            yield wrapper
                        yield part
                        wrapper = node.copy_self()
                    else:
                        wrapper.append(part)
            if wrapper.contents or not node.contents:
                yield wrapper

    def flush_text() -> None:
        if converter is not None:
            text = converter.convert_soup(fragment).strip("\n\r").rstrip()
            if text.strip():
                contents.append(MarkdownContent(text))
        else:
            parts: list[str] = []
            for node in fragment.descendants:
                if isinstance(node, NavigableString) and not isinstance(node, Comment):
                    value = str(node)
                    parts.append(
                        value if node.find_parent("pre") else re.sub(r"\s+", " ", value)
                    )
                elif isinstance(node, Tag) and node.name in _BLOCK_TAGS:
                    parts.append("\n")
            text = "".join(parts).strip("\n\r")
            if text.strip():
                contents.append(TextContent(text))
        fragment.clear()

    for child in body.children:
        for part in split_node(child):
            if isinstance(part, MediaContent):
                flush_text()
                contents.append(part)
            else:
                fragment.append(part)
    flush_text()
    return contents

"""Convert public article HTML to ordered content."""

import re
from collections.abc import Callable
from urllib.parse import urljoin

from bs4 import BeautifulSoup
from bs4.element import Comment, NavigableString, Tag

from ..downloaders import AiohttpDownloader
from ..models import Content, ImageContent, MathContent, TableContent, TextContent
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


def article_contents(
    body: Tag | str,
    url: str,
    image_domains: tuple[str, ...],
    downloader: AiohttpDownloader,
    *,
    parse_special: Callable[[Tag], Content | None] | None = None,
) -> list[Content]:
    """Extract visible article content in reading order.

    Args:
        body: The article body or an HTML fragment.
        url: Canonical article URL for relative images and the Referer.
        image_domains: Allowed image hosts and their subdomains.
        downloader: Downloader that owns the deferred media requests.
        parse_special: Optional reader for platform-specific article elements.

    Returns:
        The article components in their original order.
    """
    if isinstance(body, str):
        body = BeautifulSoup(body, "html.parser")
    for node in body.select(
        "script, style, noscript, template, iframe, button, [hidden], [aria-hidden=true]"
    ):
        node.decompose()
    contents: list[Content] = []
    parts: list[str] = []
    inline_parts: list[str | MathContent] = []
    images: set[str] = set()

    def flush_text() -> None:
        text = "".join(parts)
        if inline_parts:
            inline_parts.append(text.rstrip("\n\r"))
            text = "".join(
                part if isinstance(part, str) else part.plain_text
                for part in inline_parts
            )
        else:
            text = text.strip("\n\r")
        if text.strip():
            contents.append(TextContent(text, inline_parts=tuple(inline_parts)))
        parts.clear()
        inline_parts.clear()

    nodes = iter(body.descendants)
    for node in nodes:
        if isinstance(node, NavigableString) and not isinstance(node, Comment):
            value = str(node)
            parts.append(
                value if node.find_parent("pre") else re.sub(r"\s+", " ", value)
            )
        elif isinstance(node, Tag):
            if parse_special and (special := parse_special(node)) is not None:
                for _ in node.descendants:
                    next(nodes)
                if isinstance(special, MathContent) and not special.display:
                    text = "".join(parts)
                    inline_parts.extend(
                        (text if inline_parts else text.lstrip("\n\r"), special)
                    )
                    parts.clear()
                else:
                    flush_text()
                    contents.append(special)
                continue
            if node.name in _BLOCK_TAGS:
                parts.append("\n")
            elif node.name == "img":
                source = (
                    node.get("data-src") or node.get("data-original") or node.get("src")
                )
                if not isinstance(source, str) or not source.strip():
                    continue
                try:
                    image_url = urljoin(url, source.strip())
                except ValueError:
                    continue
                if image_url.startswith("http://"):
                    image_url = "https://" + image_url.removeprefix("http://")
                if image_url in images or not is_trusted_https_url(
                    image_url, image_domains
                ):
                    continue
                flush_text()
                images.add(image_url)
                contents.append(
                    ImageContent(
                        downloader.download(
                            image_url, default_suffix=".jpg", headers={"Referer": url}
                        )
                    )
                )
    flush_text()
    return contents


def parse_article_table(table: Tag) -> TableContent | None:
    """Extract an article table with a single header row.

    Args:
        table: The table element from the article body.

    Returns:
        The table component, or None for unsupported structures.
    """
    if table.select_one("table, [colspan], [rowspan]") is not None:
        return None
    rows = table.select(":scope > tr, :scope > :is(thead, tbody, tfoot) > tr")
    if not rows:
        return None
    headers = rows[0].find_all(("th", "td"), recursive=False)
    if not headers or any(cell.name != "th" for cell in headers):
        return None
    values = []
    for row in rows:
        cells = row.find_all(("th", "td"), recursive=False)
        if len(cells) != len(headers):
            return None
        row_values = []
        for cell in cells:
            chunks = (
                str(part).replace("\n", " ")
                if isinstance(part, NavigableString)
                else "\n"
                for part in cell.descendants
                if (isinstance(part, NavigableString) and not isinstance(part, Comment))
                or (isinstance(part, Tag) and part.name == "br")
            )
            row_values.append(
                "\n".join(
                    " ".join(line.split()) for line in "".join(chunks).split("\n")
                )
            )
        values.append(tuple(row_values))
    return TableContent(values[0], tuple(values[1:]))

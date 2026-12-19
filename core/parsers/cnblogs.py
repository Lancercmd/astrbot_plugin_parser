"""Parse public CNBlogs articles."""

from datetime import datetime
from functools import partial
from re import Match, fullmatch
from typing import ClassVar
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup
from bs4.element import Comment, NavigableString, Tag

from ..config import PluginConfig
from ..downloaders import AiohttpDownloader
from ..exception import ContentUnavailableError
from ..models import (
    Author,
    CodeBlockContent,
    MathContent,
    ParseResult,
    Platform,
    SendGroup,
    TextContent,
    VideoContent,
)
from ..utils.article import article_contents
from ..utils.url import is_trusted_https_url
from ..utils.webpage import fetch_public_page
from .base import BaseParser, handle


class CNBlogsParser(BaseParser):
    """Read the public article body on CNBlogs."""

    platform: ClassVar[Platform] = Platform("cnblogs", "博客园")
    ARTICLE_PATH = r"/(?P<blog>[\w-]+)/p/(?P<id>[1-9]\d{0,18})(?:\.html)?/?"
    VIDEO_HOSTS = (
        "cnblogs.com",
        "www.cnblogs.com",
        "gitee.com",
        "raw.giteeusercontent.com",
    )

    def __init__(self, config: PluginConfig):
        super().__init__(config)
        self.downloader = AiohttpDownloader(config, proxy=self.proxy)
        self._resources.push_async_callback(self.downloader.close)
        self.video_downloader = AiohttpDownloader(
            config, proxy=self.proxy, trusted_hosts=self.VIDEO_HOSTS
        )
        self._resources.push_async_callback(self.video_downloader.close)

    def _article_component(
        self, node: Tag, *, article_url: str
    ) -> MathContent | CodeBlockContent | VideoContent | None:
        if node.name == "video":
            for candidate in (node, *node.find_all("source", recursive=False)):
                src = candidate.get("src")
                if not isinstance(src, str) or not src.strip():
                    continue
                try:
                    url = urljoin(article_url, src.strip())
                    parsed = urlsplit(url)
                except ValueError:
                    continue
                if parsed.hostname not in self.VIDEO_HOSTS or not is_trusted_https_url(
                    url, self.VIDEO_HOSTS, allow_fragment=False
                ):
                    continue
                extension = parsed.path.rpartition(".")[2].lower()
                if extension in {"webm", "mp4"}:
                    return VideoContent(
                        self.video_downloader.download(
                            url,
                            default_suffix=f".{extension}",
                            headers={"Referer": article_url},
                        ),
                        format=extension,
                    )
            return None
        if node.name == "pre":
            text = "".join(
                str(part) if isinstance(part, NavigableString) else "\n"
                for part in node.descendants
                if (isinstance(part, NavigableString) and not isinstance(part, Comment))
                or (isinstance(part, Tag) and part.name == "br")
            )
            if not text:
                return None
            code = node.find("code", recursive=False)
            language = next(
                (
                    name.removeprefix("language-")
                    for tag in (code, node)
                    if isinstance(tag, Tag)
                    for name in tag.get_attribute_list("class")
                    if isinstance(name, str) and name.startswith("language-")
                ),
                "",
            )
            return CodeBlockContent(text, language)
        if "math" in node.get_attribute_list("class"):
            text = node.get_text().strip()
            for left, right, display in ((r"\[", r"\]", True), (r"\(", r"\)", False)):
                if text.startswith(left) and text.endswith(right):
                    if latex := text[len(left) : -len(right)].strip():
                        return MathContent(latex, display)
        return None

    @handle(
        "cnblogs.com/",
        rf"(?<![\w.@/-])https?://(?:www\.)?cnblogs\.com{ARTICLE_PATH}(?=$|[\s?#<>\])，。！？])",
    )
    async def _parse_article(self, searched: Match[str]) -> ParseResult:
        """Extract the main article and its embedded media.

        Args:
            searched: The matched CNBlogs article URL.

        Returns:
            The article and its contents in reading order.
        """
        blog, article_id = searched.group("blog", "id")
        url = f"https://www.cnblogs.com/{blog}/p/{article_id}.html"
        html, final_url = await fetch_public_page(self.session, url, ("cnblogs.com",))
        final = urlsplit(final_url)
        route = fullmatch(self.ARTICLE_PATH, final.path)
        if (
            final.hostname not in {"cnblogs.com", "www.cnblogs.com"}
            or route is None
            or route["blog"].casefold() != blog.casefold()
            or route["id"] != article_id
        ):
            raise ContentUnavailableError("博客园链接未指向同一篇文章")
        page = BeautifulSoup(html, "html.parser")
        body = page.select_one("#cnblogs_post_body")
        heading = page.select_one("#cb_post_title_url")
        if body is None or heading is None:
            raise ContentUnavailableError("博客园文章正文不可访问")
        title = heading.get_text(strip=True)
        author_node = page.select_one("#post_detail .postDesc a")
        author = author_node.get_text(strip=True) if author_node else blog
        published = page.select_one("meta[property='article:published_time']")
        timestamp = None
        if published is not None and isinstance(value := published.get("content"), str):
            try:
                date = datetime.fromisoformat(value)
                if date.tzinfo is not None:
                    timestamp = int(date.timestamp())
            except ValueError:
                pass
        contents = article_contents(
            body,
            final_url,
            ("cnblogs.com", "cnblogsimg.com"),
            self.downloader,
            parse_special=partial(self._article_component, article_url=final_url),
        )
        if not contents:
            raise ContentUnavailableError("博客园文章正文为空")
        return self.result(
            url=final_url,
            title=title,
            author=Author(author),
            timestamp=timestamp,
            text="\n".join(
                item.plain_text if isinstance(item, MathContent) else item.text
                for item in contents
                if isinstance(item, (TextContent, MathContent, CodeBlockContent))
            ),
            contents=contents,
            send_groups=[
                SendGroup(contents=[TextContent(title), *contents], render_card=False)
            ],
        )

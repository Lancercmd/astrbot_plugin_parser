"""Search and parse public CSDN blog articles."""

import json
from re import Match, fullmatch
from typing import ClassVar
from urllib.parse import urlencode, urljoin, urlsplit

from bs4 import BeautifulSoup
from bs4.element import Comment as HTMLComment
from bs4.element import NavigableString, Tag

from ..config import PluginConfig
from ..downloaders import AiohttpDownloader
from ..exception import ContentUnavailableError, ParseException
from ..models import (
    Author,
    CodeBlockContent,
    Comment,
    ParseResult,
    Platform,
    SearchResult,
    SendGroup,
    TableContent,
    TextContent,
)
from ..utils.article import article_contents, parse_article_table
from ..utils.comments import (
    comment_media_url,
    fetch_comment_json,
    html_comment_content,
    parse_comment_count,
)
from ..utils.url import is_trusted_https_url
from ..utils.webpage import fetch_public_page
from .base import BaseParser, handle


class CSDNParser(BaseParser):
    """Read public CSDN blog content."""

    platform: ClassVar[Platform] = Platform("csdn", "CSDN")
    ARTICLE_PATH = r"/(?P<account>[\w-]+)/article/details/(?P<id>[1-9]\d{0,18})/?"
    IMAGE_HOSTS = ("csdnimg.cn",)

    def __init__(self, config: PluginConfig):
        super().__init__(config)
        self.downloader = AiohttpDownloader(config, proxy=self.proxy)
        self._resources.push_async_callback(self.downloader.close)

    async def search(
        self, keyword: str, *, page: int = 1, count: int = 10
    ) -> list[SearchResult]:
        """Search the public CSDN blog index.

        Args:
            keyword: Text to search for.
            page: One-based result page.
            count: Maximum number of results to return.

        Returns:
            Selectable blog articles in CSDN's result order.

        Raises:
            ParseException: CSDN returns an invalid search response.
        """
        keyword = keyword.strip()
        if not keyword or count < 1:
            return []

        query = urlencode({"q": keyword, "t": "blog", "p": max(1, page), "ps": count})
        raw, _ = await fetch_public_page(
            self.session,
            f"https://so.csdn.net/api/v3/search?{query}",
            ("so.csdn.net",),
            headers={"Accept": "application/json"},
        )
        try:
            payload = json.loads(raw)
        except (ValueError, RecursionError) as exc:
            raise ParseException("CSDN 搜索响应无效") from exc
        if not isinstance(payload, dict) or not isinstance(
            rows := payload.get("result_vos"), list
        ):
            raise ParseException("CSDN 搜索响应无效")

        results = []
        seen = set()
        for row in rows:
            if not isinstance(row, dict):
                continue
            url = row.get("url")
            title = row.get("title")
            if not isinstance(url, str) or not isinstance(title, str):
                continue
            if not is_trusted_https_url(url, ("blog.csdn.net",)):
                continue
            parsed = urlsplit(url)
            route = fullmatch(self.ARTICLE_PATH, parsed.path)
            if (
                parsed.hostname != "blog.csdn.net"
                or route is None
                or route["id"] in seen
            ):
                continue
            title = BeautifulSoup(title, "html.parser").get_text().strip()
            if not title:
                continue
            author = row.get("author")
            description = row.get("description")
            results.append(
                SearchResult(
                    platform=self.platform.name,
                    item_id=route["id"],
                    title=title,
                    url=f"https://blog.csdn.net{parsed.path.rstrip('/')}",
                    author=author.strip() if isinstance(author, str) else "",
                    subtitle=BeautifulSoup(description, "html.parser")
                    .get_text()
                    .strip()
                    if isinstance(description, str)
                    else "",
                )
            )
            seen.add(route["id"])
            if len(results) == count:
                break
        return results

    @handle(
        "blog.csdn.net/",
        rf"(?<![\w.@/-])https?://blog\.csdn\.net{ARTICLE_PATH}(?=$|[\s?#<>\])，。！？])",
    )
    async def _parse_article(self, searched: Match[str]) -> ParseResult:
        """Read the article body and exclude page controls from the preview.

        Args:
            searched: The matched CSDN article URL.

        Returns:
            The article and its text, code blocks, tables, and images in reading order.
        """
        account, article_id = searched.group("account", "id")
        url = f"https://blog.csdn.net/{account}/article/details/{article_id}"
        html, final_url = await fetch_public_page(self.session, url, ("blog.csdn.net",))
        page = BeautifulSoup(html, "html.parser")
        canonical = page.select_one("link[rel=canonical]")
        href = canonical.get("href") if canonical else None
        for candidate in (
            final_url,
            urljoin(final_url, href) if isinstance(href, str) else final_url,
        ):
            parsed = urlsplit(candidate)
            route = fullmatch(self.ARTICLE_PATH, parsed.path)
            if (
                parsed.hostname != "blog.csdn.net"
                or route is None
                or route["id"] != article_id
            ):
                raise ContentUnavailableError("CSDN 链接未指向同一篇文章")
        heading = page.select_one("#articleContentId")
        body = page.select_one("#content_views")
        if heading is None or body is None:
            raise ContentUnavailableError("CSDN 文章正文不可访问")
        for node in body.select(
            ".hljs-button, .code-toolbar > .toolbar, .hide-article-box, .recommend-box"
        ):
            node.decompose()
        contents = article_contents(
            body,
            final_url,
            self.IMAGE_HOSTS,
            self.downloader,
            parse_special=self._article_component,
        )
        if not contents:
            raise ContentUnavailableError("CSDN 文章正文为空")
        title = heading.get_text(strip=True)
        author_node = page.select_one(".article-info-box .follow-nickName")
        author = author_node.get_text(strip=True) if author_node else account
        comments, comment_count = await self._fetch_comments(article_id, final_url)
        return self.result(
            url=final_url,
            title=title,
            author=Author(author),
            text="\n".join(
                item.plain_text if isinstance(item, TableContent) else item.text
                for item in contents
                if isinstance(item, (TextContent, CodeBlockContent, TableContent))
            ),
            contents=contents,
            send_groups=[
                SendGroup(contents=[TextContent(title), *contents], render_card=False)
            ],
            comments=comments,
            comment_count=comment_count,
        )

    @staticmethod
    def _article_component(node: Tag) -> CodeBlockContent | TableContent | None:
        if node.name == "table":
            return parse_article_table(node)
        if node.name != "pre":
            return None
        code = node.find("code", recursive=False)
        source = code if isinstance(code, Tag) else node
        text = "".join(
            str(part) if isinstance(part, NavigableString) else "\n"
            for part in source.descendants
            if (isinstance(part, NavigableString) and not isinstance(part, HTMLComment))
            or (isinstance(part, Tag) and part.name == "br")
        )
        if not text.strip():
            return None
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

    async def _fetch_comments(
        self, article_id: str, url: str
    ) -> tuple[list[Comment], int | None]:
        limit = self.cfg.rules.max_comments or 0
        if limit <= 0:
            return [], None

        payload = await fetch_comment_json(
            self.session,
            f"https://blog.csdn.net/phoenix/web/v1/comment/list/{article_id}",
            "POST",
            params={"page": 1, "size": limit, "fold": "unfold", "commentId": ""},
            headers={"Referer": url},
        )
        data = payload.get("data")
        if payload.get("code") != 200 or not isinstance(data, dict):
            return [], None

        total = parse_comment_count(data.get("count"))
        rows = data.get("list")
        if not isinstance(rows, list):
            return [], total

        comments = []
        for entry in rows:
            match entry:
                case {"info": {"content": str(html)} as row}:
                    text, pictures = html_comment_content(
                        html, url, self.IMAGE_HOSTS, self.downloader
                    )
                    if not text and not pictures:
                        continue
                    author = row.get("nickName")
                    if not isinstance(author, str) or not author.strip():
                        author = row.get("userName")
                    avatar_url = comment_media_url(row.get("avatar"), self.IMAGE_HOSTS)
                    comments.append(
                        Comment(
                            author=author.strip() if isinstance(author, str) else "",
                            text=text,
                            pictures=pictures,
                            like_count=parse_comment_count(row.get("digg")),
                            avatar=self.downloader.download(
                                avatar_url, default_suffix=".jpg"
                            )
                            if avatar_url
                            else None,
                        )
                    )
                    if len(comments) == limit:
                        break
        return comments, total

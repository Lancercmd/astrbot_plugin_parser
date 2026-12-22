"""Preview public Fanqie novels and chapters."""

import re
from typing import ClassVar
from urllib.parse import parse_qs, urljoin, urlsplit

from ...config import PluginConfig
from ...constants import COMMON_HEADER
from ...downloaders import AiohttpDownloader
from ...exception import ContentUnavailableError, ParseException
from ...models import (
    Author,
    ImageContent,
    LinkContent,
    Platform,
    Post,
    TextContent,
)
from ...utils.time import format_friendly_time
from ...utils.url import is_trusted_https_url
from ...utils.webpage import fetch_public_page
from ..base import BaseParser, handle
from .content import (
    NOVEL_ID,
    chapter_id,
    extract_chapter,
    extract_metadata,
    first_text,
    positive_integer,
)


class FanqieParser(BaseParser):
    """Resolve Fanqie share links and preview public book and chapter metadata."""

    platform: ClassVar[Platform] = Platform("fanqie", "番茄小说")
    ORIGIN = "https://fanqienovel.com"
    PAGE_DOMAINS = ("changdunovel.com", "fanqienovel.com")
    IMAGE_DOMAINS = (*PAGE_DOMAINS, "byteimg.com", "fqnovelpic.com")

    def __init__(self, config: PluginConfig):
        super().__init__(config)
        self.downloader = AiohttpDownloader(config, proxy=self.proxy)
        self._resources.push_async_callback(self.downloader.close)

    @handle(
        "changdunovel.com/t/",
        r"(?<![\w.@/-])https://(?:[\w-]+\.)?changdunovel\.com/t/[A-Za-z0-9_-]{1,128}/?(?:\?[^\s<>\"'，。！？]*)?",
    )
    @handle(
        "fanqienovel.com/page/",
        rf"(?<![\w.@/-])https://(?:[\w-]+\.)?fanqienovel\.com/page/{NOVEL_ID}/?(?![\w])",
    )
    async def _parse_book(self, searched: re.Match[str]) -> Post:
        current = searched.group(0)
        book_id = ""
        for _ in range(6):
            if not is_trusted_https_url(current, self.PAGE_DOMAINS):
                raise ContentUnavailableError("番茄小说分享链接跳转到不支持的地址")
            parsed = urlsplit(current)
            if parsed.hostname and parsed.hostname.endswith("fanqienovel.com"):
                if detail := re.fullmatch(rf"/page/({NOVEL_ID})/?", parsed.path):
                    book_id = detail[1]
                    break
            elif ids := parse_qs(parsed.query).get("book_id"):
                if len(ids) == 1 and re.fullmatch(NOVEL_ID, ids[0]):
                    book_id = ids[0]
                    break
            async with self.session.get(
                current, headers=COMMON_HEADER, allow_redirects=False
            ) as response:
                location = response.headers.get("Location")
                if response.status not in {301, 302, 303, 307, 308} or not location:
                    raise ContentUnavailableError("番茄小说分享链接未指向作品")
                current = urljoin(current, location)
        if not book_id:
            raise ParseException("番茄小说分享链接跳转次数过多")
        url = f"{self.ORIGIN}/page/{book_id}"
        html, final_url = await fetch_public_page(
            self.session, url, ("fanqienovel.com",), headers=COMMON_HEADER
        )
        if urlsplit(final_url).path.rstrip("/") != f"/page/{book_id}":
            raise ContentUnavailableError("番茄小说分享链接未指向原作品")
        book = extract_metadata(html, final_url, expected_book_id=book_id)
        if not book.title:
            raise ContentUnavailableError("番茄小说未返回作品信息")

        details = " · ".join(
            part
            for part in (
                book.status,
                " / ".join(book.categories),
                f"{book.word_count:,} 字" if book.word_count else "",
                f"{book.chapter_count:,} 章" if book.chapter_count else "",
            )
            if part
        )
        updated = format_friendly_time(book.updated_at, self.cfg.timezone)
        text = "\n".join(
            part
            for part in (
                details,
                f"最近更新：{updated}" if updated else "",
                book.description,
            )
            if part
        )
        result = Post(
            platform=self.platform,
            url=final_url,
            title=book.title,
            updated_at=book.updated_at,
            author=(
                Author(
                    book.author,
                    avatar=(
                        self.downloader.download(book.avatar_url, default_suffix=".jpg")
                        if is_trusted_https_url(book.avatar_url, self.IMAGE_DOMAINS)
                        else None
                    ),
                )
                if book.author
                else None
            ),
            contents=[TextContent(text)] if text else [],
        )
        if is_trusted_https_url(book.cover_url, self.IMAGE_DOMAINS):
            result.contents.append(
                ImageContent(
                    self.downloader.download(book.cover_url, default_suffix=".jpg")
                )
            )
        if book.first_chapter_id and book.first_chapter_id != book.latest_chapter_id:
            result.contents.append(
                LinkContent(
                    url=f"{self.ORIGIN}/reader/{book.first_chapter_id}",
                    title="开始阅读",
                )
            )
        if book.latest_chapter_id:
            title = (
                f"最新章节：{book.latest_chapter_title}"
                if book.latest_chapter_title
                else "最新章节"
            )
            result.contents.append(
                LinkContent(
                    url=f"{self.ORIGIN}/reader/{book.latest_chapter_id}", title=title
                )
            )
        return result

    @handle(
        "fanqienovel.com/reader/",
        rf"(?<![\w.@/-])https://(?:[\w-]+\.)?fanqienovel\.com/reader/({NOVEL_ID})/?"
        r"(?=$|[\s?#<>\"'\])，。！？）】])",
    )
    async def _parse_chapter(self, searched: re.Match[str]) -> Post:
        item_id = searched[1]
        path = f"/reader/{item_id}"
        html, final_url = await fetch_public_page(
            self.session,
            f"{self.ORIGIN}{path}",
            ("fanqienovel.com",),
            headers=COMMON_HEADER,
        )
        if urlsplit(final_url).path.rstrip("/") != path:
            raise ContentUnavailableError("番茄小说链接未指向原章节")
        chapter = extract_chapter(html, item_id)
        title = first_text(chapter, ("title",))
        if not title:
            raise ContentUnavailableError("番茄小说未返回章节信息")

        author = first_text(chapter, ("author",))
        book_name = first_text(chapter, ("bookName",))
        words = positive_integer(chapter.get("chapterWordNumber"))
        details = " · ".join(
            part
            for part in (
                f"《{book_name}》" if book_name else "",
                f"{words:,} 字" if words else "",
            )
            if part
        )
        result = Post(
            platform=self.platform,
            url=final_url,
            title=title,
            author=Author(author) if author else None,
            contents=[TextContent(details)] if details else [],
            timestamp=positive_integer(chapter.get("firstPassTime")),
        )
        if book_id := chapter_id(chapter.get("bookId")):
            result.contents.append(
                LinkContent(url=f"{self.ORIGIN}/page/{book_id}", title="作品主页")
            )
        return result

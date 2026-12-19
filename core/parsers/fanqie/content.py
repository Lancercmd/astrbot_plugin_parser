"""Extract metadata from a public novel page."""

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import replace
from html import unescape
from html.parser import HTMLParser
from urllib.parse import urljoin

from .models import NovelMetadata

NOVEL_ID = r"[0-9]{1,32}"


class SharePageParser(HTMLParser):
    """Collect metadata tags and structured scripts from the page."""

    def __init__(self) -> None:
        super().__init__()
        self.meta: dict[str, str] = {}
        self.json_scripts: list[str] = []
        self._script_type = ""
        self._script_chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = {key.lower(): value for key, value in attrs if value is not None}
        if tag.lower() == "meta":
            key = (attributes.get("property") or attributes.get("name") or "").lower()
            content = attributes.get("content", "").strip()
            if key and content and key not in self.meta:
                self.meta[key] = unescape(content)
        elif tag.lower() == "script":
            self._script_type = attributes.get("type", "").lower()
            self._script_chunks = []

    def handle_data(self, data: str) -> None:
        if self._script_type:
            self._script_chunks.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() != "script" or not self._script_type:
            return
        if "json" in self._script_type:
            script = "".join(self._script_chunks).strip()
            if script:
                self.json_scripts.append(script)
        self._script_type = ""
        self._script_chunks = []


def extract_metadata(
    html_text: str,
    base_url: str,
    *,
    expected_book_id: str = "",
) -> NovelMetadata:
    parser = SharePageParser()
    parser.feed(html_text)
    metadata = NovelMetadata()
    page: Mapping[str, object] = {}
    for payload in iter_payloads(html_text, parser.json_scripts):
        if (
            isinstance(payload, Mapping)
            and isinstance(state := payload.get("page"), Mapping)
            and mapping_matches_book(state, expected_book_id)
        ):
            page = state
        for mapping in iter_mappings(payload):
            if expected_book_id and not mapping_matches_book(mapping, expected_book_id):
                continue
            candidate = metadata_from_mapping(mapping, base_url)
            if candidate.title:
                metadata = candidate.with_fallback(metadata)
                if all(
                    (
                        metadata.title,
                        metadata.author,
                        metadata.description,
                        metadata.cover_url,
                    )
                ):
                    break
    metadata = metadata.with_fallback(metadata_from_meta(parser.meta, base_url))
    if not page:
        return metadata

    categories = page.get("categoryV2")
    if isinstance(categories, str):
        try:
            categories = json.loads(categories)
        except (ValueError, RecursionError):
            categories = None
    tags = (
        tuple(
            dict.fromkeys(
                name
                for category in categories
                if isinstance(category, Mapping)
                and (name := first_text(category, ("Name",)))
            )
        )
        if isinstance(categories, list)
        else ()
    )
    volumes = page.get("chapterListWithVolume")
    chapters = (
        chapter
        for volume in (volumes if isinstance(volumes, list) else ())
        if isinstance(volume, list)
        for chapter in volume
        if isinstance(chapter, Mapping)
    )
    return replace(
        metadata_from_mapping(page, base_url).with_fallback(metadata),
        avatar_url=absolute_url(first_text(page, ("avatarUri",)), base_url),
        status={"0": "已完结", "1": "连载中"}.get(
            first_text(page, ("creationStatus",)), ""
        ),
        categories=tags,
        word_count=positive_integer(page.get("wordNumber")),
        chapter_count=positive_integer(page.get("chapterTotal")),
        updated_at=positive_integer(page.get("lastPublishTime")),
        first_chapter_id=next(
            (
                item_id
                for chapter in chapters
                if (item_id := chapter_id(chapter.get("itemId")))
            ),
            "",
        ),
        latest_chapter_id=chapter_id(page.get("lastChapterItemId")),
        latest_chapter_title=first_text(page, ("lastChapterTitle",)),
    )


def extract_chapter(html_text: str, expected_item_id: str) -> Mapping[str, object]:
    """Read the matching public reader-page entry.

    Args:
        html_text: HTML returned by the reader page.
        expected_item_id: Chapter ID in the requested URL.

    Returns:
        Reader metadata for the requested chapter, or an empty mapping.
    """
    for payload in iter_payloads(html_text, ()):
        if (
            isinstance(payload, Mapping)
            and isinstance(reader := payload.get("reader"), Mapping)
            and isinstance(chapter := reader.get("chapterData"), Mapping)
            and chapter_id(chapter.get("itemId")) == expected_item_id
        ):
            return chapter
    return {}


def chapter_id(value: object) -> str:
    """Return a decimal Fanqie ID suitable for use in a URL path."""
    if isinstance(value, (int, str)) and re.fullmatch(NOVEL_ID, str(value)):
        return str(value)
    return ""


def positive_integer(value: object) -> int | None:
    """Return a positive platform count or Unix timestamp in seconds."""
    if isinstance(value, (int, str)) and re.fullmatch(r"[0-9]{1,10}", str(value)):
        return int(value) or None
    return None


def iter_payloads(html_text: str, json_scripts: Iterable[str]) -> Iterable[object]:
    for script in json_scripts:
        try:
            yield json.loads(script)
        except (json.JSONDecodeError, RecursionError):
            continue
    pattern = re.compile(
        r"(?:window\.)?(?:__INITIAL_STATE__|__NEXT_DATA__|__NUXT__|_ROUTER_DATA)\s*=\s*"
    )
    for match in pattern.finditer(html_text):
        try:
            payload, _ = json.JSONDecoder().raw_decode(html_text, match.end())
        except (json.JSONDecodeError, RecursionError):
            continue
        yield payload


def iter_mappings(value: object, depth: int = 0) -> Iterable[Mapping[str, object]]:
    if depth > 20:
        return
    if isinstance(value, Mapping):
        yield value
        for child in value.values():
            yield from iter_mappings(child, depth + 1)
    elif isinstance(value, list):
        for child in value:
            yield from iter_mappings(child, depth + 1)


def mapping_matches_book(mapping: Mapping[str, object], expected_book_id: str) -> bool:
    value = mapping.get("bookId") or mapping.get("book_id")
    return isinstance(value, (str, int)) and str(value) == expected_book_id


def metadata_from_mapping(
    mapping: Mapping[str, object], base_url: str
) -> NovelMetadata:
    title = first_text(mapping, ("book_name", "bookName", "title", "name"))
    if not title:
        return NovelMetadata()
    return NovelMetadata(
        title=title,
        author=first_text(mapping, ("author", "author_name", "authorName")),
        description=first_text(
            mapping,
            ("abstract", "description", "book_abstract", "bookAbstract", "intro"),
        ),
        cover_url=absolute_url(
            first_text(
                mapping,
                (
                    "thumb_url",
                    "thumbUrl",
                    "thumbUri",
                    "cover_url",
                    "coverUrl",
                    "book_cover",
                    "bookCover",
                    "image",
                ),
            ),
            base_url,
        ),
    )


def metadata_from_meta(meta: Mapping[str, str], base_url: str) -> NovelMetadata:
    return NovelMetadata(
        title=clean_text(meta.get("og:title", "") or meta.get("twitter:title", "")),
        author=clean_text(meta.get("author", "") or meta.get("book:author", "")),
        description=clean_text(
            meta.get("og:description", "") or meta.get("description", "")
        ),
        cover_url=absolute_url(
            meta.get("og:image", "") or meta.get("twitter:image", ""), base_url
        ),
    )


def first_text(mapping: Mapping[str, object], keys: Iterable[str]) -> str:
    for key in keys:
        value = mapping.get(key)
        if isinstance(value, (str, int, float)) and not isinstance(value, bool):
            text = clean_text(str(value))
            if text:
                return text
    return ""


def clean_text(value: str) -> str:
    return " ".join(unescape(value).split())


def absolute_url(value: str, base_url: str) -> str:
    return urljoin(base_url, value.replace("\\u002F", "/")) if value else ""

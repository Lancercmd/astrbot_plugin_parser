"""Exercise Fanqie parser behavior."""

import json

import pytest

from data.plugins.astrbot_plugin_parser.core.exception import (
    ContentUnavailableError,
)
from data.plugins.astrbot_plugin_parser.core.models import ImageContent, LinkContent
from data.plugins.astrbot_plugin_parser.core.parsers import FanqieParser
from data.plugins.astrbot_plugin_parser.tests.parsers.cases import (
    body_text,
    contents_of_type,
)


@pytest.mark.asyncio
async def test_fanqie_share_resolves_book_metadata(
    make_parser, http, response, body_response
):
    parser = make_parser(FanqieParser)
    share_url = "https://changdunovel.com/t/example"
    book_url = "https://fanqienovel.com/page/12345"
    http.get.side_effect = [
        response(status=302, headers={"Location": book_url}),
        body_response(
            """<meta property="og:title" content="Book"><meta name="author" content="Lin">
            <meta property="og:description" content="Synopsis">
            <meta property="og:image" content="https://p1.byteimg.com/cover.jpg">"""
        ),
    ]
    result = await parser.parse(*parser.search_url(share_url))

    assert result.url == book_url
    assert result.title == "Book"
    assert result.author and result.author.name == "Lin"
    assert body_text(result) == "Synopsis"
    assert len(contents_of_type(result, ImageContent)) == 1


@pytest.mark.asyncio
async def test_fanqie_book_previews_public_details_and_chapter_links(
    make_parser, http, body_response, downloader
):
    parser = make_parser(FanqieParser)
    book_url = "https://fanqienovel.com/page/12345"
    state = {
        "page": {
            "bookId": "12345",
            "bookName": "Book",
            "author": "Lin",
            "avatarUri": "https://p3-reading.fqnovelpic.com/avatar.jpg",
            "abstract": "Synopsis",
            "creationStatus": 0,
            "categoryV2": json.dumps([{"Name": "History"}, {"Name": "Adventure"}]),
            "wordNumber": 120000,
            "chapterTotal": "42",
            "chapterListWithVolume": [[{"itemId": "10001", "title": "Opening"}]],
            "lastChapterItemId": "10042",
            "lastChapterTitle": "Ending",
        }
    }
    http.get.side_effect = [
        body_response(f"<script>window.__INITIAL_STATE__={json.dumps(state)}</script>")
    ]

    result = await parser.parse(*parser.search_url(book_url))

    assert result.title == "Book"
    assert result.author and result.author.avatar
    downloader.download.assert_called_once_with(
        "https://p3-reading.fqnovelpic.com/avatar.jpg", default_suffix=".jpg"
    )
    assert (
        body_text(result)
        == "已完结 · History / Adventure · 120,000 字 · 42 章\nSynopsis"
    )
    assert result.contents[1:] == [
        LinkContent("https://fanqienovel.com/reader/10001", title="开始阅读"),
        LinkContent("https://fanqienovel.com/reader/10042", title="最新章节：Ending"),
    ]


@pytest.mark.asyncio
async def test_fanqie_reader_preview_uses_only_matching_chapter_metadata(
    make_parser, http, body_response
):
    parser = make_parser(FanqieParser, cookies="session=fixture")
    chapter_url = "https://fanqienovel.com/reader/10001"
    chapter = {
        "itemId": "10001",
        "bookId": "12345",
        "title": "Opening",
        "bookName": "Book",
        "author": "Lin",
        "chapterWordNumber": "2000",
        "firstPassTime": "1768059102",
        "content": "Chapter body",
    }
    state = {"reader": {"chapterData": chapter}}
    http.get.side_effect = [
        body_response(f"<script>window.__INITIAL_STATE__={json.dumps(state)}</script>")
    ]
    result = await parser.parse(*parser.search_url(f"({chapter_url}?from=share)"))
    assert result.url == chapter_url
    assert result.title == "Opening"
    assert body_text(result) == "《Book》 · 2,000 字"
    assert result.timestamp == 1768059102
    assert result.contents[1:] == [
        LinkContent("https://fanqienovel.com/page/12345", title="作品主页")
    ]
    assert "Cookie" not in http.get.call_args.kwargs["headers"]

    chapter["itemId"] = "10002"
    http.get.side_effect = [
        body_response(f"<script>window.__INITIAL_STATE__={json.dumps(state)}</script>")
    ]
    with pytest.raises(ContentUnavailableError):
        await parser.parse(*parser.search_url(chapter_url))

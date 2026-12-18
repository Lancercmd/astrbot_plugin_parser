"""Test Pixiv artwork search, work parsing, and comments."""

from dataclasses import replace
from datetime import datetime
from unittest.mock import AsyncMock, call
from urllib.parse import parse_qs, quote, urlsplit

import httpx
import pytest

from data.plugins.astrbot_plugin_parser.core.exception import ParseException
from data.plugins.astrbot_plugin_parser.core.models import (
    FileContent,
    ImageContent,
    StickerContent,
    TextContent,
)
from data.plugins.astrbot_plugin_parser.core.parsers import PixivParser
from data.plugins.astrbot_plugin_parser.tests.parsers.cases import CASES, download_calls


@pytest.mark.asyncio
async def test_search_returns_safe_artworks_with_parseable_urls(
    make_parser, downloader
):
    parser = make_parser(PixivParser)
    keyword = "初音ミク / 雪"
    thumbnail = "https://i.pximg.net/pixiv-cover.jpg"
    artwork = {
        "id": "123",
        "title": "Sample artwork",
        "userName": "Alice",
        "url": thumbnail,
        "xRestrict": 0,
    }
    other = {**artwork, "id": "124", "url": "https://example.invalid/cover.jpg"}

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.raw_path.split(b"?")[0].decode() == (
            f"/ajax/search/artworks/{quote(keyword, safe='')}"
        )
        assert request.url.params["word"] == keyword
        assert request.url.params["p"] == "2"
        assert request.url.params["mode"] == "safe"
        assert request.url.params["s_mode"] == "s_tag"
        return httpx.Response(
            200,
            json={
                "error": False,
                "body": {
                    "illustManga": {
                        "data": [
                            {**artwork, "id": "111", "xRestrict": 1},
                            {**artwork, "id": "112", "xRestrict": 2},
                            {**artwork, "id": "113", "xRestrict": None},
                            {**artwork, "id": "../123"},
                            artwork,
                            other,
                            {**artwork, "id": "125"},
                        ]
                    }
                },
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        parser.api._client = client
        results = await parser.search(f" {keyword} ", page=2, count=2)

    assert parser.supports_search
    assert [result.item_id for result in results] == ["123", "124"]
    first, second = results
    assert first.platform == "pixiv"
    assert first.url == "https://www.pixiv.net/artworks/123"
    assert parser.search_url(first.url)[1]["pid"] == first.item_id
    assert first.title == artwork["title"]
    assert first.author == first.subtitle == artwork["userName"]
    assert first.thumbnail == thumbnail and first.thumbnail_via_server
    assert not second.thumbnail and not second.thumbnail_via_server
    assert not download_calls(downloader, ".jpg")
    assert isinstance(parser.search_thumbnail(first), ImageContent)
    assert parser.search_thumbnail(replace(first, thumbnail=other["url"])) is None
    assert download_calls(downloader, ".jpg") == [
        call(thumbnail, default_suffix=".jpg")
    ]


@pytest.mark.asyncio
async def test_search_accepts_empty_pixiv_result_page(make_parser):
    parser = make_parser(PixivParser)
    response = httpx.Response(200, json={"body": {"illustManga": {"data": []}}})
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: response)
    ) as client:
        parser.api._client = client
        assert await parser.search("no matching tag") == []


@pytest.mark.asyncio
async def test_search_reports_invalid_pixiv_result_page(make_parser):
    parser = make_parser(PixivParser)
    response = httpx.Response(200, json={"body": {"illustManga": {"data": None}}})
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: response)
    ) as client:
        parser.api._client = client
        with pytest.raises(ParseException, match="Pixiv API"):
            await parser.search("example")


@pytest.mark.asyncio
async def test_novel_shares_cleaned_text_between_preview_and_delivery(
    make_parser, monkeypatch, tmp_path
):
    parser = make_parser(PixivParser)
    get_novel = AsyncMock(
        return_value={
            "xRestrict": 0,
            "commentCount": 0,
            "title": "Sample novel",
            "userId": "7",
            "content": "Chapter one[newpage]Chapter two",
        }
    )
    monkeypatch.setattr(parser.api, "get_novel_detail", get_novel)
    monkeypatch.setattr(
        parser.api, "get_user_detail", AsyncMock(return_value={"name": "Alice"})
    )
    case = CASES["pixiv"]["novel"]
    url = case.url
    novel_id = parse_qs(urlsplit(url).query)["id"][0]

    result = await parser.parse(*parser.search_url(url))

    get_novel.assert_awaited_once_with(novel_id)
    assert result.url == url
    assert result.title == "Sample novel"
    assert result.author and result.author.name == "Alice"
    (novel,) = result.contents
    assert isinstance(novel, TextContent)
    assert result.send_groups[0].contents == [novel]
    assert novel.export_filename == f"pixiv_{novel_id}.txt"
    assert novel.text == "Chapter one\n\n---\n\nChapter two"
    assert not list(tmp_path.glob("*.txt"))


@pytest.mark.asyncio
async def test_illustration_returns_original_image(
    make_parser, monkeypatch, downloader
):
    parser = make_parser(PixivParser)
    cover = "https://i.pximg.net/cover.jpg"
    original = "https://i.pximg.net/original.jpg"
    monkeypatch.setattr(
        parser.api,
        "get_illust_detail",
        AsyncMock(
            return_value={
                "xRestrict": 0,
                "commentCount": 0,
                "title": "Sample illustration",
                "userId": "7",
                "urls": {"regular": cover},
            }
        ),
    )
    monkeypatch.setattr(
        parser.api, "get_user_detail", AsyncMock(return_value={"name": "Alice"})
    )
    get_pages = AsyncMock(
        return_value=[
            {"urls": {"original": original}, "width": 640, "height": 480},
        ]
    )
    monkeypatch.setattr(parser.api, "get_pages", get_pages)
    url = CASES["pixiv"]["illustration"].url

    result = await parser.parse(*parser.search_url(url))

    get_pages.assert_awaited_once_with(urlsplit(url).path.rsplit("/", 1)[-1])
    assert result.title == "Sample illustration"
    assert result.author and result.author.name == "Alice"
    (image,) = result.send_groups[0].contents
    assert isinstance(image, ImageContent)
    assert image.dimensions == (640, 480)
    assert [request.args[0] for request in download_calls(downloader, ".jpg")] == [
        cover,
        original,
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "max_page", [0, 1, 2], ids=["unlimited", "over-limit", "at-limit"]
)
async def test_manga_honors_page_limit(max_page, make_parser, monkeypatch, downloader):
    parser = make_parser(PixivParser, max_page=max_page)
    cover = "https://i.pximg.net/manga-cover.jpg"
    monkeypatch.setattr(
        parser.api,
        "get_illust_detail",
        AsyncMock(
            return_value={
                "xRestrict": 0,
                "commentCount": 0,
                "illustType": 1,
                "pageCount": 2,
                "title": "Sample manga",
                "userId": "7",
                "urls": {"regular": cover},
            }
        ),
    )
    monkeypatch.setattr(
        parser.api, "get_user_detail", AsyncMock(return_value={"name": "Alice"})
    )
    get_pages = AsyncMock(
        return_value=[
            {"urls": {"original": f"https://i.pximg.net/page-{index}.jpg"}}
            for index in range(2)
        ]
    )
    monkeypatch.setattr(parser.api, "get_pages", get_pages)

    result = await parser.parse(*parser.search_url("pixivid 123"))

    assert download_calls(downloader, ".jpg") == [call(cover, default_suffix=".jpg")]
    assert result.title == "Sample manga"
    (attachment,) = result.send_groups[0].contents
    if max_page == 1:
        get_pages.assert_not_awaited()
        assert attachment is result.img_contents[0]
    else:
        get_pages.assert_awaited_once_with("123")
        assert isinstance(attachment, FileContent)
        assert attachment.name == "pixiv_123.pdf"


@pytest.mark.asyncio
@pytest.mark.parametrize("restriction", [1, 2, None], ids=["r18", "r18g", "unknown"])
async def test_restricted_illustration_skips_media(
    restriction, make_parser, monkeypatch, downloader
):
    parser = make_parser(PixivParser)
    monkeypatch.setattr(
        parser.api,
        "get_illust_detail",
        AsyncMock(return_value={"xRestrict": restriction, "commentCount": 5}),
    )
    get_pages = AsyncMock()
    monkeypatch.setattr(parser.api, "get_pages", get_pages)
    get_comments = AsyncMock()
    monkeypatch.setattr(parser.api, "get_comments", get_comments)

    url = CASES["pixiv"]["illustration"].url
    result = await parser.parse(*parser.search_url(url))

    assert not result.contents
    assert result.extra_info and "R18" in result.extra_info
    get_pages.assert_not_awaited()
    get_comments.assert_not_awaited()
    assert not download_calls(downloader, ".jpg")


@pytest.mark.asyncio
@pytest.mark.parametrize("work", ["illustration", "manga-cover", "novel"])
async def test_parse_attaches_comment_threads(work, make_parser, downloader):
    parser = make_parser(PixivParser, max_page=1)
    parser.cfg.rules.max_comments = 2
    is_novel = work == "novel"
    kind = "novels" if is_novel else "illusts"
    identifier = "novel_id" if is_novel else "illust_id"
    detail_path = "/ajax/novel/123" if is_novel else "/ajax/illust/123"
    url = (
        "https://www.pixiv.net/novel/show.php?id=123"
        if is_novel
        else "https://www.pixiv.net/artworks/123"
    )
    requests = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request.url.path)
        match request.url.path:
            case path if path == detail_path:
                body = {
                    "xRestrict": 0,
                    "title": "Sample work",
                    "userId": "7",
                    "illustType": 1 if work == "manga-cover" else 0,
                    "pageCount": 2,
                    "content": "A chapter",
                    "commentOff": 0,
                    "commentCount": 10,
                }
            case "/ajax/user/7":
                body = {"name": "Creator"}
            case "/ajax/illust/123/pages" if work == "illustration":
                body = [{"urls": {"original": "https://i.pximg.net/page.jpg"}}]
            case path if path == f"/ajax/{kind}/comments/roots":
                assert dict(request.url.params) == {
                    identifier: "123",
                    "offset": "0",
                    "limit": "2",
                }
                body = {
                    "comments": [
                        {"id": "1", "userName": "Alice", "stampId": "304"},
                        {
                            "id": "2",
                            "userName": "Bob",
                            "comment": "Nice",
                            "hasReplies": True,
                        },
                        {"id": "3", "comment": "Over the configured limit"},
                    ],
                    "hasNext": True,
                }
            case path if path == f"/ajax/{kind}/comments/replies":
                assert dict(request.url.params) == {"comment_id": "2", "page": "1"}
                body = {
                    "comments": [
                        {
                            "id": str(index),
                            "userName": "Creator",
                            "replyToUserName": "Bob",
                            "comment": f"Thanks &amp; hi {index}",
                            "commentDate": "2026-10-05 01:00",
                        }
                        for index in range(1, 5)
                    ],
                    "hasNext": True,
                }
            case _:
                pytest.fail(f"Unexpected Pixiv request to {request.url}")
        return httpx.Response(200, json={"error": False, "body": body})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        parser.api._client = client
        result = await parser.parse(*parser.search_url(url))

    assert result.comment_count == 10
    assert [comment.author for comment in result.comments] == ["Alice", "Bob"]
    stamp, thread = result.comments
    (sticker,) = stamp.body
    assert isinstance(sticker, StickerContent)
    assert stamp.text == sticker.fallback_text == "[贴纸]"
    assert call(
        "https://s.pximg.net/common/images/stamp/generated-stamps/304_s.jpg",
        default_suffix=".jpg",
    ) in download_calls(downloader, ".jpg")
    assert [reply.text for reply in thread.replies] == [
        "Thanks & hi 1",
        "Thanks & hi 2",
        "Thanks & hi 3",
    ]
    assert thread.replies[0].reply_to == "Bob"
    assert thread.replies[0].timestamp == int(
        datetime.fromisoformat("2026-10-05T01:00:00+09:00").timestamp()
    )
    assert requests.count(f"/ajax/{kind}/comments/roots") == 1
    assert requests.count(f"/ajax/{kind}/comments/replies") == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("limit", "closed", "failed_endpoint"),
    [(0, 0, None), (3, 1, None), (3, 0, "roots"), (3, 0, "replies")],
    ids=["disabled", "closed", "roots-offline", "replies-offline"],
)
async def test_parse_preserves_novel_when_comments_are_unavailable(
    limit, closed, failed_endpoint, make_parser
):
    parser = make_parser(PixivParser)
    parser.cfg.rules.max_comments = limit
    comment_requests = []

    def respond(request: httpx.Request) -> httpx.Response:
        match request.url.path:
            case "/ajax/novel/123":
                body = {
                    "xRestrict": 0,
                    "userId": "7",
                    "title": "Visible novel",
                    "content": "A chapter",
                    "commentOff": closed,
                    "commentCount": 10,
                }
            case "/ajax/user/7":
                body = {"name": "Creator"}
            case "/ajax/novels/comments/roots":
                comment_requests.append("roots")
                if failed_endpoint == "roots":
                    return httpx.Response(200, text="Invalid JSON")
                body = {
                    "comments": [{"id": "1", "comment": "Nice", "hasReplies": True}]
                }
            case "/ajax/novels/comments/replies":
                comment_requests.append("replies")
                return httpx.Response(503)
            case _:
                pytest.fail(f"Unexpected Pixiv request to {request.url}")
        return httpx.Response(200, json={"error": False, "body": body})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        parser.api._client = client
        result = await parser.parse(
            *parser.search_url("https://www.pixiv.net/novel/show.php?id=123")
        )

    assert result.title == "Visible novel"
    (novel,) = result.contents
    assert isinstance(novel, TextContent)
    assert novel.text == "A chapter"
    if failed_endpoint == "replies":
        assert comment_requests == ["roots", "replies"]
        (comment,) = result.comments
        assert comment.text == "Nice"
        assert not comment.replies
    else:
        assert comment_requests == (["roots"] if failed_endpoint == "roots" else [])
        assert not result.comments

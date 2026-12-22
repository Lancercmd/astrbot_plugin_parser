"""Test AllCPP public previews and search."""

import json
from datetime import UTC, datetime
from urllib.parse import urlsplit

import pytest

from data.plugins.astrbot_plugin_parser.core.models import (
    GalleryContent,
    ImageContent,
    MarkdownContent,
    MediaSource,
    TextContent,
)
from data.plugins.astrbot_plugin_parser.core.parsers.allcpp import AllcppParser
from data.plugins.astrbot_plugin_parser.tests.parsers.cases import (
    CASES,
    download_calls,
)


@pytest.mark.asyncio
@pytest.mark.parametrize("with_gallery", [False, True])
async def test_exhibit_keeps_public_cover_separate_from_gallery(
    make_parser, http, response, downloader, with_gallery
):
    parser = make_parser(AllcppParser)
    cover = "https://cdn.example/cover.jpg"
    pages = ["https://cdn.example/first.jpg", "https://cdn.example/second.jpg"]
    http.get.side_effect = [
        response(
            html='<h1 class="djs-info-title">Sample exhibit</h1>'
            f'<a class="djs-info-cover" href="{cover}">Preview</a>'
        ),
        response([{"works": {"pics": [{"picUrl": url} for url in pages]}}])
        if with_gallery
        else response(status=403),
    ]
    case = CASES["allcpp"]["exhibit"]
    url = case.url

    result = await parser.parse(*parser.search_url(url))

    assert result.title == "Sample exhibit"
    assert result.url == url
    assert isinstance(result.contents[1], ImageContent)
    if with_gallery:
        gallery = result.contents[2]
        assert isinstance(gallery, GalleryContent)
        assert [type(item) for item in gallery.items] == [ImageContent, ImageContent]
    else:
        assert len(result.contents) == 2
    assert [request.args[0] for request in download_calls(downloader, ".jpg")] == [
        cover,
        *(pages if with_gallery else []),
    ]
    exhibit_id = urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1].removesuffix(".do")
    assert http.get.call_args.kwargs["params"]["id"] == exhibit_id


@pytest.mark.asyncio
async def test_search_interleaves_exhibits_and_works_across_pages(
    make_parser, http, response, downloader
):
    parser = make_parser(AllcppParser, cookies="session=configured")
    exhibits = [
        {
            "doujinshiId": item_id,
            "doujinshiName": f"Exhibit {item_id}",
            "nickname": "Exhibitor",
            "coverPicUrl": "/2026/12/exhibit.png",
        }
        for item_id in range(1, 5)
    ]
    works = [
        {"id": item_id, "name": f"Work {item_id}", "user": {"nickname": "Writer"}}
        for item_id in range(1, 5)
    ]

    def search_response(url, *, params, headers, allow_redirects):
        assert "cookie" not in headers
        assert not allow_redirects
        if url.endswith("/api/doujinshi/getDoujinshiList.do"):
            assert params["searchstring"] == "sample"
            assert params["sellstatus"] == 0
            assert params["pagesize"] == 2
            start = (params["pageindex"] - 1) * params["pagesize"]
            return response(
                {
                    "isSuccess": True,
                    "result": {"list": exhibits[start : start + params["pagesize"]]},
                }
            )
        assert url == "https://works.allcpp.cn/search/works/getList"
        assert params["search"] == "sample"
        assert params["order"] == 1
        assert params["size"] == 2
        start = (params["index"] - 1) * params["size"]
        return response(works[start : start + params["size"]])

    http.get.side_effect = search_response

    first = await parser.search(" sample ", count=3)
    second = await parser.search("sample", page=2, count=3)

    assert http.get.call_count == 4
    assert [item.source_id for item in first] == ["d:1", "w:1", "d:2", "w:2"]
    assert [item.source_id for item in second] == ["d:3", "w:3", "d:4", "w:4"]
    assert [item.title for item in first] == [
        "Exhibit 1",
        "Work 1",
        "Exhibit 2",
        "Work 2",
    ]
    assert [item.author.name for item in first[:2]] == ["Exhibitor", "Writer"]
    assert all(parser.search_url(item.url) for item in first + second)
    assert isinstance(first[0].cover.source, MediaSource)
    assert downloader.download.call_args.args == (
        "https://imagecdn3.allcpp.cn/upload/2026/12/exhibit.png",
    )


@pytest.mark.asyncio
async def test_search_uses_works_when_exhibit_endpoint_redirects(
    make_parser, http, response
):
    parser = make_parser(AllcppParser)
    http.get.side_effect = [
        response(status=302),
        response(
            [
                {"id": -1, "name": "Invalid ID"},
                {
                    "id": 9,
                    "name": "",
                    "pics": [{"pic": {"picUrl": "https://example.org/cover.png"}}],
                },
                {"id": 9, "name": "Duplicate"},
            ]
        ),
    ]

    results = await parser.search("sample")

    assert [(item.source_id, item.title, item.cover) for item in results] == [
        ("w:9", "图文 9", None)
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reply_status", [200, 503, None], ids=["success", "error", "disabled"]
)
async def test_work_reads_public_comments_and_replies(
    make_parser, http, response, reply_status
):
    parser = make_parser(AllcppParser, cookies="session=configured")
    parser.cfg.collection.max_comments = 1
    parser.cfg.collection.fetch_comment_replies = reply_status is not None
    created_at = "2025-08-09T19:47:21.507+0000"
    preview = {
        "id": 6,
        "content": "First reply",
        "user": {"nickname": "Alice"},
        "replyUser": {"nickname": "Writer"},
        "replyDiscussId": 3,
        "replyToDiscussId": 3,
    }
    http.get.side_effect = [
        response(html=json.dumps({"id": 7, "name": "Sample work", "type": 1})),
        response(
            [
                {
                    "id": 3,
                    "user": {"nickname": "Writer", "face": {"picUrl": "/avatar.png"}},
                    "content": "First comment",
                    "createTime": created_at,
                    "replyCount": 2,
                    "previewReplies": [preview],
                },
                {
                    "id": 4,
                    "content": "Beyond the configured limit",
                    "replyCount": 2,
                    "previewReplies": [{"content": "Also returned"}],
                },
            ]
        ),
        response(
            [
                preview,
                {
                    "userId": 5,
                    "content": "Second reply",
                    "replyDiscussId": 3,
                    "replyToDiscussId": 6,
                    "replyUser": {"nickname": "Alice"},
                },
            ],
            status=reply_status or 200,
        ),
    ]

    result = await parser.parse(*parser.search_url("https://www.allcpp.cn/w/7.do"))

    assert result.title == "Sample work"
    comment, second = result.comments
    assert result.comment_count == (5 if reply_status == 200 else 4)
    assert second.text == "Beyond the configured limit"
    assert [reply.text for reply in second.replies] == ["Also returned"]
    assert (comment.author, comment.text, comment.reply_count) == (
        "Writer",
        "First comment",
        2,
    )
    assert comment.timestamp == int(
        datetime(2025, 8, 9, 19, 47, 21, tzinfo=UTC).timestamp()
    )
    assert comment.avatar is not None
    expected = [("Alice", "First reply", "Writer")]
    assert comment.replies[0].source_id == "6"
    if reply_status == 200:
        expected.append(("5", "Second reply", "Alice"))
    assert [(r.author, r.text, r.reply_name) for r in comment.replies] == expected
    assert comment.source_id == "3"
    assert [reply.reply_id for reply in comment.replies] == (
        ["3", "6"] if reply_status == 200 else ["3"]
    )
    comment_url = "https://works.allcpp.cn/rest/works/v2/7/discuss"
    expected_requests = [comment_url]
    if reply_status is not None:
        expected_requests.append(f"{comment_url}/3/replies")
    assert [call.args[0] for call in http.get.call_args_list[1:]] == expected_requests
    assert all(
        "cookie" not in call.kwargs["headers"] for call in http.get.call_args_list
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("max_comments", [0, 3])
async def test_work_survives_disabled_or_unavailable_comments(
    make_parser, http, response, max_comments
):
    parser = make_parser(AllcppParser)
    parser.cfg.collection.max_comments = max_comments
    text = ("Complete work content. " * 10).strip()
    http.get.side_effect = [
        response(
            html=json.dumps(
                {
                    "id": 7,
                    "name": "Sample work",
                    "type": 1,
                    "content": f'<p>{text}</p><img src="/uupload/image/test.jpg"><p>After image.</p>',
                    "pics": [
                        {
                            "pic": {
                                "picUrl": "https://imagecdn3.allcpp.cn/uupload/image/test.jpg"
                            }
                        }
                    ],
                }
            )
        ),
        response(status=503),
    ]

    result = await parser.parse(*parser.search_url("https://www.allcpp.cn/w/7.do"))

    assert result.title == "Sample work"
    assert result.source_id == "w:7"
    header, before, picture, after = result.contents
    assert isinstance(header, TextContent) and "Sample work" in header.text
    assert isinstance(before, MarkdownContent) and before.text.strip() == text
    assert isinstance(picture, ImageContent)
    assert isinstance(after, MarkdownContent) and after.text.strip() == "After image."
    assert result.comments == []
    assert result.comment_count is None
    assert http.get.call_count == (2 if max_comments else 1)

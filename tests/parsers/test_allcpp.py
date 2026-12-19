"""Test AllCPP public previews and search."""

import json
from datetime import UTC, datetime
from urllib.parse import urlsplit

import pytest

from data.plugins.astrbot_plugin_parser.core.parsers.allcpp import AllcppParser
from data.plugins.astrbot_plugin_parser.tests.parsers.cases import CASES, download_calls


@pytest.mark.asyncio
async def test_exhibit_keeps_public_cover_when_gallery_requires_login(
    make_parser, http, response, downloader
):
    parser = make_parser(AllcppParser)
    cover = "https://cdn.example/cover.jpg"
    http.get.side_effect = [
        response(
            html='<h1 class="djs-info-title">Sample exhibit</h1>'
            f'<a class="djs-info-cover" href="{cover}">Preview</a>'
        ),
        response(status=403),
    ]
    case = CASES["allcpp"]["exhibit"]
    url = case.url

    result = await parser.parse(*parser.search_url(url))

    assert result.title == "Sample exhibit"
    assert result.url == url
    assert len(result.img_contents) == 1
    assert len(download_calls(downloader, ".jpg")) == 1
    assert download_calls(downloader, ".jpg")[-1].args == (cover,)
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
            return response(
                {"isSuccess": True, "result": {"list": exhibits[: params["pagesize"]]}}
            )
        assert url == "https://works.allcpp.cn/search/works/getList"
        assert params["search"] == "sample"
        assert params["order"] == 1
        return response(works[: params["size"]])

    http.get.side_effect = search_response

    first = await parser.search(" sample ", count=3)
    second = await parser.search("sample", page=2, count=3)

    assert [item.item_id for item in first] == ["d:1", "w:1", "d:2"]
    assert [item.item_id for item in second] == ["w:2", "d:3", "w:3"]
    assert [item.title for item in first] == ["Exhibit 1", "Work 1", "Exhibit 2"]
    assert [item.author for item in first[:2]] == ["Exhibitor", "Writer"]
    assert all(parser.search_url(item.url) for item in first + second)
    assert first[0].thumbnail_via_server
    downloader.download.assert_not_called()
    assert parser.search_thumbnail(first[0]) is not None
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

    assert [(item.item_id, item.title, item.thumbnail) for item in results] == [
        ("w:9", "图文 9", "")
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("reply_status", [200, 503])
async def test_work_reads_public_comments_and_replies(
    make_parser, http, response, reply_status
):
    parser = make_parser(AllcppParser, cookies="session=configured")
    parser.cfg.rules.max_comments = 1
    created_at = "2025-08-09T19:47:21.507+0000"
    preview = {
        "content": "First reply",
        "user": {"nickname": "Alice"},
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
                {"id": 4, "content": "Beyond the configured limit"},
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
            status=reply_status,
        ),
    ]

    result = await parser.parse(*parser.search_url("https://www.allcpp.cn/w/7.do"))

    assert result.title == "Sample work"
    (comment,) = result.comments
    assert (comment.author, comment.text, comment.reply_count) == (
        "Writer",
        "First comment",
        2,
    )
    assert comment.timestamp == int(
        datetime(2025, 8, 9, 19, 47, 21, tzinfo=UTC).timestamp()
    )
    assert comment.avatar is not None
    expected = [("Alice", "First reply", "")]
    if reply_status == 200:
        expected.append(("5", "Second reply", "Alice"))
    assert [(r.author, r.text, r.reply_to) for r in comment.replies] == expected
    assert [call.args[0] for call in http.get.call_args_list[1:]] == [
        "https://works.allcpp.cn/rest/works/v2/7/discuss",
        "https://works.allcpp.cn/rest/works/v2/7/discuss/3/replies",
    ]
    assert all(
        "cookie" not in call.kwargs["headers"] for call in http.get.call_args_list
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("max_comments", [0, 3])
async def test_work_survives_disabled_or_unavailable_comments(
    make_parser, http, response, max_comments
):
    parser = make_parser(AllcppParser)
    parser.cfg.rules.max_comments = max_comments
    http.get.side_effect = [
        response(html=json.dumps({"id": 7, "name": "Sample work"})),
        response(status=503),
    ]

    result = await parser.parse(*parser.search_url("https://www.allcpp.cn/w/7.do"))

    assert result.title == "Sample work"
    assert result.comments == []
    assert http.get.call_count == (2 if max_comments else 1)

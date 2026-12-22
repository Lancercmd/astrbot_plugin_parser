"""Test public Weishi video shares."""

import json

import pytest

from data.plugins.astrbot_plugin_parser.core.exception import ContentUnavailableError
from data.plugins.astrbot_plugin_parser.core.models import VideoContent
from data.plugins.astrbot_plugin_parser.core.parsers import WeishiParser
from data.plugins.astrbot_plugin_parser.tests.parsers.cases import (
    CASES,
    case_params,
    contents_of_type,
    download_calls,
)

FEED_ID = "7BHJE5R6Z1VZLexao"
SHARE_PAGE = f"https://isee.weishi.qq.com/ws/app-pages/share/index.html?id={FEED_ID}"


@pytest.mark.asyncio
@pytest.mark.parametrize("case", case_params("weishi", "short_link", "share_page"))
async def test_share_loads_the_requested_video(
    case, make_parser, http, response, body_response, downloader
):
    video = "v.weishi.qq.com/video.mp4?token=public"
    cover = "xp.qpic.cn/cover.jpg"
    feed = {
        "id": FEED_ID,
        "feedDesc": "Example video",
        "videoUrl": f"http://{video}",
        "videoCover": f"http://{cover}",
        "video": {"duration": 10500},
        "poster": {"nick": "Author"},
    }
    state = {"feedsList": [{"id": "other"}, feed]}
    page = body_response(
        f"<script>try {{ window.Vise.initState = {json.dumps(state)}; }} catch (e) {{}}</script>"
    )
    if case.url == CASES["weishi"]["short_link"].url:
        http.get.side_effect = [
            response(status=302, headers={"Location": SHARE_PAGE}),
            page,
        ]
    else:
        http.get.side_effect = [page]

    parser = make_parser(WeishiParser)
    result = await parser.parse(*parser.search_url(case.url))

    assert result.url == SHARE_PAGE
    assert result.title == "Example video"
    assert result.author and result.author.name == "Author"
    assert contents_of_type(result, VideoContent)[0].duration == 10.5
    assert download_calls(downloader, ".mp4")[-1].args == (f"https://{video}",)
    assert download_calls(downloader, ".jpg")[-1].args == (f"https://{cover}",)
    assert http.get.call_args.args == (SHARE_PAGE,)
    http.request.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "comments_available", [True, False], ids=["comments", "api-error"]
)
async def test_share_loads_optional_public_comments(
    make_parser, http, body_response, downloader, comments_available
):
    parser = make_parser(WeishiParser)
    parser.cfg.collection.max_comments = 1
    feed = {
        "id": FEED_ID,
        "feedDesc": "Example video",
        "videoUrl": "https://v.weishi.qq.com/video.mp4",
        "totalCommentNum": 2,
    }
    state = json.dumps({"feedsList": [feed]})
    http.get.side_effect = [
        body_response(f"<script>window.Vise.initState = {state}</script>")
    ]
    rows = [
        {"wording": " "},
        {
            "wording": " First comment ",
            "poster": {"nick": "Reader", "avatar": "http://q.qlogo.cn/avatar"},
            "createtime": 1760000000,
            "dingNum": 9,
            "replyNum": 1,
        },
        {"wording": "Next comment"},
    ]
    payload = {
        "rsp_header": {"ret": 0 if comments_available else 100},
        "rsp_body": {"total_comment_num": 3, "comments": rows},
    }
    http.request.side_effect = [body_response(json.dumps(payload))]

    result = await parser.parse(*parser.search_url(SHARE_PAGE))

    assert result.title == "Example video"
    assert contents_of_type(result, VideoContent)
    if comments_available:
        comment, second = result.comments
        assert second.text == "Next comment"
        assert (comment.author, comment.text) == ("Reader", "First comment")
        assert (comment.timestamp, comment.like_count, comment.reply_count) == (
            1760000000,
            9,
            1,
        )
        assert comment.avatar
        assert download_calls(downloader, ".jpg")[-1].args == (
            "https://q.qlogo.cn/avatar",
        )
        assert result.comment_count == 3
    else:
        assert not result.comments
        assert result.comment_count == 2


@pytest.mark.asyncio
async def test_rejects_redirects_outside_weishi(make_parser, http, response):
    url = CASES["weishi"]["short_link"].url
    http.get.side_effect = [
        response(status=302, headers={"Location": "https://example.invalid/video"})
    ]
    parser = make_parser(WeishiParser)
    with pytest.raises(ContentUnavailableError):
        await parser.parse(*parser.search_url(url))
    assert http.get.call_count == 1

"""Test QQ Zone public share parsing."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from urllib.parse import parse_qs, urlsplit

import pytest

from data.plugins.astrbot_plugin_parser.core.exception import ParseException
from data.plugins.astrbot_plugin_parser.core.models import (
    ImageContent,
    StickerContent,
    TextContent,
    VideoContent,
)
from data.plugins.astrbot_plugin_parser.core.parsers.qzone import QZoneParser
from data.plugins.astrbot_plugin_parser.core.parsers.qzone.api import qzone_gtk
from data.plugins.astrbot_plugin_parser.core.parsers.qzone.share_page import (
    extract_post,
)
from data.plugins.astrbot_plugin_parser.tests.parsers.cases import CASES, download_calls

SHARE_URL = CASES["qzone"]["public_share"].url


def test_share_page_extracts_images_and_video_from_frontpage():
    photo = "https://cdn.example/original.jpg"
    video = "https://cdn.example/video.mp4"
    cover = "https://cdn.example/cover.jpg"
    payload = {
        "data": {
            "cell_pic": {
                "picdata": [
                    {
                        "videoflag": 1,
                        "videodata": {
                            "videourl": video,
                            "videotime": 12000,
                            "coverurl": [{"url": cover}],
                        },
                    },
                    {"picrawurl": photo},
                ],
            },
        },
    }
    html = f"""
        <script>var FrontPage = {{data: {json.dumps(payload)}}};</script>
        <div class="feed" data-hook="info-detail">
            <div class="feed-bd">
                <div class="txt">Public update</div>
                <img data-hook="viewPic" data-params="index=0" src="{cover}">
            </div>
        </div>
    """

    post = extract_post(html, SHARE_URL)

    assert post.text == "Public update"
    assert post.image_urls == [photo]
    assert post.video_url == video
    assert post.video_cover_url == cover
    assert post.video_duration == 12


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("source", "video_first"),
    [("frontpage", False), ("frontpage", True), ("html", False), ("feed", False)],
)
async def test_mixed_post_preserves_media_order(
    source, video_first, make_parser, http, response, downloader
):
    parser = make_parser(QZoneParser)
    photo = "https://cdn.example/photo.jpg"
    video = "https://cdn.example/video.mp4"
    original = "https://example.qpic.cn/original.jpg"
    markup = ""
    if source == "frontpage":
        images = {"picrawurl": photo}
        movie = {"videoflag": 1, "videodata": {"videourl": video}}
        entries = [movie, images] if video_first else [images, movie]
        payload = {"data": {"cell_pic": {"picdata": entries}}}
        markup = f"<script>var FrontPage = {{data: {json.dumps(payload)}}};</script>"
    if source == "html":
        markup = f'<img data-hook="viewPic" src="{photo}"><video src="{video}"></video>'
    responses = [
        response(
            html=f"""
            <div class="feed" data-hook="info-detail" data-params="abc__1700000000">
                <div class="feed-bd"><div class="txt">Public update</div>{markup}</div>
            </div>
            """
        )
    ]
    if source == "feed":
        platform = Mock()
        platform.meta.return_value.name = "aiocqhttp"
        platform.get_client.return_value.get_cookies = AsyncMock(
            return_value={"cookies": "uin=o12345; p_skey=onebot-key"}
        )
        parser.cfg.context = SimpleNamespace(
            platform_manager=SimpleNamespace(platform_insts=[platform])
        )
        responses.append(
            response(
                html=json.dumps(
                    {
                        "data": {
                            "feeds": [
                                {
                                    "time": 1700000000,
                                    "photos": [
                                        {"raw": original},
                                        {"is_video": 1, "videourl": video},
                                    ],
                                }
                            ]
                        }
                    }
                )
            )
        )
    http.get.side_effect = responses

    result = await parser.parse(*parser.search_url(SHARE_URL))

    assert [type(item) for item in result.contents] == (
        [VideoContent, ImageContent] if video_first else [ImageContent, VideoContent]
    )
    assert result.send_groups[0].contents == result.contents
    assert download_calls(downloader, ".jpg")[-1].args == (
        (original if source == "feed" else photo),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("has_onebot", [False, True])
async def test_public_post_extracts_text_and_photo(
    has_onebot, make_parser, http, response, downloader
):
    parser = make_parser(QZoneParser)
    photo = "https://cdn.example/photo.jpg"
    original = "https://example.qpic.cn/original.jpg"
    cookies = "uin=o12345; p_skey=onebot-key"
    get_cookies = AsyncMock(return_value={"cookies": cookies})
    platform = Mock()
    platform.meta.return_value.name = "aiocqhttp"
    platform.get_client.return_value.get_cookies = get_cookies
    parser.cfg.context = SimpleNamespace(
        platform_manager=SimpleNamespace(
            platform_insts=[platform] if has_onebot else []
        )
    )
    responses = [
        response(
            html=f"""
            <div class="feed" data-hook="info-detail" data-params="abc__1700000000">
                <div class="feed-hd"><span class="username">Alice</span></div>
                <div class="feed-bd">
                    <div class="txt">Public update</div>
                    <img data-hook="viewPic" src="{photo}">
                </div>
            </div>
            """
        )
    ]
    if has_onebot:
        responses.append(
            response(
                html=json.dumps(
                    {
                        "data": {
                            "feeds": [
                                {
                                    "time": 1700000000,
                                    "photos": [{"raw": original}],
                                }
                            ]
                        }
                    }
                )
            )
        )
    http.get.side_effect = responses

    result = await parser.parse(*parser.search_url(SHARE_URL))

    assert result.url == SHARE_URL
    assert result.author and result.author.name == "Alice"
    assert result.text == "Public update"
    assert result.timestamp == 1700000000
    assert len(result.img_contents) == 1
    assert result.send_groups[0].contents == result.img_contents
    assert download_calls(downloader, ".jpg")[-1].args == (
        (original if has_onebot else photo),
    )
    if has_onebot:
        get_cookies.assert_awaited_once_with(domain="user.qzone.qq.com")
        assert http.get.call_args.kwargs["headers"]["Cookie"] == cookies
    else:
        get_cookies.assert_not_awaited()


@pytest.mark.asyncio
async def test_share_page_without_public_post_raises_parse_error(
    make_parser, http, response
):
    parser = make_parser(QZoneParser)
    http.get.side_effect = [response(html="<html><title>Unavailable</title></html>")]

    with pytest.raises(ParseException):
        await parser.parse(*parser.search_url(SHARE_URL))


@pytest.mark.asyncio
async def test_share_page_comments_are_available_without_onebot(
    make_parser, http, response, downloader
):
    parser = make_parser(QZoneParser)
    parser.cfg.rules.max_comments = 1
    payload = {
        "data": {
            "cell_comment": {
                "iRealCount": 2,
                "comments": [
                    {
                        "user": {"nickname": "Alice", "uin": 12345},
                        "content": "First &amp; best [em]e400843[/em]🧐[em]e400869[/em]",
                        "date": 1700000001,
                        "likeNum": 2,
                        "replynum": 1,
                        "replys": [
                            {
                                "user": {"nickname": "Bob", "uin": "67890"},
                                "content": "[em]e400843[/em]🥳[em]bad[/em]",
                            }
                        ],
                    },
                    {"user": {"nickname": "Charlie"}, "content": "Second"},
                ],
            }
        }
    }
    http.get.side_effect = [
        response(
            html=f"""
            <script>var FrontPage = {{data: {json.dumps(payload)}}};</script>
            <div class="feed" data-hook="info-detail">
                <div class="feed-bd"><div class="txt">Public update</div></div>
            </div>
            """
        )
    ]

    result = await parser.parse(*parser.search_url(SHARE_URL))

    assert result.comment_count == 2
    (comment,) = result.comments
    assert (comment.author, comment.text, comment.timestamp) == (
        "Alice",
        "First & best [em]e400843[/em]🧐[em]e400869[/em]",
        1700000001,
    )
    assert comment.like_count == 2
    assert comment.reply_count == 1
    (reply,) = comment.replies
    assert (reply.author, reply.text) == ("Bob", "[em]e400843[/em]🥳[em]bad[/em]")
    intro, first, emoji, second = comment.body
    assert isinstance(intro, TextContent) and intro.text == "First & best "
    assert (
        isinstance(first, StickerContent) and first.fallback_text == "[em]e400843[/em]"
    )
    assert isinstance(emoji, TextContent) and emoji.text == "🧐"
    assert (
        isinstance(second, StickerContent)
        and second.fallback_text == "[em]e400869[/em]"
    )
    repeated, tail = reply.body
    assert isinstance(repeated, StickerContent) and repeated.source is first.source
    assert isinstance(tail, TextContent) and tail.text == "🥳[em]bad[/em]"
    assert {request.args[0] for request in download_calls(downloader, ".png")} == {
        "https://qzonestyle.gtimg.cn/qzone/em/e400843.png",
        "https://qzonestyle.gtimg.cn/qzone/em/e400869.png",
    }
    assert len(download_calls(downloader, ".png")) == 2
    assert comment.avatar is not None and reply.avatar is not None
    assert [request.args[0] for request in download_calls(downloader, ".jpg")] == [
        "https://q4.qlogo.cn/headimg_dl?dst_uin=12345&spec=640",
        "https://q4.qlogo.cn/headimg_dl?dst_uin=67890&spec=640",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("detail_result", "canonical_keys"),
    [
        ("comments", False),
        ("comments", True),
        ("timeout", False),
        ("wrong_post", False),
    ],
)
async def test_comments_use_onebot_session_and_keep_public_post(
    make_parser, http, response, detail_result, canonical_keys
):
    parser = make_parser(QZoneParser)
    parser.cfg.rules.max_comments = 1
    cookies = "uin=o12345; p_skey=onebot-key"
    get_cookies = AsyncMock(return_value={"cookies": cookies})
    platform = Mock()
    platform.meta.return_value.name = "aiocqhttp"
    platform.get_client.return_value.get_cookies = get_cookies
    parser.cfg.context = SimpleNamespace(
        platform_manager=SimpleNamespace(platform_insts=[platform])
    )
    query = parse_qs(urlsplit(SHARE_URL).query)
    host_uin = query["u"][0]
    tid = query["i"][0]
    share_url = (
        SHARE_URL.replace("&u=", "&res_uin=").replace("&i=", "&cellid=")
        if canonical_keys
        else SHARE_URL
    )
    photo = "https://cdn.example/photo.jpg"
    payload = {
        "code": 0,
        "uin": int(host_uin),
        "tid": "another-post" if detail_result == "wrong_post" else tid,
        "cmtnum": 2,
        "commentlist": [
            {
                "name": "Alice",
                "content": "First &amp; best",
                "create_time": 1700000001,
                "list_3": [{"name": "Bob", "content": "Agreed [em]e401184[/em]"}],
            },
            {"name": "Charlie", "content": "Second"},
        ],
    }
    http.get.side_effect = [
        response(
            html=f"""
            <div class="feed" data-hook="info-detail">
                <div class="feed-bd">
                    <div class="txt">Public update</div>
                    <img data-hook="viewPic" src="{photo}">
                </div>
            </div>
            """
        ),
        response(html='{"code":0,"data":{"feeds":[]}}'),
        TimeoutError()
        if detail_result == "timeout"
        else response(html=f"_Callback({json.dumps(payload)});"),
    ]

    result = await parser.parse(*parser.search_url(share_url))

    get_cookies.assert_awaited_once_with(domain="user.qzone.qq.com")
    detail_request = http.get.call_args
    assert detail_request.args[0].endswith("/emotion_cgi_msgdetail_v6")
    assert detail_request.kwargs["params"] == {
        "uin": host_uin,
        "tid": tid,
        "format": "jsonp",
        "g_tk": qzone_gtk("onebot-key"),
    }
    assert detail_request.kwargs["headers"]["Cookie"] == cookies
    assert result.text == "Public update"
    assert len(result.img_contents) == 1
    if detail_result == "comments":
        assert result.comment_count == 2
        (comment,) = result.comments
        assert (comment.author, comment.text, comment.timestamp) == (
            "Alice",
            "First & best",
            1700000001,
        )
        (reply,) = comment.replies
        assert (reply.author, reply.text) == ("Bob", "Agreed [em]e401184[/em]")
        assert isinstance(reply.body[1], StickerContent)
    else:
        assert result.comments == []
        assert result.comment_count is None

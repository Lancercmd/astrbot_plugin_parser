"""Test Kuaishou share link parsing."""

import json
from unittest.mock import call

import pytest

from data.plugins.astrbot_plugin_parser.core.models import (
    ImageContent,
    LivePhotoContent,
    StickerContent,
    TextContent,
)
from data.plugins.astrbot_plugin_parser.core.parsers.kuaishou import KuaiShouParser
from data.plugins.astrbot_plugin_parser.tests.parsers.cases import CASES, download_calls


@pytest.mark.asyncio
async def test_short_link_resolves_to_video_page(
    make_parser, http, response, downloader
):
    parser = make_parser(KuaiShouParser)
    url = CASES["kuaishou"]["short_link"].url
    redirected = "https://v.m.chenzhongtech.com/fw/long-video/sample"
    video = "https://cdn.example/video.mp4"
    state = {
        "photoEntry": {
            "result": 1,
            "photo": {
                "caption": "Kuaishou video",
                "photoId": "12345",
                "timestamp": 1700000000123,
                "userName": "Alice",
                "duration": 11180,
                "mainMvUrls": [{"cdn": "cdn.example", "url": video}],
            },
        }
    }
    http.get.side_effect = [
        response(status=302, headers={"Location": redirected}),
        response(html=f"<script>window.INIT_STATE = {json.dumps(state)}</script>"),
    ]

    result = await parser.parse(*parser.search_url(url))

    assert http.get.call_args_list == [
        call(url, headers=parser.ios_headers, allow_redirects=False, proxy=None),
        call(
            "https://v.m.chenzhongtech.com/fw/photo/sample", headers=parser.ios_headers
        ),
    ]
    assert result.title == "Kuaishou video"
    assert result.url == "https://m.gifshow.com/fw/photo/12345"
    assert result.author and result.author.name == "Alice"
    assert result.timestamp == 1700000000
    (item,) = result.video_contents
    assert item.duration == 11.18
    assert download_calls(downloader, ".mp4")[-1].args == (video,)


@pytest.mark.asyncio
@pytest.mark.parametrize("available", [True, False], ids=["available", "unavailable"])
async def test_comment_stickers_preserve_unknown_tokens_in_comments_and_replies(
    make_parser, http, response, body_response, available
):
    parser = make_parser(KuaiShouParser)
    parser.cfg.rules.max_comments = 1
    url = CASES["kuaishou"]["short_link"].url
    state = {
        "photoEntry": {
            "result": 1,
            "photo": {
                "caption": "Kuaishou video",
                "photoId": "12345",
                "timestamp": 1700000000123,
                "mainMvUrls": [
                    {"cdn": "cdn.example", "url": "https://cdn.example/v.mp4"}
                ],
            },
        }
    }
    http.get.side_effect = [
        response(
            status=302, headers={"Location": "https://m.gifshow.com/fw/photo/12345"}
        ),
        response(html=f"<script>window.INIT_STATE = {json.dumps(state)}</script>"),
    ]
    sticker = "[笑哭]"
    unknown = "[未知表情]"
    text = f"Comment {sticker}{unknown}{sticker}"
    comment_payload = {
        "commentCount": 2,
        "rootComments": [{"comment_id": 1, "author_name": "Alice", "content": text}],
        "subCommentsMap": {
            "1": {"subComments": [{"author_name": "Bob", "content": sticker}]}
        },
    }
    catalog = {
        "data": {
            "visionBaseEmoticons": {
                "iconUrls": {sticker: "//p66-plat.wsbkwai.com/sticker.webp"}
            }
        }
    }
    http.request.side_effect = [
        body_response(json.dumps(comment_payload)),
        body_response(json.dumps(catalog)) if available else response(status=503),
    ]

    result = await parser.parse(*parser.search_url(url))

    (comment,) = result.comments
    (reply,) = comment.replies
    assert (comment.text, reply.text) == (text, sticker)
    if available:
        before, first, middle, second = comment.body
        assert isinstance(before, TextContent) and before.text == "Comment "
        assert isinstance(first, StickerContent) and first.fallback_text == sticker
        assert isinstance(middle, TextContent) and middle.text == unknown
        assert second is first
        (reply_sticker,) = reply.body
        assert isinstance(reply_sticker, StickerContent)
        assert reply_sticker.fallback_text == sticker
    else:
        assert comment.body == reply.body == ()
    assert http.request.call_count == 2
    assert http.request.call_args.args == ("POST", "https://www.kuaishou.com/graphql")


@pytest.mark.asyncio
@pytest.mark.parametrize("sample", ["gifshow_photo", "mobile_photo"])
async def test_mobile_aliases_return_the_same_gallery_url(
    make_parser, http, response, downloader, sample
):
    parser = make_parser(KuaiShouParser)
    url = CASES["kuaishou"][sample].url
    state = {
        "photoEntry": {
            "result": 1,
            "photo": {
                "caption": "Photo album",
                "photoId": "12345",
                "timestamp": 1700000000123,
                "duration": None,
                "mainMvUrls": None,
                "ext_params": {
                    "atlas": {
                        "cdnList": [{"cdn": "cdn.example"}],
                        "list": ["album.jpg"],
                        "size": [{"width": 1280, "height": 720}],
                    }
                },
            },
        }
    }
    http.get.side_effect = [
        response(),
        response(
            html=f"<script>window.INIT_STATE = {json.dumps(state, indent=2)};\n</script>"
        ),
        response(status=503),
    ]

    result = await parser.parse(*parser.search_url(url))

    assert result.url == "https://m.gifshow.com/fw/photo/12345"
    (image,) = result.img_contents
    assert image.dimensions == (1280, 720)
    assert download_calls(downloader, ".jpg") == [
        call("https://cdn.example/album.jpg", default_suffix=".jpg")
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("available", [True, False], ids=["clip", "timeout"])
async def test_single_live_photo_uses_original_cover(
    make_parser, http, response, body_response, downloader, available
):
    parser = make_parser(KuaiShouParser)
    url = CASES["kuaishou"]["live_photo"].url
    cover = "https://p5.a.yximgs.com/cover.jpg"
    clip = "https://v1-plat-fdl.wsukwai.com/clip.mp4"
    state = {
        "entry": {
            "result": 1,
            "photo": {
                "caption": "Single photo",
                "timestamp": 1700000000123,
                "photoType": "SINGLE_PICTURE",
                "width": 1080,
                "height": 1440,
                "coverUrls": [{"cdn": "p5.a.yximgs.com", "url": cover}],
                "mainMvUrls": [],
                "ext_params": {"single": {"type": 3}},
            },
        }
    }
    payload = {"code": 200, "data": {"type": "live", "live_photo": [{"video": clip}]}}
    http.get.side_effect = [
        response(status=302, headers={"Location": "https://m.gifshow.com/fw/photo/id"}),
        response(html=f"<script>window.INIT_STATE = {json.dumps(state)}</script>"),
        body_response(json.dumps(payload)) if available else TimeoutError(),
    ]

    result = await parser.parse(
        *parser.search_url(f"{url}?shareToken=example#fragment")
    )

    assert http.get.call_count == 3
    request = http.get.call_args
    assert request.args == ("https://api.bugpk.com/api/ksjx",)
    assert request.kwargs["params"] == {"url": url}
    assert "Cookie" not in request.kwargs["headers"]
    assert download_calls(downloader, ".jpg") == [call(cover, default_suffix=".jpg")]
    (item,) = result.contents
    if available:
        assert isinstance(item, LivePhotoContent)
        assert item.url == clip
        image = item.preview
    else:
        assert not download_calls(downloader, ".mp4")
        image = item
    assert isinstance(image, ImageContent)
    assert image.dimensions == (1080, 1440)


@pytest.mark.asyncio
async def test_gallery_matches_clips_to_original_images_in_order(
    make_parser, http, response, body_response, downloader
):
    parser = make_parser(KuaiShouParser)
    url = CASES["kuaishou"]["live_photo_album"].url
    first = "https://v1-plat-fdl.wsukwai.com/first.mp4"
    third = "https://v1-plat-fdl.wsukwai.com/third.mp4"
    state = {
        "entry": {
            "result": 1,
            "photo": {
                "caption": "Mixed album",
                "timestamp": 1700000000123,
                "ext_params": {
                    "atlas": {
                        "cdnList": [{"cdn": "p5.a.yximgs.com"}],
                        "list": [f"/atlas/{index}.webp" for index in range(1, 5)],
                    }
                },
            },
        }
    }
    payload = {
        "code": 200,
        "data": {
            "type": "live",
            "live_photo": [
                {"image": "http://ws2.a.kwimgs.com/atlas/3.webp", "video": third},
                {"image": "http://ws2.a.kwimgs.com/atlas/1.webp", "video": first},
                {"image": "https://ws2.a.kwimgs.com/atlas/2.webp"},
                {
                    "image": "https://ws2.a.kwimgs.com/atlas/4.webp",
                    "video": "https://elsewhere.example/clip.mp4",
                },
            ],
        },
    }
    http.get.side_effect = [
        response(status=302, headers={"Location": "https://m.gifshow.com/fw/photo/id"}),
        response(html=f"<script>window.INIT_STATE = {json.dumps(state)}</script>"),
        body_response(json.dumps(payload)),
    ]

    result = await parser.parse(*parser.search_url(url))

    assert http.get.call_count == 3
    assert [type(item) for item in result.contents] == [
        LivePhotoContent,
        ImageContent,
        LivePhotoContent,
        ImageContent,
    ]
    assert [item.url for item in result.live_photo_contents] == [first, third]
    assert [request.args[0] for request in download_calls(downloader, ".jpg")] == [
        f"https://p5.a.yximgs.com/atlas/{index}.webp" for index in range(1, 5)
    ]

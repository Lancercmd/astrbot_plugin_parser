"""Test TikTok short links, photo posts, and videos."""

from types import SimpleNamespace
from unittest.mock import call

import pytest

from data.plugins.astrbot_plugin_parser.core.constants import COMMON_HEADER
from data.plugins.astrbot_plugin_parser.core.models import (
    GalleryContent,
    ImageContent,
    VideoContent,
)
from data.plugins.astrbot_plugin_parser.core.parsers.tiktok import TikTokParser
from data.plugins.astrbot_plugin_parser.core.utils.media_files import (
    generate_file_name,
)
from data.plugins.astrbot_plugin_parser.tests.parsers.cases import (
    CASES,
    contents_of_type,
    download_calls,
)


@pytest.mark.asyncio
async def test_short_link_uses_photo_endpoint_after_redirect(
    make_parser, http, response, downloader, ytdlp_downloader
):
    parser = make_parser(TikTokParser)
    short = CASES["tiktok"]["photo_short_link"].url
    post_url = (
        "https://www.tiktok.com/@chillax_66/photo/7508442021644782866"
        "?_r=1&_d=a%2Bb&share_item_id=7508442021644782866"
    )
    photos = ["https://cdn.example/first.jpg", "https://cdn.example/second.jpg"]
    avatar_url = "https://cdn.example/avatar.jpg"
    http.get.side_effect = [
        response(status=302, headers={"Location": post_url}),
        response(
            {
                "code": 0,
                "data": {
                    "title": "Photo &amp; post&#x20;",
                    "author": {"nickname": "Alice", "avatar": avatar_url},
                    "create_time": 1700000000,
                    "digg_count": 10,
                    "collect_count": 0,
                    "share_count": 3,
                    "images": photos,
                },
            }
        ),
    ]

    result = await parser.parse(*parser.search_url(short))

    assert http.get.call_args_list == [
        call(short, headers=COMMON_HEADER, allow_redirects=False, proxy=None),
        call("https://www.tikwm.com/api/", params={"url": post_url}),
    ]
    assert result.title == "Photo & post"
    assert result.author and result.author.name == "Alice"
    assert result.author.avatar is downloader.download.return_value
    downloader.download.assert_any_call(avatar_url, default_suffix=".jpg")
    assert result.timestamp == 1700000000
    assert (result.like_count, result.favorite_count, result.share_count) == (10, 0, 3)
    (gallery,) = result.contents
    assert isinstance(gallery, GalleryContent)
    assert [type(item) for item in gallery.items] == [ImageContent, ImageContent]
    assert [
        call.kwargs["url"]
        for call in download_calls(downloader, ".jpg")
        if "url" in call.kwargs
    ] == photos
    ytdlp_downloader.extract_info.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("codec_settings", "selector"),
    [
        ({}, "best[vcodec=h264]/best[vcodec^=avc]/best"),
        (
            {"video_codec_list": ["HEV", "AVC"]},
            "best[vcodec=h265]/best[vcodec^=hev]/best[vcodec^=hvc]/"
            "best[vcodec=h264]/best[vcodec^=avc]/best",
        ),
        ({"video_codec_list": []}, "best[vcodec=h264]/best[vcodec^=avc]/best"),
    ],
    ids=["older-config", "configured-order", "empty-list"],
)
async def test_video_uses_configured_codec_order_for_selection_and_caching(
    make_parser, ytdlp_downloader, http, video_info, codec_settings, selector
):
    parser = make_parser(TikTokParser, **codec_settings)
    url = CASES["tiktok"]["video"].url
    ytdlp_downloader.extract_info.return_value = video_info
    http.get.side_effect = TimeoutError

    result = await parser.parse(*parser.search_url(url))

    ytdlp_downloader.extract_info.assert_awaited_once_with(
        url, cookiefile=parser.cookiejar.cookie_file, format=selector
    )
    download = ytdlp_downloader.download.call_args
    assert download.args == (url,)
    assert download.kwargs["format"] == selector
    assert download.kwargs["file_name"] == (
        f"tiktok-{generate_file_name(f'{url}#{selector}', '.mp4')}"
    )
    assert contents_of_type(result, VideoContent)[0].dimensions == (540, 960)
    assert result.author and result.author.name == "Alice"
    assert result.author.avatar is None


@pytest.fixture
def video_info():
    return SimpleNamespace(
        title="Video",
        channel="Alice",
        thumbnail="https://cdn.example/cover.jpg",
        duration=6,
        timestamp=1700000000,
        width=540,
        height=960,
        size=658136,
        url="https://cdn.example/video.mp4",
        webpage_url=CASES["tiktok"]["video"].url,
        like_count=0,
        save_count=None,
        repost_count=3,
        view_count=None,
        description="Video description",
        tags=("Travel",),
    )


@pytest.mark.asyncio
async def test_video_uses_tikwm_nickname_and_avatar(
    make_parser, http, response, downloader, ytdlp_downloader, video_info
):
    parser = make_parser(TikTokParser)
    url = CASES["tiktok"]["video"].url
    avatar_url = "https://cdn.example/avatar.jpg"
    ytdlp_downloader.extract_info.return_value = video_info
    http.get.side_effect = [
        response(
            {
                "code": 0,
                "data": {
                    "author": {
                        "nickname": "Alice Chen",
                        "avatar": avatar_url,
                        "id": "42",
                        "unique_id": "alice",
                    },
                    "digg_count": 123,
                    "collect_count": 12,
                    "play_count": 200,
                },
            }
        ),
    ]

    result = await parser.parse(*parser.search_url(url))

    assert result.author and result.author.name == "Alice Chen"
    assert result.author.source_id == "42"
    assert result.author.profile_url == "https://www.tiktok.com/@alice"
    assert result.view_count == 200
    assert result.tags == ("Travel",)
    assert (result.like_count, result.favorite_count, result.share_count) == (0, 12, 3)
    assert result.author.avatar is downloader.download.return_value
    downloader.download.assert_any_call(avatar_url, default_suffix=".jpg")
    (video,) = contents_of_type(result, VideoContent)
    assert video.description == "Video description"

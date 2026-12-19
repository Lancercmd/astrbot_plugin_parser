"""Test Douyin link matching and media parsing."""

import json
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import pytest
from aiohttp import ClientError

from data.plugins.astrbot_plugin_parser.core.exception import ParseException
from data.plugins.astrbot_plugin_parser.core.models import (
    ImageContent,
    LivePhotoContent,
    MediaSource,
    StickerContent,
    TextContent,
)
from data.plugins.astrbot_plugin_parser.core.parsers.douyin import (
    DouyinParser,
    ProbedVideo,
)
from data.plugins.astrbot_plugin_parser.core.utils import live_photo as live_photo_utils
from data.plugins.astrbot_plugin_parser.tests.parsers.cases import CASES, download_calls


@pytest.mark.asyncio
async def test_slides_parse_comments_from_signed_web_request(
    make_parser, http, response, body_response, downloader
):
    parser = make_parser(DouyinParser, cookies="sessionid=test")
    parser.cfg.rules.max_comments = 3
    emoji_url = "https://p3-pc-sign.douyinpic.com/sticker"
    animated = "https://p26-sign.douyinpic.com/comment.gif"
    static = "https://p11-sign.douyinpic.com/comment.webp"
    http.get.side_effect = [
        response(
            {
                "aweme_details": [
                    {
                        "desc": "Photo carousel",
                        "create_time": 1700000000,
                        "author": {"nickname": "Alice"},
                    }
                ],
            }
        ),
    ]
    http.request.side_effect = [
        body_response(
            json.dumps(
                {
                    "status_code": 0,
                    "comments": [
                        {
                            "text": "A [笑哭][未知] comment[笑哭]",
                            "user": {"nickname": "Reader"},
                        },
                        {"text": "[图片表情]", "user": {"nickname": "Second"}},
                        {
                            "text": "[笑哭] [图片表情]",
                            "user": {"nickname": "Third"},
                            "sticker": {
                                "animate_url": {
                                    "url_list": [
                                        "https://example.org/invalid.gif",
                                        animated,
                                    ]
                                },
                                "static_url": {"url_list": [static]},
                            },
                            "image_list": [],
                        },
                        {
                            "text": "Past the configured limit",
                            "user": {"nickname": "Other"},
                        },
                    ],
                    "total": 12,
                }
            )
        ),
        body_response(
            json.dumps(
                {
                    "status_code": 0,
                    "emoji_list": [
                        {
                            "display_name": "[笑哭]",
                            "emoji_url": {"url_list": [emoji_url]},
                        },
                    ],
                }
            )
        ),
    ]
    url = CASES["douyin"]["slides"].url
    result = await parser.parse(*parser.search_url(url))

    assert result.title == "Photo carousel"
    assert [(comment.author, comment.text) for comment in result.comments] == [
        ("Reader", "A [笑哭][未知] comment[笑哭]"),
        ("Second", "[图片表情]"),
        ("Third", "[笑哭] [图片表情]"),
    ]
    before, sticker, unknown, repeated = result.comments[0].body
    assert isinstance(before, TextContent) and before.text == "A "
    assert isinstance(sticker, StickerContent) and sticker.fallback_text == "[笑哭]"
    assert isinstance(unknown, TextContent) and unknown.text == "[未知] comment"
    assert repeated is sticker
    assert not result.comments[1].body
    catalog_sticker, space, image_sticker = result.comments[2].body
    assert isinstance(catalog_sticker, StickerContent)
    assert catalog_sticker.layout == "inline"
    assert isinstance(space, TextContent) and space.text == " "
    assert isinstance(image_sticker, StickerContent)
    assert image_sticker.fallback_text == "[图片表情]"
    assert image_sticker.layout == "block"
    assert not result.comments[2].pictures
    sticker_download = next(
        request
        for request in download_calls(downloader, ".png")
        if request.args == (animated,)
    )
    assert sticker_download.kwargs["backup_urls"] == (static,)
    assert result.comment_count == 12
    comment_request, catalog_request = http.request.call_args_list
    method, request_url = comment_request.args
    parsed = urlsplit(request_url)
    assert method == "GET"
    assert parsed.netloc == "www.douyin.com"
    assert parsed.path == "/aweme/v1/web/comment/list/"
    query = parse_qs(parsed.query)
    work_id = url.rstrip("/").rsplit("/", 1)[-1]
    assert query["aweme_id"] == [work_id]
    assert query["count"] == ["3"]
    assert query.get("a_bogus")
    headers = comment_request.kwargs["headers"]
    assert headers["Referer"] == f"https://www.douyin.com/note/{work_id}"
    assert headers["Cookie"] == "sessionid=test"
    assert "Cookie" not in catalog_request.kwargs["headers"]


@pytest.mark.asyncio
async def test_slides_extract_static_and_animated_images(
    make_parser, http, response, downloader
):
    parser = make_parser(DouyinParser)
    photo = "https://cdn.example/photo.jpg"
    still = "https://cdn.example/still.jpg"
    animation = "https://cdn.example/animation.mp4"
    music = "https://lf9-music-east.douyinstatic.com/album.mp3"
    avatar = "https://cdn.example/avatar.jpg"
    http.get.side_effect = [
        response(
            {
                "aweme_details": [
                    {
                        "desc": "Photo carousel",
                        "create_time": 1700000000,
                        "music": {"play_url": {"url_list": [music]}},
                        "author": {
                            "nickname": "Alice",
                            "avatar_thumb": {"url_list": [avatar]},
                        },
                        "images": [
                            {
                                "url_list": [photo],
                                "width": 1920,
                                "height": 1080,
                                "alt": "Animated scene",
                                "video": {
                                    "play_addr": {
                                        "url_list": [
                                            animation,
                                            "https://cdn.example/mirror.mp4",
                                        ]
                                    },
                                    "cover": {"url_list": [photo]},
                                    "duration": 2000,
                                },
                            },
                            {"url_list": [still]},
                        ],
                    }
                ]
            }
        )
    ]

    url = CASES["douyin"]["slides"].url
    result = await parser.parse(*parser.search_url(url))

    assert result.title == "Photo carousel"
    assert result.author and result.author.name == "Alice"
    assert result.timestamp == 1700000000
    clip, image = result.contents
    assert isinstance(clip, LivePhotoContent)
    assert clip.preview is not None
    assert clip.preview.dimensions == (1920, 1080)
    assert clip.preview.alt == "Animated scene"
    assert result.img_contents == [image]
    (group,) = result.send_groups
    assert group.contents == [image, clip]
    assert clip.preview.origin in result.iter_media_sources()
    assert [call.args[0] for call in download_calls(downloader, ".jpg")] == [
        photo,
        still,
        avatar,
    ]
    assert download_calls(downloader, ".mp4")[-1].args == (animation,)
    assert download_calls(downloader, ".mp4")[-1].kwargs["backup_urls"] == (
        "https://cdn.example/mirror.mp4",
    )
    assert download_calls(downloader, ".mp3")[-1].args == (music,)


@pytest.mark.asyncio
async def test_live_photo_gallery_continues_music_across_clips(
    make_parser, http, response, downloader, tmp_path, monkeypatch
):
    parser = make_parser(DouyinParser)
    music = "https://lf9-music-east.douyinstatic.com/album.mp3"
    first = "https://cdn.example/first.mp4"
    second = "https://cdn.example/second.mp4"
    http.get.side_effect = [
        response(
            status=302,
            headers={
                "Location": "https://www.iesdouyin.com/share/slides/7710425747160619697/"
            },
        ),
        response(
            {
                "aweme_details": [
                    {
                        "desc": "Live photo gallery",
                        "create_time": 1700000000,
                        "author": {"nickname": "Alice"},
                        "image_album_music_info": {"begin_time": 1250},
                        "music": {"play_url": {"url_list": [music]}},
                        "images": [
                            {
                                "video": {
                                    "play_addr": {"url_list": [first]},
                                    "duration": 3019,
                                }
                            },
                            {"url_list": ["https://cdn.example/still.jpg"]},
                            {
                                "video": {
                                    "play_addr": {"url_list": [second]},
                                    "duration": 3042,
                                }
                            },
                        ],
                    }
                ]
            }
        ),
    ]
    downloader.download.side_effect = lambda url, **_: MediaSource.from_path(
        tmp_path / urlsplit(url).path.rsplit("/", 1)[-1]
    )

    async def write_clip(source, output, *, background_audio, background_start):
        output.write_text(str(background_start), encoding="utf-8")

    async def join_clips(sources, output):
        assert [path.name for path in sources] == ["first.mp4", "second.mp4"]
        output.touch()

    monkeypatch.setattr(live_photo_utils, "concatenate_clips", join_clips)
    monkeypatch.setattr(live_photo_utils, "write_mp4_with_aac_lc", write_clip)
    url = CASES["douyin"]["live_photo"].url

    result = await parser.parse(*parser.search_url(url))

    combined = result.send_groups[0].combined_video
    assert combined is not None
    assert (await combined.get_path()).read_text(encoding="utf-8") == "1.25"
    assert [
        float((await clip.get_path()).read_text(encoding="utf-8"))
        for clip in result.live_photo_contents
    ] == [1.25, 4.269]
    assert len(download_calls(downloader, ".mp3")) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["matched", "unrelated", "audio-unavailable"])
async def test_note_recovers_clips_without_replacing_share_images(
    make_parser, monkeypatch, http, response, body_response, downloader, tmp_path, mode
):
    parser = make_parser(DouyinParser)
    monkeypatch.setattr(parser, "ensure_ttwid", AsyncMock())
    url = CASES["douyin"]["note"].url
    work_id = urlsplit(url).path.rsplit("/", 1)[-1]
    photo = "https://cdn.example/share.jpg"
    clip = "https://cdn.example/h264.mp4"
    music_url = "https://lf9-music-east.douyinstatic.com/track.mp3"
    item = {
        "desc": "Live photo",
        "author": {"nickname": "Alice"},
        "create_time": 1700000000,
        "images": [{"uri": "photo", "url_list": [photo]}],
    }
    state = {"loaderData": {"note_(id)/page": {"videoInfoRes": {"item_list": [item]}}}}
    detail = {
        **item,
        "aweme_id": "1234" if mode == "unrelated" else work_id,
        "music": {"play_url": {"url_list": [music_url]}},
        "images": [
            {
                "uri": "photo",
                "url_list": ["https://cdn.example/detail.jpg"],
                "video": {
                    "play_addr": {"url_list": ["https://cdn.example/fallback.mp4"]},
                    "play_addr_h264": {"url_list": [clip]},
                },
            }
        ],
    }
    http.get.side_effect = [
        response(html=f"<script>window._ROUTER_DATA = {json.dumps(state)}</script>"),
        body_response(json.dumps({"aweme_detail": detail})),
    ]
    video_path = tmp_path / "clip.mp4"
    if mode == "audio-unavailable":
        downloader.download.side_effect = lambda url, **_: (
            MediaSource(
                AsyncMock(side_effect=ParseException("Audio unavailable")), url=url
            )
            if url == music_url
            else MediaSource.from_path(video_path)
        )

    match = parser.search_url(url)
    result = await parser.parse(*match)

    assert download_calls(downloader, ".jpg")[-1].args == (photo,)
    (media,) = result.contents
    if mode != "unrelated":
        assert isinstance(media, LivePhotoContent)
        assert media.preview is not None
        assert media.url == clip
        assert download_calls(downloader, ".mp3")[-1].args == (music_url,)
        if mode == "audio-unavailable":
            assert await media.get_path() == video_path
    else:
        assert isinstance(media, ImageContent)
        assert not download_calls(downloader, ".mp3")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("quality", "expected"),
    [
        (None, ("primary", "mirror", "high", "vertical", "low", "unknown")),
        ("720", ("vertical", "low")),
        ("1080", ("primary", "mirror", "high", "vertical", "low")),
    ],
    ids=["existing-config", "720p", "1080p"],
)
async def test_video_uses_detail_address_with_ordered_mirrors(
    quality,
    expected,
    make_parser,
    monkeypatch,
    http,
    response,
    body_response,
    downloader,
):
    options = {"video_quality": quality} if quality else {}
    parser = make_parser(DouyinParser, **options)
    monkeypatch.setattr(parser, "ensure_ttwid", AsyncMock())
    case = CASES["douyin"]["video_short_link_issue_34"]
    work_id = "7717138960216034570"
    share_url = f"https://www.iesdouyin.com/share/video/{work_id}/"
    primary = "https://v11-weba.douyinvod.com/primary.mp4"
    mirror = "https://v95-web-sz.douyinvod.com/primary.mp4"
    high = "https://v11-weba.douyinvod.com/high.mp4"
    vertical = "https://v11-weba.douyinvod.com/vertical.mp4"
    low = "https://v11-weba.douyinvod.com/low.mp4"
    unknown = "https://v11-weba.douyinvod.com/unknown.mp4"
    item = {
        "desc": "Sample video",
        "author": {"nickname": "Alice"},
        "create_time": 1700000000,
        "video": {
            "play_addr": {
                "url_list": [
                    "https://aweme.snssdk.com/aweme/v1/playwm/?video_id=sample"
                ]
            },
        },
    }
    state = {"loaderData": {"video_(id)/page": {"videoInfoRes": {"item_list": [item]}}}}
    detail = {
        **item,
        "aweme_id": work_id,
        "video": {
            "play_addr": {"url_list": [primary, mirror], "width": 1920, "height": 1080},
            "bit_rate": [
                {
                    "bit_rate": 3000,
                    "play_addr": {"url_list": [low], "width": 640, "height": 360},
                },
                {
                    "bit_rate": 2000,
                    "play_addr": {
                        "url_list": [primary, high],
                        "width": 1920,
                        "height": 1080,
                    },
                },
                {"play_addr": {"url_list": [vertical], "width": 720, "height": 1280}},
                {"play_addr": {"url_list": [unknown], "width": 720}},
            ],
        },
    }
    http.get.side_effect = [
        response(status=302, headers={"Location": share_url}),
        response(html=f"<script>window._ROUTER_DATA = {json.dumps(state)}</script>"),
        body_response(json.dumps({"aweme_detail": detail})),
    ]

    result = await parser.parse(*parser.search_url(case.url))

    assert result.title == "Sample video"
    assert len(result.video_contents) == 1
    (download,) = download_calls(downloader, ".mp4")
    urls = {
        "primary": primary,
        "mirror": mirror,
        "high": high,
        "vertical": vertical,
        "low": low,
        "unknown": unknown,
    }
    assert (*download.args, *download.kwargs["backup_urls"]) == tuple(
        urls[name] for name in expected
    )
    if quality:
        assert download.kwargs["file_name"].startswith(f"douyin-{quality}p-")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("quality", "size"),
    [(None, 0), (None, 1_000_000), ("720", 0)],
    ids=["fallback", "probe-success", "unknown-resolution"],
)
async def test_video_uses_probe_result_or_play_address(
    quality, size, make_parser, monkeypatch, http, response, downloader
):
    parser = make_parser(DouyinParser, video_quality=quality)
    case = CASES["douyin"]["video"]
    video_id = urlsplit(case.url).path.rstrip("/").rsplit("/", 1)[-1]
    share_url = f"https://www.iesdouyin.com/share/video/{video_id}/"
    play_address = "https://aweme.snssdk.com/aweme/v1/playwm/?video_id=sample"
    cover = "https://cdn.example/cover.jpg"
    video = {
        "desc": "Sample video",
        "author": {"nickname": "Alice"},
        "create_time": 1700000000,
        "video": {
            "play_addr": {"url_list": [play_address]},
            "cover": {"url_list": [cover]},
            "duration": 12,
        },
    }
    state = {
        "loaderData": {"video_(id)/page": {"videoInfoRes": {"item_list": [video]}}}
    }
    http.get.side_effect = [
        response(html=f"<script>window._ROUTER_DATA = {json.dumps(state)}</script>"),
        response(status=503),
    ]
    monkeypatch.setattr(parser, "ensure_ttwid", AsyncMock())
    probed_url = "https://cdn.example/probed.mp4"
    probe = (
        AsyncMock(return_value=ProbedVideo(probed_url, size, {}))
        if size
        else AsyncMock(side_effect=ParseException("Probe unavailable"))
    )
    monkeypatch.setattr(parser, "probe_video_url", probe)

    result = await parser.parse(*parser.search_url(case.url))

    assert http.get.call_args_list[0].args == (share_url,)
    assert result.title == "Sample video"
    assert result.author and result.author.name == "Alice"
    if quality:
        probe.assert_not_awaited()
        assert not result.video_contents
        return

    probe.assert_awaited_once_with("sample", share_url)
    (content,) = result.video_contents
    assert content.duration == 12
    assert content.size == size
    assert download_calls(downloader, ".mp4")[-1].args == (
        probed_url if size else play_address,
    )
    assert download_calls(downloader, ".jpg")[-1].args == (cover,)


def test_configured_ttwid_is_reused_for_share_page(make_parser):
    parser = make_parser(
        DouyinParser, cookies="sessionid=test; ttwid=ttwid_from_config"
    )

    assert parser._has_ttwid() is True
    headers = parser._sync_headers_for_url(
        "https://www.iesdouyin.com/share/video/1234567890123456/"
    )
    assert "ttwid=ttwid_from_config" in headers["Cookie"]


@pytest.mark.asyncio
async def test_ensure_ttwid_does_not_block_when_register_fails(make_parser):
    parser = make_parser(DouyinParser)
    parser._session.post.side_effect = ClientError("register endpoint down")

    await parser.ensure_ttwid()

    assert parser._has_ttwid() is False

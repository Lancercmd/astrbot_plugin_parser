"""Test TapTap and Linux DO community post parsing."""

import json
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import pytest

from data.plugins.astrbot_plugin_parser.core.exception import (
    LoginRequiredError,
    ParseException,
    VerificationRequiredError,
)
from data.plugins.astrbot_plugin_parser.core.models import (
    ImageContent,
    MediaSource,
    StickerContent,
    TextContent,
)
from data.plugins.astrbot_plugin_parser.core.parsers import LinuxDoParser, TapTapParser
from data.plugins.astrbot_plugin_parser.tests.parsers.cases import CASES


@pytest.mark.asyncio
async def test_taptap_search_returns_parseable_posts_in_upstream_order(
    make_parser, http, body_response, downloader
):
    parser = make_parser(TapTapParser)
    url = CASES["taptap"]["moment"].url
    post_id = url.rsplit("/", 1)[-1]
    cover = "https://img.tapimg.com/cover.jpg"
    first = {
        "type": "moment",
        "moment": {
            "id_str": post_id,
            "author": {"user": {"name": "Studio"}},
            "sharing": {"title": "Announcement", "image": {"small_url": cover}},
        },
        "search_content": {"summary": "New update"},
    }
    http.get.side_effect = [
        body_response(
            json.dumps(
                {
                    "data": {
                        "list": [
                            first,
                            {"type": "app", "app": {"id": 7}},
                            first,
                            {"type": "moment", "moment": {"id_str": "bad/id"}},
                            {
                                "type": "moment",
                                "moment": {
                                    "id_str": "123",
                                    "sharing": {
                                        "description": "A post without a title",
                                        "image": {
                                            "url": "https://untrusted.test/a.jpg"
                                        },
                                    },
                                },
                            },
                        ]
                    }
                }
            )
        ),
        body_response(
            json.dumps(
                {
                    "data": {
                        "moment": {
                            "id_str": post_id,
                            "topic": {"title": "Announcement"},
                        }
                    }
                }
            )
        ),
    ]

    assert parser.supports_search
    primary, secondary = await parser.search("  TapTap  ", page=2, count=2)
    request_url = urlsplit(http.get.call_args.args[0])
    assert request_url.path == "/webapiv2/search/v2/community"
    query = parse_qs(request_url.query)
    assert query["kw"] == ["TapTap"]
    assert query["from"] == query["limit"] == ["2"]
    assert "PN=WebApp" in query["X-UA"][0]
    assert primary.url == url
    assert (primary.title, primary.subtitle, primary.author) == (
        "Announcement",
        "New update",
        "Studio",
    )
    assert primary.thumbnail == cover and primary.thumbnail_via_server
    assert secondary.url == "https://www.taptap.cn/moment/123"
    assert secondary.title == "A post without a title"
    assert not secondary.thumbnail
    downloader.download.assert_not_called()
    assert isinstance(parser.search_thumbnail(primary), ImageContent)
    downloader.download.assert_called_once_with(cover, default_suffix=".jpg")
    parsed = await parser.parse(*parser.search_url(primary.url))
    assert parsed.title == primary.title


@pytest.mark.asyncio
async def test_taptap_search_distinguishes_no_results_from_invalid_response(
    make_parser, http, body_response
):
    parser = make_parser(TapTapParser)
    http.get.side_effect = [
        body_response('{"success": true, "data": {"list": []}}'),
        body_response('{"success": true, "data": {}}'),
    ]

    assert await parser.search("TapTap") == []
    with pytest.raises(ParseException, match="invalid result list"):
        await parser.search("TapTap")


@pytest.mark.asyncio
async def test_taptap_preserves_inline_images_and_footer(
    make_parser, http, body_response, downloader
):
    parser = make_parser(TapTapParser)
    downloader.download.side_effect = lambda url, **_: MediaSource.from_url(
        url, AsyncMock()
    )
    url = CASES["taptap"]["moment"].url
    post_id = url.rsplit("/", 1)[-1]
    http.get.side_effect = [
        body_response(
            json.dumps(
                {
                    "data": {
                        "moment": {
                            "id_str": post_id,
                            "created_time": 1700000000,
                            "topic": {"title": "Announcement"},
                            "author": {"user": {"name": "Studio"}},
                        },
                        "first_post": {
                            "contents": {
                                "json": [
                                    {
                                        "type": "paragraph",
                                        "children": [
                                            {"text": "Before "},
                                            {"text": "image"},
                                        ],
                                    },
                                    {
                                        "type": "image",
                                        "info": {
                                            "image": {
                                                "original_url": "https://img.tapimg.com/inline.jpg"
                                            },
                                            "img_url": "https://img.tapimg.com/preview.jpg",
                                        },
                                    },
                                    {
                                        "type": "paragraph",
                                        "children": [{"text": "After image"}],
                                    },
                                ]
                            },
                            "images": [
                                {"original_url": "https://img.tapimg.com/inline.jpg"}
                            ],
                            "footer_images": [
                                {"original_url": "https://img.tapimg.com/footer.jpg"}
                            ],
                        },
                    }
                }
            )
        )
    ]

    result = await parser.parse(*parser.search_url(url))

    assert result.title == "Announcement"
    assert result.author and result.author.name == "Studio"
    assert result.timestamp == 1700000000
    assert result.text == "Before image\nAfter image"
    assert [type(item) for item in result.contents] == [
        TextContent,
        ImageContent,
        TextContent,
        ImageContent,
    ]
    assert result.send_groups[0].contents[1:] == result.contents
    assert [item.url for item in result.img_contents] == [
        "https://img.tapimg.com/inline.jpg",
        "https://img.tapimg.com/footer.jpg",
    ]


@pytest.mark.asyncio
async def test_taptap_comment_emoji_preserves_text_order_and_actual_pictures(
    make_parser, http, body_response, downloader
):
    parser = make_parser(TapTapParser)
    downloader.download.side_effect = lambda url, **_: MediaSource.from_url(
        url, AsyncMock()
    )
    parser.cfg.rules.max_comments = 1
    url = CASES["taptap"]["moment"].url
    post_id = url.rsplit("/", 1)[-1]
    emoji = {
        "type": "tap_emoji",
        "text": "[表情_微笑]",
        "info": {
            "style": "inline",
            "img": {"original_url": "https://img.tapimg.com/smile.png"},
        },
    }
    http.get.side_effect = [
        body_response(
            json.dumps(
                {"data": {"moment": {"id_str": post_id, "topic": {"title": "Post"}}}}
            )
        ),
        body_response(
            json.dumps(
                {
                    "data": {
                        "list": [
                            {
                                "contents": {
                                    "json": [
                                        {
                                            "type": "paragraph",
                                            "children": [
                                                {"text": "Before "},
                                                emoji,
                                                {"text": " after"},
                                            ],
                                        },
                                        {
                                            "type": "image",
                                            "info": {
                                                "img_url": "https://img.tapimg.com/comment.jpg",
                                            },
                                        },
                                    ]
                                },
                                "images": [
                                    {
                                        "original_url": "https://img.tapimg.com/comment.jpg"
                                    }
                                ],
                                "child_posts": [
                                    {"contents": {"json": [{**emoji, "text": ""}]}},
                                    {
                                        "contents": {
                                            "json": [{"type": "tap_emoji", "text": ""}]
                                        }
                                    },
                                ],
                            }
                        ],
                    }
                }
            )
        ),
    ]

    result = await parser.parse(*parser.search_url(url))

    (comment,) = result.comments
    assert comment.text == "Before [表情_微笑] after"
    before, sticker, after = comment.body
    assert isinstance(before, TextContent) and before.text == "Before "
    assert isinstance(sticker, StickerContent) and sticker.layout == "inline"
    assert isinstance(after, TextContent) and after.text == " after"
    assert [picture.url for picture in comment.pictures] == [
        "https://img.tapimg.com/comment.jpg"
    ]
    labeled_reply, missing_reply = comment.replies
    (reply_sticker,) = labeled_reply.body
    assert (
        isinstance(reply_sticker, StickerContent)
        and reply_sticker.source is sticker.source
    )
    assert labeled_reply.text == missing_reply.text == "[表情]"
    assert not labeled_reply.pictures and not missing_reply.body


@pytest.mark.asyncio
async def test_taptap_resolves_plain_comment_emoji_and_preserves_unknown_tokens(
    make_parser, http, body_response, downloader
):
    parser = make_parser(TapTapParser)
    parser.cfg.rules.max_comments = 1
    url = CASES["taptap"]["moment"].url
    post_id = url.rsplit("/", 1)[-1]
    token = "[表情_斜眼笑]"
    unknown = "[表情_未知]"
    image_url = (
        "https://img.tapimg.com/market/images/d1b1dcc88719f6c9a639728cde152c4b.png"
    )
    downloader.download.side_effect = lambda url, **_: MediaSource.from_url(
        url, AsyncMock()
    )
    http.get.side_effect = [
        body_response(
            json.dumps(
                {"data": {"moment": {"id_str": post_id, "topic": {"title": "Post"}}}}
            )
        ),
        body_response(
            json.dumps(
                {
                    "data": {
                        "list": [
                            {
                                "contents": {
                                    "json": [
                                        {
                                            "type": "paragraph",
                                            "children": [
                                                {
                                                    "text": f"Before {token} after {unknown}"
                                                }
                                            ],
                                        }
                                    ]
                                },
                                "child_posts": [
                                    {"contents": {"json": [{"text": token}]}},
                                    {
                                        "contents": {
                                            "json": [
                                                {
                                                    "type": "tap_emoji",
                                                    "text": "",
                                                    "children": [{"text": token}],
                                                    "info": {
                                                        "img": {
                                                            "original_url": image_url
                                                        }
                                                    },
                                                }
                                            ]
                                        }
                                    },
                                ],
                            }
                        ]
                    }
                }
            )
        ),
    ]

    result = await parser.parse(*parser.search_url(url))

    (comment,) = result.comments
    before, sticker, after = comment.body
    assert isinstance(before, TextContent) and before.text == "Before "
    assert isinstance(sticker, StickerContent) and sticker.layout == "inline"
    assert sticker.fallback_text == token and sticker.source.url == image_url
    assert isinstance(after, TextContent) and after.text == f" after {unknown}"
    assert comment.text == f"Before {token} after {unknown}"
    assert not comment.pictures
    for reply in comment.replies:
        (reply_sticker,) = reply.body
        assert isinstance(reply_sticker, StickerContent)
        assert reply.text == token and reply_sticker.source is sticker.source
    downloader.download.assert_called_once_with(image_url, default_suffix=".png")


@pytest.mark.asyncio
async def test_taptap_resolves_pinned_video_as_hls(
    make_parser, http, body_response, ytdlp_downloader
):
    parser = make_parser(TapTapParser)
    url = CASES["taptap"]["explore"].url
    post_id = url.rsplit("/", 1)[-1]
    playlist = "https://pl.taptap.cn/hls/video.m3u8?ts=1"
    variant = "https://pl.taptap.cn/hls/high.m3u8?ts=1"
    http.get.side_effect = [
        body_response(
            json.dumps(
                {
                    "data": {
                        "moment": {
                            "id_str": post_id,
                            "topic": {"pin_video": {"video_id": 7}},
                        }
                    }
                }
            )
        ),
        body_response(
            json.dumps(
                {
                    "data": {
                        "list": [
                            {
                                "video_id": 7,
                                "play_url": {"url": playlist},
                                "info": {"duration": 59},
                            }
                        ]
                    }
                }
            )
        ),
        body_response(
            "#EXTM3U\n"
            "#EXT-X-STREAM-INF:BANDWIDTH=1000\nlow.m3u8\n"
            "#EXT-X-STREAM-INF:BANDWIDTH=2000\nhigh.m3u8?ts=1\n"
        ),
    ]

    result = await parser.parse(*parser.search_url(url))

    assert result.url == f"https://www.taptap.cn/moment/{post_id}"
    assert result.video_contents[0].duration == 59
    assert ytdlp_downloader.download_hls_video.call_args.args == (variant,)
    _, video_request, playlist_request = http.get.call_args_list
    assert parse_qs(urlsplit(video_request.args[0]).query)["video_ids"] == ["7"]
    assert playlist_request.args == (playlist,)


@pytest.mark.asyncio
@pytest.mark.parametrize("limit", [0, 1])
async def test_linuxdo_selects_main_post_and_scopes_cookie(
    make_parser, http, body_response, downloader, limit
):
    parser = make_parser(LinuxDoParser, cookies="_t=test-session")
    parser.cfg.rules.max_comments = limit
    url = CASES["linuxdo"]["topic"].url
    topic_id = int(url.rsplit("/", 1)[-1])
    http.get.side_effect = [
        body_response(
            json.dumps(
                {
                    "id": topic_id,
                    "title": "Discourse topic",
                    "posts_count": 5,
                    "post_stream": {
                        "posts": [
                            {
                                "post_number": 2,
                                "cooked": "<p>Reply</p>",
                                "username": "Reader",
                            },
                            {
                                "post_number": 1,
                                "created_at": "2026-01-01T00:00:00Z",
                                "display_username": "Member",
                                "avatar_template": "/avatar/{size}.png",
                                "cooked": '<p>Main post</p><img src="/uploads/image.jpg">',
                            },
                            {"post_number": 3, "cooked": "<p>Another reply</p>"},
                        ]
                    },
                }
            )
        )
    ]

    result = await parser.parse(*parser.search_url(f"https://linux.do/t/{topic_id}/42"))

    assert result.url == url
    assert result.author and result.author.name == "Member"
    assert result.timestamp == 1767225600
    assert result.text == "Main post"
    assert isinstance(result.contents[1], ImageContent)
    assert result.comment_count == 4
    assert [(item.author, item.text) for item in result.comments] == (
        [("Reader", "Reply")] if limit else []
    )
    http.get.assert_called_once()
    assert http.get.call_args.kwargs["headers"]["Cookie"] == "_t=test-session"
    assert http.get.call_args.kwargs["allow_redirects"] is False
    assert all(
        "Cookie" not in call.kwargs.get("headers", {})
        for call in downloader.download.call_args_list
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "headers", "error"),
    [
        (401, {}, LoginRequiredError),
        (403, {"cf-mitigated": "challenge"}, VerificationRequiredError),
    ],
)
async def test_linuxdo_reports_access_requirements(
    make_parser, http, response, status, headers, error
):
    parser = make_parser(LinuxDoParser)
    http.get.side_effect = [response(status=status, headers=headers)]

    with pytest.raises(error):
        await parser.parse(*parser.search_url(CASES["linuxdo"]["topic"].url))

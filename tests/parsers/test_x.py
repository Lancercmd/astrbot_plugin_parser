"""Test X status parsing through FxTwitter."""

from urllib.parse import urlsplit

import pytest

from data.plugins.astrbot_plugin_parser.core.exception import ParseException
from data.plugins.astrbot_plugin_parser.core.models import (
    GalleryContent,
    ImageContent,
    LinkContent,
    LivePhotoContent,
    PollContent,
    PollOption,
    PostReferenceContent,
    TextContent,
    VideoContent,
)
from data.plugins.astrbot_plugin_parser.core.parsers.x import XParser
from data.plugins.astrbot_plugin_parser.core.public_api import MediaParserImpl
from data.plugins.astrbot_plugin_parser.core.service import ParserService
from data.plugins.astrbot_plugin_parser.tests.parsers.cases import (
    CASES,
    Case,
    body_text,
    case_params,
    contents_of_type,
    download_calls,
)


@pytest.mark.asyncio
async def test_status_preserves_link_and_poll_in_the_shared_service(
    make_parser, http, response, monkeypatch
):
    parser = make_parser(XParser)
    url = CASES["x"]["text"].url
    link = "https://example.com/details"
    http.get.side_effect = [
        response(
            {
                "code": 200,
                "status": {
                    "type": "status",
                    "id": url.rsplit("/", 1)[-1],
                    "text": "Choose a date",
                    "raw_text": {
                        "facets": [
                            {"type": "url", "replacement": link, "display": "Details"},
                            {"type": "url", "replacement": link},
                            {"type": "url", "replacement": "javascript:void(0)"},
                        ]
                    },
                    "poll": {
                        "choices": [
                            {"label": "Friday", "count": 9},
                            {"label": "Saturday", "count": 3},
                        ],
                        "total_votes": 12,
                        "ends_at": "2025-10-01T10:30:00Z",
                    },
                },
            }
        )
    ]
    result = await parser.parse(*parser.search_url(url))
    post_body, link_content, poll = result.contents
    assert isinstance(post_body, TextContent)
    assert link_content == LinkContent(link, title="Details")
    assert isinstance(poll, PollContent) and poll.closed
    assert poll.options == (
        PollOption("Friday", votes=9),
        PollOption("Saturday", votes=3),
    )
    assert poll.total_votes == 12 and poll.total_voters is None

    service = ParserService(parser.cfg)
    monkeypatch.setitem(service._parsers, parser.platform.name, parser)
    http.get.side_effect = None
    http.get.return_value = response(
        {
            "code": 200,
            "status": {
                "type": "status",
                "id": url.rsplit("/", 1)[-1],
                "text": "Choose a date",
                "poll": {"choices": [{"label": "Friday"}, {"label": "Saturday"}]},
            },
        }
    )
    output = await MediaParserImpl(service).parse(url, platform=parser.platform.name)
    assert output["contents"] == [
        {"kind": "text", "text": "Choose a date"},
        {
            "kind": "poll",
            "text": "投票\nFriday\nSaturday",
            "options": [
                {"text": "Friday", "votes": None},
                {"text": "Saturday", "votes": None},
            ],
            "total_votes": None,
            "total_voters": None,
            "closed": False,
            "close_at": None,
        },
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("case", case_params("x", "status", "legacy_mobile_status"))
async def test_status_selects_highest_bitrate_trusted_mp4(
    case: Case, make_parser, http, response, downloader
):
    parser = make_parser(XParser)
    url = urlsplit(case.url)._replace(query="", fragment="").geturl()
    post_id = url.rsplit("/", 1)[-1]
    cover = "https://pbs.twimg.com/cover.jpg"
    video = "https://video.twimg.com/high.mp4?tag=14"
    http.get.side_effect = None
    http.get.return_value = response(
        {
            "code": 200,
            "status": {
                "type": "status",
                "id": post_id,
                "text": "Example status",
                "media": {
                    "all": [
                        {
                            "type": "video",
                            "thumbnail_url": cover,
                            "duration": 8.5,
                            "formats": [
                                {
                                    "container": "mp4",
                                    "url": "https://video.twimg.com/low.mp4",
                                    "bitrate": 256000,
                                },
                                {"container": "mp4", "url": video, "bitrate": 832000},
                                {
                                    "container": "m3u8",
                                    "url": "https://video.twimg.com/video.m3u8",
                                    "bitrate": 900000,
                                },
                                {
                                    "container": "mp4",
                                    "url": "https://untrusted.example/high.mp4",
                                    "bitrate": 1000000,
                                },
                            ],
                        }
                    ]
                },
            },
        }
    )

    result = await parser.parse(*parser.search_url(case.url))

    assert http.get.call_args.args == (f"https://api.fxtwitter.com/2/status/{post_id}",)
    assert result.url == url
    assert (result.platform.name, result.platform.display_name) == ("x", "X")
    assert body_text(result) == "Example status"
    assert not result.title
    assert contents_of_type(result, VideoContent)[0].duration == 8.5
    assert download_calls(downloader, ".jpg")[-1].args == (cover,)
    assert download_calls(downloader, ".mp4")[-1].args == (video,)


@pytest.mark.asyncio
@pytest.mark.parametrize("quoted", [False, True], ids=["text", "quote"])
async def test_status_handles_text_and_quoted_media(
    make_parser, http, response, downloader, quoted
):
    parser = make_parser(XParser)
    url = CASES["x"]["quote" if quoted else "text"].url
    avatar = "https://pbs.twimg.com/profile_images/author.jpg"
    post = {
        "type": "status",
        "id": url.rsplit("/", 1)[-1],
        "text": "Main & text",
        "likes": 0,
        "bookmarks": 3,
        "retweets": 21,
        "created_timestamp": 1142974214,
        "author": {"name": "Author", "screen_name": "author", "avatar_url": avatar},
        "media": {},
    }
    if quoted:
        post["quote"] = {
            "type": "status",
            "id": "42",
            "url": "https://x.com/original/status/42",
            "text": "Original text",
            "likes": 32,
            "author": {"screen_name": "original"},
            "created_at": "Thu Dec 07 18:09:33 +0000 2023",
            "quote": {
                "type": "status",
                "id": "43",
                "media": {
                    "all": [
                        {
                            "type": "photo",
                            "url": "https://pbs.twimg.com/media/inner.jpg",
                        }
                    ]
                },
            },
            "media": {
                "all": [
                    {
                        "type": "photo",
                        "url": "https://pbs.twimg.com/media/quoted.jpg",
                        "altText": "Quoted image",
                    },
                    {
                        "type": "photo",
                        "url": "https://pbs.twimg.com/media/second.jpg",
                        "altText": "Second image",
                    },
                ]
            },
        }
    http.get.side_effect = [response({"code": 200, "status": post})]

    result = await parser.parse(*parser.search_url(url))

    assert body_text(result) == "Main & text"
    assert (result.like_count, result.favorite_count, result.share_count) == (0, 3, 21)
    assert result.timestamp == 1142974214
    assert result.author and result.author.name == "Author" and result.author.avatar
    assert download_calls(downloader, ".jpg")[0].args == (avatar,)
    if quoted:
        assert isinstance(reference := result.contents[-1], PostReferenceContent)
        original = reference.post
        assert body_text(original) == "Original text"
        assert original.like_count == 32
        assert original.share_count is None
        assert original.url == "https://x.com/original/status/42"
        assert original.timestamp == 1701972573
        assert original.author and original.author.name == "original"
        quote_text, album = original.contents
        assert (
            isinstance(quote_text, TextContent) and quote_text.text == "Original text"
        )
        assert isinstance(album, GalleryContent)
        assert [
            image.alt for image in album.items if isinstance(image, ImageContent)
        ] == ["Quoted image", "Second image"]
        assert [request.args[0] for request in download_calls(downloader, ".jpg")] == [
            avatar,
            "https://pbs.twimg.com/media/quoted.jpg",
            "https://pbs.twimg.com/media/second.jpg",
        ]
    else:
        assert len(result.contents) == 1 and list(result.iter_referenced_posts()) == []


@pytest.mark.asyncio
async def test_gif_uses_direct_mp4_when_formats_are_missing(
    make_parser, http, response, downloader, monkeypatch
):
    parser = make_parser(XParser)
    url = CASES["x"]["gif"].url
    gif = "https://video.twimg.com/animated.mp4?tag=12"
    http.get.side_effect = None
    http.get.return_value = response(
        {
            "code": 200,
            "status": {
                "type": "status",
                "id": url.rsplit("/", 1)[-1],
                "media": {"all": [{"type": "gif", "url": gif}]},
            },
        }
    )

    result = await parser.parse(*parser.search_url(url))

    (clip,) = contents_of_type(result, VideoContent)
    assert clip.animated and clip.source.format is None
    assert not contents_of_type(result, LivePhotoContent)
    assert download_calls(downloader, ".mp4")[-1].args == (gif,)

    service = ParserService(parser.cfg)
    monkeypatch.setitem(service._parsers, parser.platform.name, parser)
    payload = await MediaParserImpl(service).parse(url, platform=parser.platform.name)
    assert [item["kind"] for item in payload["contents"]] == ["dynamic"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "payload", "message"),
    [
        (401, None, "帖子不存在或不可见"),
        (404, None, "帖子不存在或不可见"),
        (429, None, "FxTwitter 接口限流"),
        (200, {"code": 429}, "FxTwitter 接口限流"),
        (200, {"code": 200, "status": None}, "无效的帖子数据"),
    ],
)
async def test_status_reports_upstream_errors(
    make_parser, http, response, status, payload, message
):
    parser = make_parser(XParser)
    http.get.side_effect = [response(payload, status=status)]

    with pytest.raises(ParseException, match=message):
        await parser.parse(*parser.search_url(CASES["x"]["text"].url))


@pytest.mark.asyncio
async def test_status_keeps_all_ranked_direct_replies_from_first_response(
    make_parser, http, response, body_response
):
    parser = make_parser(XParser)
    parser.cfg.collection.max_comments = 1
    url = CASES["x"]["text"].url
    post = {"type": "status", "id": "20", "text": "Main post", "replies": 4}
    http.get.side_effect = [response({"code": 200, "status": post})]
    http.request.side_effect = [
        body_response(
            """
            {"code": 200, "status": {"type": "status", "id": "20"}, "replies": [
                {"type": "status", "id": "21", "text": "Nested reply",
                 "replying_to": {"status": "22"}},
                {"type": "status", "id": "22", "text": " First reply ",
                 "replying_to": {"status": "20"}, "author": {"screen_name": "alice"},
                 "likes": 12, "replies": 1, "created_timestamp": 1142974215},
                {"type": "status", "id": "23", "text": "Another reply",
                 "replying_to": {"status": "20"}}
            ]}
            """
        )
    ]

    result = await parser.parse(*parser.search_url(url))

    comment, second = result.comments
    assert second.text == "Another reply"
    assert (comment.author, comment.text) == ("alice", "First reply")
    assert (comment.like_count, comment.reply_count, comment.timestamp) == (
        12,
        1,
        1142974215,
    )
    assert result.comment_count == 4


@pytest.mark.asyncio
@pytest.mark.parametrize("limit", [0, 3], ids=["disabled", "unavailable"])
async def test_status_survives_unavailable_or_disabled_comments(
    make_parser, http, response, limit
):
    parser = make_parser(XParser)
    parser.cfg.collection.max_comments = limit
    url = CASES["x"]["text"].url
    post = {"type": "status", "id": "20", "text": "Main post", "replies": 4}
    http.get.side_effect = [response({"code": 200, "status": post})]
    http.request.side_effect = [response(status=503)]

    result = await parser.parse(*parser.search_url(url))

    assert body_text(result) == "Main post"
    assert not result.comments
    if limit:
        http.request.assert_called_once()
    else:
        http.request.assert_not_called()

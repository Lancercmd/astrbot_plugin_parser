"""Cover QQ Channel's public comment and search responses."""

import json
from base64 import b64encode
from functools import partial

import pytest

from data.plugins.astrbot_plugin_parser.core.exception import ParseException
from data.plugins.astrbot_plugin_parser.core.models import (
    AudioContent,
    ImageContent,
    MediaSource,
    StickerContent,
    TextContent,
    VideoContent,
)
from data.plugins.astrbot_plugin_parser.core.parsers import QQChannelParser
from data.plugins.astrbot_plugin_parser.core.service import ParserService
from data.plugins.astrbot_plugin_parser.core.utils.share import extract_qqchannel_card
from data.plugins.astrbot_plugin_parser.tests.parsers.cases import (
    body_text,
    contents_of_type,
    download_calls,
)

POST_URL = "https://pd.qq.com/g/channel123/post/B_post1"


DETAIL = {
    "feed": {
        "title": {"contents": [{"text_content": {"text": "Post title"}}]},
        "contents": {"contents": [{"text_content": {"text": "Post body"}}]},
    }
}


def _post_card(feed_id, channel="channel123"):
    card = {
        "title": {"text": f"Title {feed_id}"},
        "text": {
            "text": "Post excerpt",
            "jump_link": {
                "jump_link": "mqqguild://guild/openfeeddetail"
                f"?guild_number={channel}&feed_id={feed_id}"
            },
        },
        "describe": {"sub_title": {"text": "Post author"}},
        "content": [
            {"picture": {"large": {"pic_link": "https://channel.qpic.cn/cover"}}}
        ],
    }
    encoded_card = b64encode(json.dumps(card).encode()).decode()
    layout = {"template_id": 5, "data": encoded_card}
    return {
        "biz_id": 21,
        "layout_content": b64encode(json.dumps(layout).encode()).decode(),
    }


def _comment(author, text, **fields):
    return {
        "postUser": {"nick": author},
        "richContents": {"contents": [{"text_content": {"text": text}}]},
        **fields,
    }


@pytest.mark.asyncio
async def test_qqchannel_comments_keep_first_page_metadata(
    make_parser, http, body_response, downloader
):
    parser = make_parser(QQChannelParser)
    parser.cfg.collection.max_comments = 1
    first = _comment(
        "Commenter",
        "First comment",
        createTime="1775804424",
        likeInfo={"count": 2},
        replyCount=4,
        vecReply=[_comment("Reply author", "One preview reply")],
    )
    first["postUser"]["icon"] = {"iconUrl": "https://thirdqq.qlogo.cn/g"}
    detail = {
        "feed": {
            **DETAIL["feed"],
            "audios": [
                {"playUrl": "https://channel.qq.com/second.mp3", "display_index": 2},
                {"playUrl": "https://channel.qq.com/first.mp3", "display_index": 1},
            ],
        }
    }
    http.post.side_effect = [
        body_response(json.dumps({"retcode": 0, "data": detail})),
        body_response(
            json.dumps(
                {
                    "retcode": 0,
                    "data": {
                        "totalNum": "7",
                        "vecComment": [first, _comment("Second", "Other comment")],
                    },
                }
            )
        ),
    ]

    result = await parser.parse(*parser.search_url(POST_URL))

    assert body_text(result) == "Post body"
    assert result.source_id == "B_post1"
    assert len(contents_of_type(result, AudioContent)) == 2
    assert [call.args[0] for call in download_calls(downloader, ".mp3")] == [
        "https://channel.qq.com/first.mp3",
        "https://channel.qq.com/second.mp3",
    ]
    assert result.comment_count == 7
    comment, second = result.comments
    assert (second.author, second.text) == ("Second", "Other comment")
    assert (comment.author, comment.text) == ("Commenter", "First comment")
    assert (comment.timestamp, comment.like_count, comment.reply_count) == (
        1775804424,
        2,
        4,
    )
    assert comment.avatar is not None
    assert [reply.text for reply in comment.replies] == ["One preview reply"]


@pytest.mark.asyncio
async def test_qqchannel_keeps_body_with_the_same_long_prefix_as_title(
    make_parser, http, body_response
):
    parser = make_parser(QQChannelParser)
    prefix = "Shared words " * 30
    title = prefix + "title ending"
    body = prefix + "body ending"
    data = {
        "feed": {
            "title": {"contents": [{"text_content": {"text": title}}]},
            "contents": {"contents": [{"text_content": {"text": body}}]},
        }
    }
    http.post.side_effect = [body_response(json.dumps({"retcode": 0, "data": data}))]

    result = await parser.parse(*parser.search_url(POST_URL))

    assert result.title == title
    assert body_text(result) == body


@pytest.mark.asyncio
async def test_qqchannel_failed_comments_leave_post_available(
    make_parser, http, body_response
):
    parser = make_parser(QQChannelParser)
    parser.cfg.collection.max_comments = 3
    http.post.side_effect = [
        body_response(json.dumps({"retcode": 0, "data": DETAIL})),
        body_response(json.dumps({"retcode": 320, "data": {}})),
    ]

    result = await parser.parse(*parser.search_url(POST_URL))

    assert body_text(result) == "Post body"
    assert result.comments == []
    assert result.comment_count is None


@pytest.mark.asyncio
async def test_qqchannel_restores_inline_system_emoji_and_post_author_avatar(
    make_parser, http, body_response, downloader
):
    parser = make_parser(QQChannelParser)
    parser.cfg.collection.max_comments = 1
    avatar_url = "https://thirdqq.qlogo.cn/g?b=oidb&s=140"
    detail = {
        "feed": {
            **DETAIL["feed"],
            "poster": {
                "nick": "Post author",
                "icon": {
                    "iconUrl640": "https://untrusted.invalid/avatar.jpg",
                    "iconUrl140": avatar_url,
                    "iconUrl": "https://thirdqq.qlogo.cn/g?b=oidb&s=100",
                },
            },
        }
    }
    known = {"emoji_content": {"type": "1", "id": "277", "url": None}}
    unknown = {"emoji_content": {"type": "unknown", "id": "277", "url": None}}
    comment = {
        "richContents": {
            "contents": [
                {"text_content": {"text": "Before "}},
                known,
                {"text_content": {"text": " after "}},
                unknown,
            ]
        },
        "vecReply": [{"richContents": {"contents": [known]}}],
    }
    http.post.side_effect = [
        body_response(json.dumps({"retcode": 0, "data": detail})),
        body_response(json.dumps({"retcode": 0, "data": {"vecComment": [comment]}})),
    ]

    result = await parser.parse(*parser.search_url(POST_URL))

    assert result.author and result.author.name == "Post author"
    assert result.author.avatar is not None
    (parsed,) = result.comments
    assert parsed.text == "Before [表情] after [表情]"
    before, sticker, after, fallback = parsed.contents
    assert isinstance(before, TextContent) and before.text == "Before "
    assert isinstance(sticker, StickerContent) and sticker.block is False
    assert isinstance(after, TextContent) and after.text == " after "
    assert isinstance(fallback, TextContent) and fallback.text == "[表情]"
    assert isinstance(parsed.replies[0].contents[0], StickerContent)
    emoji_url = (
        "https://framework.cdn-go.cn/qqmoji/latest/sysface/gif/s277.gif?max_age=2592000"
    )
    assert {call.args[0] for call in downloader.download.call_args_list} == {
        avatar_url,
        emoji_url,
    }


@pytest.mark.asyncio
async def test_qqchannel_search_paginates_unique_posts_and_routes_result(
    make_parser, http, body_response
):
    parser = make_parser(QQChannelParser)
    service = ParserService(parser.cfg)
    service._parsers[parser.platform.name] = parser
    http.post.side_effect = [
        body_response(
            json.dumps(
                {
                    "retcode": 0,
                    "data": {
                        "result_code": 0,
                        "is_end": 0,
                        "session_info": "next",
                        "tab_content_result": {
                            "result_items": [
                                {"biz_id": 20, "name": "A channel"},
                                {"biz_id": 21, "layout_content": "malformed"},
                                _post_card("B_unsafe", channel="bad%2Fpath"),
                                _post_card("B_first"),
                            ]
                        },
                    },
                }
            )
        ),
        body_response(
            json.dumps(
                {
                    "retcode": 0,
                    "data": {
                        "result_code": 0,
                        "is_end": 1,
                        "tab_content_result": {
                            "result_items": [
                                _post_card("B_first"),
                                _post_card("B_post1"),
                                _post_card("B_post2"),
                            ]
                        },
                    },
                }
            )
        ),
        body_response(json.dumps({"retcode": 0, "data": DETAIL})),
    ]

    assert service.searchable_platforms() == [parser.platform]
    candidate, extra = await service.search("qqchannel", " topic ", page=2, count=1)

    assert extra.source_id == "B_post2"
    assert http.post.call_args_list[0].kwargs["json"]["key_word"] == "topic"
    assert http.post.call_args_list[1].kwargs["json"]["session_info"] == "next"
    assert candidate.url == POST_URL
    assert (candidate.title, candidate.summary, candidate.author.name) == (
        "Title B_post1",
        "Post excerpt",
        "Post author",
    )
    assert isinstance(candidate.cover.source, MediaSource)
    assert (
        body_text(await parser.parse(*parser.search_url(candidate.url))) == "Post body"
    )


@pytest.mark.asyncio
async def test_qqchannel_search_reports_api_failure(make_parser, http, body_response):
    parser = make_parser(QQChannelParser)
    http.post.side_effect = [
        body_response(json.dumps({"retcode": 0, "data": {"result_code": 2}})),
    ]

    with pytest.raises(ParseException):
        await parser.search("topic")


@pytest.mark.asyncio
@pytest.mark.parametrize("with_id", [True, False])
async def test_qqchannel_routes_card_and_has_preview_fallback(
    make_parser, http, body_response, with_id
):
    parser = make_parser(QQChannelParser)
    service = ParserService(parser.cfg)
    service._parsers[parser.platform.name] = parser
    share_url = "https://pd.qq.com/qqweb/qunpro/share?contentID=PUBLIC"
    card = extract_qqchannel_card(
        json.dumps(
            {
                "meta": {
                    "feed": {
                        "jumpUrl": share_url,
                        "title": "Preview",
                        "cover": "https://channel.qpic.cn/cover",
                        "busiData": json.dumps(
                            {"share_biz_data": {"feed_id": "B_public123"}}
                        )
                        if with_id
                        else "",
                    }
                }
            }
        )
    )
    assert card is not None
    http.post.side_effect = [
        body_response(
            json.dumps(
                {
                    "retcode": 0,
                    "data": {
                        "feed": {
                            "title": {
                                "contents": [{"text_content": {"text": "Full title"}}]
                            },
                            "contents": {
                                "contents": [{"text_content": {"text": "Full body"}}]
                            },
                            "images": [{"url": "https://channel.qpic.cn/detail"}],
                            "videos": [{"play_url": "https://video.qq.com/clip.mp4"}],
                        }
                    },
                }
            )
        )
    ]
    result = await service.parse_message(
        card.url, "test-session", preferred=(card.url, partial(parser.parse_card, card))
    )
    assert result and result.title == ("Full title" if with_id else "Preview")
    if with_id:
        assert body_text(result) == "Full body"
        assert contents_of_type(result, ImageContent) and contents_of_type(
            result, VideoContent
        )
        assert http.post.call_args.kwargs["json"]["feedId"] == "B_public123"
    else:
        assert len(contents_of_type(result, ImageContent)) == 1
        http.post.assert_not_called()
    assert await service.parse_message(card.url, "test-session") is None

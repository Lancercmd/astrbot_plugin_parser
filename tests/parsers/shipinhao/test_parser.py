"""Test WeChat Channels share and preview links."""

from urllib.parse import urlsplit

import pytest

from data.plugins.astrbot_plugin_parser.core.models import (
    GalleryContent,
    ImageContent,
    VideoContent,
)
from data.plugins.astrbot_plugin_parser.core.parsers.shipinhao import ShipinhaoParser
from data.plugins.astrbot_plugin_parser.tests.parsers.cases import (
    CASES,
    body_text,
    contents_of_type,
    download_calls,
)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "credentials",
    ["hy_user=fixture", "yb_user_id=fixture; yb_token=token", None],
    ids=["share-cookie", "share-scan", "preview"],
)
async def test_channels_fetches_feed(
    credentials, make_parser, http, response, downloader
):
    parser = make_parser(ShipinhaoParser)
    if credentials:
        parser.cfg.set_cookies("shipinhao", credentials)
    target: str | None = None
    preview = (
        "https://channels.weixin.qq.com/finder-preview/pages/feed?token=fixture&eid=123"
    )
    if credentials:
        url = CASES["shipinhao"]["short_link"].url
        share_id = urlsplit(url).path.rsplit("/", 1)[-1]
        target = (
            f"https://channels.weixin.qq.com/finder-preview/pages/sph?id={share_id}"
        )
        http.get.side_effect = [response(status=301, headers={"Location": target})]
        replies = [response({"data": {"playable_url": preview}})]
    else:
        url = preview
        replies = []
    video = "https://cdn.example/video.mp4"
    cover = "https://cdn.example/cover.jpg"
    http.post.side_effect = [
        *replies,
        response(
            {
                "errCode": 0,
                "data": {
                    "feedInfo": {
                        "description": "Sample feed",
                        "likeCountFmt": "0",
                        "favCountFmt": "400",
                        "forwardCountFmt": "1.2万",
                        "coverUrl": cover,
                        "h264VideoInfo": {"videoUrl": video, "duration": "24"},
                    },
                    "authorInfo": {"nickname": "Alice"},
                },
            }
        ),
    ]
    result = await parser.parse(*parser.search_url(url))

    assert result.url == url
    assert result.title == "Sample feed"
    assert (result.like_count, result.favorite_count, result.share_count) == (
        0,
        None,
        None,
    )
    assert "转发 1.2万" in result.extra["info"]
    assert result.approximate_counts == {"share_count": "1.2万"}
    assert result.author and result.author.name == "Alice"
    (content,) = contents_of_type(result, VideoContent)
    assert content.duration == 24
    assert download_calls(downloader, ".mp4")[-1].args == (video,)
    assert download_calls(downloader, ".jpg")[-1].args == (cover,)
    if credentials:
        http.get.assert_called_once()
        assert http.get.call_args.args == (url,)
        assert http.post.call_count == 2
        first = http.post.call_args_list[0]
        assert first.args == (parser.PARSE_URL,)
        assert first.kwargs["json"]["url"] == target
        headers = first.kwargs["headers"]
        if "yb_token" in credentials:
            assert headers["X-ID"] == "fixture"
            assert headers["X-Token"] == "token"
            assert "Cookie" not in headers
        else:
            assert headers["Cookie"] == credentials
    else:
        http.get.assert_not_called()
        http.post.assert_called_once()
    assert http.post.call_args.args[0].startswith(f"{parser.FEED_INFO_URL}?")
    assert http.post.call_args.kwargs["json"] == {
        "baseReq": {"generalToken": "fixture"},
        "exportId": "123",
    }


@pytest.mark.asyncio
async def test_channels_parses_picture_post(make_parser, http, response, downloader):
    parser = make_parser(ShipinhaoParser)
    parser.cfg.set_cookies("shipinhao", "hy_user=fixture")
    url = CASES["shipinhao"]["picture_post"].url
    share_id = urlsplit(url).path.rsplit("/", 1)[-1]
    target = f"https://channels.weixin.qq.com/finder-preview/pages/sph?id={share_id}"
    preview = (
        "https://channels.weixin.qq.com/finder-preview/pages/feed?token=fixture&eid=123"
    )
    pictures = ["https://cdn.example/first.jpg?a=1", "https://cdn.example/second.jpg"]
    http.get.side_effect = [response(status=301, headers={"Location": target})]
    http.post.side_effect = [
        response({"data": {"playable_url": preview}}),
        response(
            {
                "errCode": 0,
                "data": {
                    "feedInfo": {
                        "mediaType": 2,
                        "forwardCountFmt": "12",
                        "description": "Picture post\nSecond line",
                        "picInfo": [{"url": picture} for picture in pictures],
                        "coverUrl": "https://cdn.example/cover.jpg",
                    },
                    "authorInfo": {"nickname": "Alice"},
                },
            }
        ),
    ]

    result = await parser.parse(*parser.search_url(url))

    assert result.url == url
    assert body_text(result) == "Picture post\nSecond line"
    assert result.share_count == 12
    assert result.author and result.author.name == "Alice"
    gallery = result.contents[-1]
    assert isinstance(gallery, GalleryContent)
    assert [type(item) for item in gallery.items] == [ImageContent] * len(pictures)
    assert not contents_of_type(result, VideoContent)
    assert [call.args[0] for call in download_calls(downloader, ".jpg")] == pictures

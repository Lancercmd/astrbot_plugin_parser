import json
from unittest.mock import AsyncMock, Mock

import pytest

from data.plugins.astrbot_plugin_parser.core.models import Post
from data.plugins.astrbot_plugin_parser.core.parsers.bilibili import BilibiliParser
from data.plugins.astrbot_plugin_parser.core.parsers.bilibili.api import (
    BilibiliApiClient,
)
from data.plugins.astrbot_plugin_parser.tests.parsers.cases import download_calls


@pytest.mark.asyncio
async def test_search_videos_normalizes_results(response, http_session, downloader):
    payload = {
        "code": 0,
        "data": {
            "result": [
                {
                    "bvid": "BV1xx411c7mD",
                    "title": "<em>Parser</em> &amp; video",
                    "arcurl": "https://www.bilibili.com/video/BV1xx411c7mD",
                    "author": "Example creator",
                    "pic": "//i.example/cover.jpg",
                    "duration": "3:21",
                    "play": 12000,
                    "favorites": 35,
                },
                {"title": "Missing video id"},
            ]
        },
    }
    http_session.get.side_effect = [
        response(),
        response(
            html=json.dumps(payload), headers={"content-type": "application/json"}
        ),
    ]
    client = BilibiliApiClient(
        lambda: http_session,
        Mock(),
        {"User-Agent": "test"},
        retry_times=1,
        platform=BilibiliParser.platform,
        downloader=downloader,
    )

    (item,) = await client.search_videos("parser", count=5)

    assert item.platform == BilibiliParser.platform
    assert item.source_id == "BV1xx411c7mD"
    assert item.title == "Parser & video"
    assert item.url == "https://www.bilibili.com/video/BV1xx411c7mD"
    assert item.summary == ""
    assert item.cover.source is downloader.download.return_value
    assert download_calls(downloader, ".jpg") == [
        (
            ("https://i.example/cover.jpg",),
            {
                "default_suffix": ".jpg",
                "headers": {
                    "User-Agent": "test",
                    "Referer": "https://search.bilibili.com",
                },
            },
        )
    ]
    assert item.author.name == "Example creator"
    assert item.duration == 201
    assert item.view_count == 12000
    assert item.favorite_count == 35


def test_parse_search_response_rejects_html():
    with pytest.raises(ValueError, match="Unexpected Bilibili search response"):
        BilibiliApiClient._parse_search_response("<html>denied</html>", "text/html")


@pytest.mark.asyncio
async def test_parser_search_delegates_to_api_client(make_parser, monkeypatch):
    parser = make_parser(
        BilibiliParser,
        video_quality="720P",
        video_codec_list=["AVC"],
    )
    result = Post(
        BilibiliParser.platform,
        contents=None,
        source_id="BV1xx411c7mD",
        title="Example video",
        url="https://www.bilibili.com/video/BV1xx411c7mD",
    )
    search_videos = AsyncMock(return_value=[result])
    monkeypatch.setattr(parser.api_client, "search_videos", search_videos)

    assert parser.supports_search
    assert await parser.search("example", page=2, count=5) == [result]
    search_videos.assert_awaited_once_with("example", page=2, count=5)

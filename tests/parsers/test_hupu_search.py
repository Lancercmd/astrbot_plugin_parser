"""Cover public Hupu thread search through the mobile website."""

import json
from unittest.mock import call

import pytest

from data.plugins.astrbot_plugin_parser.core.exception import ContentUnavailableError
from data.plugins.astrbot_plugin_parser.core.parsers import HupuParser


@pytest.mark.asyncio
async def test_guest_search_returns_parseable_threads(
    make_parser, http, body_response, downloader
):
    image = "https://i3.hoopchina.com.cn/newsPost/cover.png"
    post = {
        "id": 644750642,
        "display_type": "threads",
        "title": "The <font color='red'>Lakers</font> &amp; Wolves",
        "username": "Reporter",
        "forum_name": "Basketball",
        "picture": image,
    }
    rows = [
        {"id": "abc", "title": "Invalid post ID"},
        {"id": 921, "display_type": "users", "title": "A user"},
        post,
        post,
        {"id": "456", "title": "Another post", "picture": "https://example.org/a.png"},
        {"id": 789, "title": "Beyond the result limit"},
    ]
    http.get.side_effect = [
        body_response(json.dumps({"status": "200", "data": {"result": {"data": rows}}}))
    ]
    parser = make_parser(HupuParser)

    first, second = await parser.search(" Lakers ", page=2, count=2)

    assert [parser.search_url(item.url)[1]["id"] for item in (first, second)] == [
        "644750642",
        "456",
    ]
    assert first.title == "The Lakers & Wolves"
    assert first.author == "Reporter" and first.subtitle == "Basketball"
    assert first.thumbnail == image and first.thumbnail_via_server
    request = http.get.call_args
    assert request.args == ("https://m.hupu.com/api/v2/search2",)
    assert request.kwargs["params"] == {
        "keyword": "Lakers",
        "puid": 0,
        "type": "posts",
        "topicId": 0,
        "page": 2,
    }
    assert not any(name.lower() == "cookie" for name in request.kwargs["headers"])
    downloader.download.assert_not_called()
    assert parser.search_thumbnail(first) is not None
    assert parser.search_thumbnail(second) is None
    assert downloader.download.call_args_list == [
        call(image, default_suffix=".jpg", headers={"Referer": first.url})
    ]


@pytest.mark.asyncio
async def test_empty_search_page(make_parser, http, body_response):
    http.get.side_effect = [body_response('{"status":"200","data":{"result":null}}')]
    parser = make_parser(HupuParser)

    assert await parser.search("Lakers", page=70) == []


@pytest.mark.asyncio
async def test_failed_search_is_reported(make_parser, http, body_response):
    http.get.side_effect = [body_response('{"status":"503","data":null}')]
    parser = make_parser(HupuParser)

    with pytest.raises(ContentUnavailableError):
        await parser.search("Lakers")

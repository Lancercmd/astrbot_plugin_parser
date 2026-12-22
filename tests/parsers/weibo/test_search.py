"""Cover the visitor session, normalized posts, and the pagination login boundary."""

import json
from http.cookies import SimpleCookie
from unittest.mock import AsyncMock, Mock

import pytest
from aiohttp import CookieJar
from yarl import URL

from data.plugins.astrbot_plugin_parser.core.exception import LoginRequiredError
from data.plugins.astrbot_plugin_parser.core.models import MediaSource
from data.plugins.astrbot_plugin_parser.core.parsers.weibo import WeiBoParser, search


@pytest.mark.asyncio
async def test_guest_search_renews_rejected_session_and_returns_parseable_posts(
    make_parser, monkeypatch, response, body_response
):
    parser = make_parser(WeiBoParser)
    guest = Mock(cookie_jar=CookieJar(), close=AsyncMock())
    monkeypatch.setattr(search, "ClientSession", lambda **kwargs: guest)
    homepage = 'auth?from=weibo&ver=6<script>request_id = "challenge123"</script>'
    post = {
        "id": "5234367615996775",
        "text": "今天的<b>天气</b><br>晴 &amp; 暖",
        "user": {"screen_name": "天气预报"},
        "thumbnail_pic": "https://wx1.sinaimg.cn/thumb150/sample.jpg",
    }
    posts = {"ok": 1, "data": {"cards": [{"mblog": post}, {"mblog": post}]}}
    guest.get.side_effect = [
        body_response(homepage),
        body_response(json.dumps({"ok": -100})),
        body_response(homepage),
        body_response(json.dumps(posts)),
        body_response(json.dumps(posts)),
    ]

    def issue_visitor(url, *, data, **kwargs):
        assert data["request_id"] == "challenge123"
        visitor = SimpleCookie("SUB=issued; Domain=.weibo.cn; Path=/; Secure")
        guest.cookie_jar.update_cookies(visitor, URL(url))
        return response()

    guest.post.side_effect = issue_visitor
    try:
        assert parser.supports_search
        (candidate,) = await parser.search("天气")
        assert candidate.title == "今天的天气 晴 & 暖"
        assert candidate.author.name == "天气预报"
        assert parser.search_url(candidate.url)[1]["wid"] == post["id"]
        assert isinstance(candidate.cover.source, MediaSource)
        assert await parser.search("天气", count=1) == [candidate]
        assert guest.post.call_count == 2
    finally:
        await parser._search.close()
    guest.close.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "cookies",
    [
        "SUB=account-session",
        ".weibo.com\tTRUE\t/\tTRUE\t0\tSUB\taccount-session\n"
        ".weibo.com\tTRUE\t/\tTRUE\t0\tOTHER\tdesktop-only",
    ],
    ids=["header", "netscape"],
)
async def test_following_pages_use_configured_account_cookie(
    make_parser, http, body_response, cookies
):
    parser = make_parser(WeiBoParser)
    with pytest.raises(LoginRequiredError):
        await parser.search("天气", page=2)
    http.get.assert_not_called()

    parser.cfg.set_cookies("weibo", cookies)
    http.get.side_effect = None
    http.get.return_value = body_response('{"ok":1,"data":{"cards":[]}}')
    assert await parser.search("天气", page=2) == []
    request = http.get.call_args
    assert request.args[0].host == "m.weibo.cn"
    assert request.kwargs["params"]["page"] == "2"
    assert request.kwargs["cookies"] == [("SUB", "account-session")]
    assert request.kwargs["allow_redirects"] is False

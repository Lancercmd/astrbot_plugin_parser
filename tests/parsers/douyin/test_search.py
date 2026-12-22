from unittest.mock import AsyncMock, Mock
from urllib.parse import parse_qs, urlsplit

import pytest

from data.plugins.astrbot_plugin_parser.core.exception import ParseException
from data.plugins.astrbot_plugin_parser.core.models import MediaSource
from data.plugins.astrbot_plugin_parser.core.parsers.douyin import DouyinParser
from data.plugins.astrbot_plugin_parser.core.parsers.douyin.abogus import (
    ABogus,
    sm3_hash,
)
from data.plugins.astrbot_plugin_parser.core.parsers.douyin.search import (
    DouyinSearchClient,
)
from data.plugins.astrbot_plugin_parser.tests.parsers.cases import download_calls


def test_sm3_known_test_vector():
    # GB/T 32905-2016 standard test vector for "abc"
    assert (
        sm3_hash(b"abc").hex()
        == "66c7f0f462eeedd9d1f2d46bdc10e4e24167c4875cf2f7a2297da02b8f4ba8e0"
    )


def test_abogus_produces_valid_signature():
    signer = ABogus(DouyinSearchClient.USER_AGENT)
    signature = signer.get_value(
        "device_platform=webapp&aid=6383&keyword=test",
        now_ms=1_750_000_000_000,
    )
    assert len(signature) >= 160
    assert all(
        ch in "Dkdpgh2ZmsQB80/MfvV36XI1R45-WUAlEixNLwoqYTOPuzKFjJnry79HbGcaStCe="
        for ch in signature
    )


@pytest.mark.asyncio
async def test_search_videos_normalizes_results(
    response, http_session, make_parser_config
):
    payload = {
        "status_code": 0,
        "log_pb": {"impr_id": "20261208000001"},
        "data": [
            {
                "aweme_info": {
                    "aweme_id": "1234567890123456",
                    "desc": "Example Douyin video",
                    "author": {"nickname": "Example creator"},
                    "video": {
                        "duration": 81300,
                        "cover": {"url_list": ["//p.example/cover.jpg"]},
                    },
                    "statistics": {
                        "play_count": 12000,
                        "digg_count": 14,
                        "collect_count": "7",
                        "share_count": 0,
                    },
                }
            },
            {"aweme_info": {"desc": "Missing video id"}},
        ],
    }
    http_session.get.side_effect = None
    http_session.get.return_value = response(payload)
    from data.plugins.astrbot_plugin_parser.core.utils.cookie import CookieJar

    config = make_parser_config(
        "douyin", cookies="sessionid=test; s_v_web_id=verify_abc; msToken=cookie_ms"
    )
    cookiejar = CookieJar(
        config,
        config.parser.douyin,
        domain="douyin.com",
    )
    client = DouyinSearchClient(
        lambda: http_session,
        cookiejar,
        retry_times=1,
        platform=DouyinParser.platform,
        cover_source=Mock(side_effect=lambda url: MediaSource(AsyncMock(), url=url)),
    )

    (item,) = await client.search_videos("example", page=2, count=5)

    assert item.platform == DouyinParser.platform
    assert item.contents is None
    assert item.source_id == "1234567890123456"
    assert item.title == "Example Douyin video"
    assert item.url == "https://www.douyin.com/video/1234567890123456"
    assert item.cover.source.url == "https://p.example/cover.jpg"
    assert item.author.name == "Example creator"
    assert item.duration == 81
    assert item.view_count == 12000
    assert (item.like_count, item.favorite_count, item.share_count) == (14, 7, 0)
    args, kwargs = http_session.get.call_args
    parsed = urlsplit(args[0])
    query = parse_qs(parsed.query)
    assert f"{parsed.scheme}://{parsed.netloc}{parsed.path}" == (
        DouyinSearchClient.SEARCH_API
    )
    # offset 按实际单页条数推进，不再固定 10
    assert query["offset"] == ["5"]
    assert query["count"] == ["5"]
    assert query["webid"] == ["abc"]
    assert query["msToken"] == ["cookie_ms"]
    assert query["a_bogus"] and len(query["a_bogus"][0]) >= 160
    assert "msToken=cookie_ms" in kwargs["headers"]["Cookie"]
    assert (
        kwargs["headers"]["Referer"]
        == "https://www.douyin.com/root/search/example?type=video"
    )


@pytest.mark.asyncio
async def test_search_clamps_page_size_to_max_page_size(
    response, http_session, make_parser_config
):
    from data.plugins.astrbot_plugin_parser.core.utils.cookie import CookieJar

    config = make_parser_config("douyin", cookies="sessionid=test; msToken=cookie_ms")
    cookiejar = CookieJar(
        config,
        config.parser.douyin,
        domain="douyin.com",
    )
    http_session.get.side_effect = None
    http_session.get.return_value = response({"status_code": 0, "data": []})
    client = DouyinSearchClient(
        lambda: http_session,
        cookiejar,
        retry_times=1,
        platform=DouyinParser.platform,
        cover_source=Mock(side_effect=lambda url: MediaSource(AsyncMock(), url=url)),
    )

    await client.search_videos("example", page=2, count=18)

    args, _ = http_session.get.call_args
    query = parse_qs(urlsplit(args[0]).query)
    assert query["count"] == [str(DouyinSearchClient.MAX_PAGE_SIZE)]
    assert query["offset"] == [str(DouyinSearchClient.MAX_PAGE_SIZE)]


@pytest.mark.asyncio
async def test_search_reuses_impr_id_as_search_id(
    response, http_session, make_parser_config
):
    from data.plugins.astrbot_plugin_parser.core.utils.cookie import CookieJar

    config = make_parser_config("douyin", cookies="sessionid=test; msToken=cookie_ms")
    cookiejar = CookieJar(
        config,
        config.parser.douyin,
        domain="douyin.com",
    )
    http_session.get.side_effect = [
        response({"status_code": 0, "log_pb": {"impr_id": "impr-1"}, "data": []}),
        response({"status_code": 0, "log_pb": {"impr_id": "impr-2"}, "data": []}),
    ]
    client = DouyinSearchClient(
        lambda: http_session,
        cookiejar,
        retry_times=1,
        platform=DouyinParser.platform,
        cover_source=Mock(side_effect=lambda url: MediaSource(AsyncMock(), url=url)),
    )

    await client.search_videos("example", page=1, count=10)
    await client.search_videos("example", page=2, count=10)

    first = parse_qs(urlsplit(http_session.get.call_args_list[0].args[0]).query)
    second = parse_qs(urlsplit(http_session.get.call_args_list[1].args[0]).query)
    assert "search_id" not in first
    assert second["search_id"] == ["impr-1"]


@pytest.mark.asyncio
async def test_search_reports_douyin_verification_check(
    response, http_session, make_parser_config
):
    from data.plugins.astrbot_plugin_parser.core.utils.cookie import CookieJar

    config = make_parser_config("douyin", cookies="sessionid=test; msToken=cookie_ms")
    cookiejar = CookieJar(
        config,
        config.parser.douyin,
        domain="douyin.com",
    )
    http_session.get.side_effect = None
    http_session.get.return_value = response(
        {
            "status_code": 0,
            "data": [],
            "search_nil_info": {"search_nil_type": "verify_check"},
        }
    )
    client = DouyinSearchClient(
        lambda: http_session,
        cookiejar,
        retry_times=1,
        platform=DouyinParser.platform,
        cover_source=Mock(side_effect=lambda url: MediaSource(AsyncMock(), url=url)),
    )

    with pytest.raises(ParseException, match="verification check"):
        await client.search_videos("example")


@pytest.mark.asyncio
async def test_parser_search_uses_requested_count(make_parser, monkeypatch):
    parser = make_parser(DouyinParser)
    search_videos = AsyncMock(return_value=[])
    monkeypatch.setattr(parser.search_client, "search_videos", search_videos)

    assert parser.supports_search
    assert await parser.search("example", page=2, count=5) == []
    search_videos.assert_awaited_once_with("example", page=2, count=5)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("thumbnail_url", "cookie"),
    [
        ("https://www.douyin.com/cover.jpg", "sessionid=test"),
        ("https://p.example/cover.jpg", None),
    ],
)
async def test_search_cover_uses_douyin_parser_headers(
    make_parser, thumbnail_url, cookie
):
    parser = make_parser(DouyinParser, cookies="sessionid=test")
    candidate = parser.search_client._normalize_search_row(
        {
            "aweme_info": {
                "aweme_id": "1234567890123456",
                "desc": "Example",
                "video": {"cover": {"url_list": [thumbnail_url]}},
                "statistics": {"play_count": 0, "digg_count": 20},
            },
        }
    )

    assert candidate is not None
    assert candidate.view_count is None
    assert candidate.cover.source is parser.downloader.download.return_value
    assert len(download_calls(parser.downloader, ".jpg")) == 1
    args, kwargs = download_calls(parser.downloader, ".jpg")[-1]
    assert args == (thumbnail_url,)
    assert kwargs["headers"]["Referer"] == "https://www.douyin.com/"
    assert kwargs["headers"].get("Cookie") == cookie


def test_cover_prefers_non_p3_node(make_parser):
    row = {
        "aweme_info": {
            "aweme_id": "1234567890123456",
            "desc": "Example",
            "video": {
                "cover": {
                    "url_list": [
                        "//p3-pc-sign.douyinpic.com/cover.jpeg",
                        "//p9-pc-sign.douyinpic.com/cover.jpeg",
                    ]
                }
            },
        }
    }

    parser = make_parser(DouyinParser)
    result = parser.search_client._normalize_search_row(row)

    assert result is not None
    assert (
        parser.downloader.download.call_args.args[0]
        == "https://p9-pc-sign.douyinpic.com/cover.jpeg"
    )


def test_cover_keeps_p3_when_it_is_the_only_node(make_parser):
    row = {
        "aweme_info": {
            "aweme_id": "1234567890123456",
            "desc": "Example",
            "video": {"cover": {"url_list": ["//p3-pc-sign.douyinpic.com/cover.jpeg"]}},
        }
    }

    parser = make_parser(DouyinParser)
    result = parser.search_client._normalize_search_row(row)

    assert result is not None
    assert (
        parser.downloader.download.call_args.args[0]
        == "https://p3-pc-sign.douyinpic.com/cover.jpeg"
    )

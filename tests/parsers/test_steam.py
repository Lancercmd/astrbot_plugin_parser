"""Exercise Steam parser behavior."""

import json
from urllib.parse import parse_qs, urlsplit

import pytest

from data.plugins.astrbot_plugin_parser.core.models import SearchResult
from data.plugins.astrbot_plugin_parser.core.parsers import SteamParser
from data.plugins.astrbot_plugin_parser.tests.parsers.cases import CASES, download_calls


@pytest.mark.asyncio
async def test_steam_only_uses_store_media(
    make_parser, http, body_response, downloader, ytdlp_downloader
):
    parser = make_parser(SteamParser)
    ytdlp_downloader.download_video_relaxed.return_value = (
        downloader.download.return_value
    )
    data = {
        "steam_appid": 12345,
        "name": "Game",
        "header_image": "https://shared.steamstatic.com/cover.jpg",
        "screenshots": [{"path_full": "https://example.invalid/screenshot.jpg"}],
        "movies": [
            {"mp4": {"max": "https://example.invalid/trailer.mp4"}},
            {"hls_h264": "https://video.steamstatic.com/master.m3u8"},
        ],
    }
    http.get.side_effect = [
        body_response(json.dumps({"12345": {"success": True, "data": data}}))
    ]
    result = await parser.parse(
        *parser.search_url("https://store.steampowered.com/app/12345/Game/")
    )

    assert result.title == "Game"
    assert len(result.img_contents) == 1
    assert len(result.video_contents) == 1
    assert result.send_groups[0].contents[0].text == result.header
    assert ytdlp_downloader.download_video_relaxed.call_args.args == (
        "https://video.steamstatic.com/master.m3u8",
    )
    assert not download_calls(downloader, ".mp4")
    http.request.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("has_profile", [True, False], ids=["profile", "game-icon"])
async def test_steam_card_loads_developer_avatar_or_game_icon(
    make_parser, http, body_response, downloader, has_profile
):
    parser = make_parser(SteamParser)
    url = "https://store.steampowered.com/app/12345/"
    icon = "https://shared.akamai.steamstatic.com/community_assets/images/apps/12345/icon.jpg"
    avatar = "https://avatars.akamai.steamstatic.com/studio.jpg"
    app = {"steam_appid": 12345, "name": "Game", "developers": ["Studio"]}
    profile = "/developer/studio" if has_profile else "/search/?developer=Studio"
    http.get.side_effect = [
        body_response(json.dumps({"12345": {"success": True, "data": app}})),
        body_response(
            f'<div id="developers_list"><a href="{profile}">Studio</a></div>'
            f'<div class="apphub_AppIcon"><img src="{icon}"></div>'
        ),
        *(
            [body_response(f'<img class="curator_avatar" src="{avatar}">')]
            if has_profile
            else []
        ),
    ]

    result = await parser.parse(*parser.search_url(url))

    assert result.author and result.author.name == "Studio"
    downloader.download.assert_not_called()
    assert (
        await result.author.get_avatar_path() == downloader.download.return_value.path
    )
    downloader.download.assert_called_once_with(
        avatar if has_profile else icon, default_suffix=".jpg"
    )


@pytest.mark.asyncio
async def test_steam_search_returns_selectable_games(
    make_parser, http, body_response, downloader
):
    parser = make_parser(SteamParser)
    cover = "https://shared.fastly.steamstatic.com/capsule.jpg"
    rows = (
        '<a class="search_result_row" href="https://store.steampowered.com/app/2358720/黑神话悟空/?snr=1">'
        f'<div class="search_capsule"><img src="{cover}"></div>'
        '<span class="title">黑神话：悟空</span><div class="search_released">2024 年 8 月 19 日</div>'
        '<div class="discount_original_price">¥268.00</div>'
        '<div class="discount_final_price">¥187.60</div></a>'
        '<a class="search_result_row" href="https://store.steampowered.com/bundle/123/">'
        '<span class="title">Bundle</span></a>'
        '<a class="search_result_row" href="https://example.invalid/app/123/">'
        '<span class="title">Off-site</span></a>'
    )
    app = {"steam_appid": 2358720, "name": "黑神话：悟空"}
    http.get.side_effect = [
        body_response(json.dumps({"success": 1, "start": 0, "results_html": rows})),
        body_response(json.dumps({"2358720": {"success": True, "data": app}})),
    ]

    results = await parser.search(" 黑神话 & 游戏 ")

    assert http.get.call_count == 1
    downloader.download.assert_not_called()
    query = parse_qs(urlsplit(http.get.call_args.args[0]).query)
    assert query["term"] == ["黑神话 & 游戏"]
    assert query["category1"] == ["998"]
    assert results == [
        SearchResult(
            "steam",
            "2358720",
            "黑神话：悟空",
            "https://store.steampowered.com/app/2358720/",
            subtitle="¥187.60 · 2024 年 8 月 19 日",
            thumbnail=cover,
            thumbnail_via_server=True,
        )
    ]
    (result,) = results
    assert parser.search_thumbnail(result) is not None
    downloader.download.assert_called_once_with(cover, default_suffix=".jpg")
    preview = await parser.parse(*parser.search_url(result.url))
    assert preview.title == result.title


@pytest.mark.asyncio
async def test_steam_search_slices_across_store_pages(make_parser, http, body_response):
    parser = make_parser(SteamParser)
    http.get.side_effect = [
        body_response(
            json.dumps(
                {
                    "success": 1,
                    "start": offset,
                    "results_html": "".join(
                        f'<a class="search_result_row" href="https://store.steampowered.com/app/{app_id}/">'
                        f'<span class="title">Game {app_id}</span></a>'
                        for app_id in range(100 + offset, 150 + offset)
                    ),
                }
            )
        )
        for offset in (0, 50)
    ]

    results = await parser.search("Game", page=5, count=12)
    following_page = await parser.search("Game", page=6, count=12)

    assert [result.item_id for result in results] == [
        str(app_id) for app_id in range(148, 160)
    ]
    assert [result.item_id for result in following_page] == [
        str(app_id) for app_id in range(160, 172)
    ]
    assert [
        parse_qs(urlsplit(request.args[0]).query)["page"]
        for request in http.get.call_args_list
    ] == [["1"], ["2"]]


@pytest.mark.asyncio
async def test_steam_search_stops_at_clamped_last_page(
    make_parser, http, body_response
):
    parser = make_parser(SteamParser)
    http.get.side_effect = [
        body_response(
            json.dumps(
                {
                    "success": 1,
                    "start": 73,
                    "results_html": (
                        '<a class="search_result_row" href="https://store.steampowered.com/app/123/">'
                        '<span class="title">Last game</span></a>'
                    ),
                }
            )
        )
    ]

    assert await parser.search("Game", page=10, count=12) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("available", [True, False], ids=["reviews", "rate-limited"])
async def test_steam_reviews_preserve_store_preview(
    make_parser, http, response, body_response, available
):
    parser = make_parser(SteamParser)
    parser.cfg.rules.max_comments = 1
    url = CASES["steam"]["store"].url
    app_id = parser.search_url(url)[1][1]
    app = {
        "steam_appid": int(app_id),
        "name": "Game",
        "short_description": "Store description",
    }
    http.get.side_effect = [
        body_response(json.dumps({app_id: {"success": True, "data": app}}))
    ]
    reviews = {
        "response": {
            "query_summary": {"total_reviews": 42},
            "reviews": [
                {
                    "review": "Great game",
                    "voted_up": True,
                    "votes_up": 3,
                    "timestamp_created": 1700000000,
                    "developer_response": "Thank you",
                    "timestamp_dev_responded": 1700000001,
                },
                {"review": "Second review"},
            ],
        }
    }
    http.request.side_effect = [
        body_response(json.dumps(reviews)) if available else response(status=429)
    ]

    result = await parser.parse(*parser.search_url(url))

    assert result.title == "Game"
    assert result.text == "Store description"
    assert http.request.call_count == 1
    assert http.request.call_args.kwargs["params"] == {
        "appid": app_id,
        "filter": 1,
        "languages[0]": "schinese",
        "purchase_type": 0,
        "num_per_page": 1,
    }
    if available:
        assert result.comment_count == 42
        (review,) = result.comments
        assert (review.author, review.text) == ("Steam 用户", "推荐\nGreat game")
        assert (review.like_count, review.timestamp) == (3, 1700000000)
        (reply,) = review.replies
        assert (reply.text, reply.timestamp) == ("Thank you", 1700000001)
    else:
        assert result.comments == []
        assert result.comment_count is None

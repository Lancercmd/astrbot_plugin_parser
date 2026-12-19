"""Cover migrated parser entry points and the QQ card metadata path."""

import base64
import json
from unittest.mock import AsyncMock, Mock, call
from urllib.parse import parse_qs, quote, urlsplit

import pytest

from astrbot.core.message.components import Image, Plain
from data.plugins.astrbot_plugin_parser.core.exception import (
    ContentUnavailableError,
    ParseException,
    VerificationRequiredError,
)
from data.plugins.astrbot_plugin_parser.core.models import (
    CodeBlockContent,
    ImageContent,
    LinkContent,
    MathContent,
    MediaSource,
    SearchResult,
    StickerContent,
    TableContent,
    TextContent,
    VideoContent,
)
from data.plugins.astrbot_plugin_parser.core.parsers import (
    BilibiliParser,
    CNBlogsParser,
    CSDNParser,
    DouyinParser,
    FanqieParser,
    GiteeParser,
    GitHubParser,
    GitLabParser,
    HupuParser,
    QQChannelParser,
    SteamParser,
    TiebaParser,
    ToutiaoParser,
    V2EXParser,
    WeChatArticleParser,
)
from data.plugins.astrbot_plugin_parser.core.sender import MessageSender
from data.plugins.astrbot_plugin_parser.core.service import ParserService
from data.plugins.astrbot_plugin_parser.core.utils.share import extract_qqchannel_card
from data.plugins.astrbot_plugin_parser.tests.parsers.cases import CASES, download_calls


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("parser_type", "url", "page"),
    [
        (
            CNBlogsParser,
            "https://www.cnblogs.com/ada/p/12345.html",
            '<h1 id="cb_post_title_url">Article</h1><div id="cnblogs_post_body">'
            '<pre>  code\n    indented</pre><img src="//img2024.cnblogs.com/p.png">'
            "<p>After</p></div>",
        ),
        (
            CSDNParser,
            "https://blog.csdn.net/ada/article/details/12345",
            '<h1 id="articleContentId">Article</h1><div id="content_views">'
            '<pre>  code\n    indented</pre><img src="//i-blog.csdnimg.cn/p.png">'
            "<p>After</p></div>",
        ),
    ],
)
async def test_dev_articles_keep_code_and_inline_image_order(
    make_parser, http, body_response, parser_type, url, page
):
    parser = make_parser(parser_type)
    http.get.side_effect = [body_response(page + "<aside>Unrelated</aside>")]
    result = await parser.parse(*parser.search_url(url))

    assert result.title == "Article"
    assert result.text == "  code\n    indented\nAfter"
    assert [type(item) for item in result.contents] == [
        CodeBlockContent,
        ImageContent,
        TextContent,
    ]
    http.request.assert_not_called()


@pytest.mark.asyncio
async def test_csdn_preserves_prism_code_language_and_layout(
    make_parser, http, body_response
):
    parser = make_parser(CSDNParser)
    http.get.side_effect = [
        body_response(
            '<h1 id="articleContentId">Article</h1><div id="content_views">'
            "<p>Run <code>sample()</code>.</p>"
            '<pre><code class="prism language-python">'
            '<span class="token keyword">if</span> a &lt; b:\n'
            '    <span class="token string">print("&amp;")</span><br><br>'
            '<a class="hljs-button">Copy</a>sample()\n'
            "</code></pre><p>After</p></div>"
        )
    ]
    result = await parser.parse(*parser.search_url(CASES["csdn"]["code"].url))

    before, code, after = result.contents
    assert before.text == "Run sample()."
    assert code == CodeBlockContent('if a < b:\n    print("&")\n\nsample()\n', "python")
    assert after.text == "After"
    assert result.text == f"{before.text}\n{code.text}\n{after.text}"
    assert result.send_groups[0].contents[1:] == [before, code, after]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("parser_type", "case", "heading_id", "body_id"),
    [
        (CSDNParser, CASES["csdn"]["code"], "articleContentId", "content_views"),
        (
            CNBlogsParser,
            CASES["cnblogs"]["video"],
            "cb_post_title_url",
            "cnblogs_post_body",
        ),
    ],
)
async def test_dev_articles_preserve_table_columns_and_order(
    make_parser, http, body_response, parser_type, case, heading_id, body_id
):
    parser = make_parser(parser_type)
    http.get.side_effect = [
        body_response(
            f'<h1 id="{heading_id}">Article</h1><div id="{body_id}">'
            "<p>Before</p><table><thead><tr><th>Option</th><th>Notes</th></tr></thead>"
            "<tbody><tr><td>A | B</td><td><strong>x</strong>&lt;y<br>Next</td></tr>"
            "<tr><td>Default</td><td></td></tr></tbody></table>"
            "<pre>sample()</pre><p>After</p></div>"
        )
    ]
    result = await parser.parse(*parser.search_url(case.url))

    before, table, code, after = result.contents
    assert (before.text, after.text) == ("Before", "After")
    assert code == CodeBlockContent("sample()")
    assert table == TableContent(
        ("Option", "Notes"), (("A | B", "x<y\nNext"), ("Default", ""))
    )
    assert (
        result.text
        == "Before\nOption │ Notes\nA | B │ x<y Next\nDefault │ \nsample()\nAfter"
    )
    assert result.send_groups[0].contents[1:] == [before, table, code, after]


@pytest.mark.asyncio
async def test_csdn_search_returns_selectable_articles(
    make_parser, http, body_response
):
    parser = make_parser(CSDNParser)
    first = "https://blog.csdn.net/ada/article/details/12345"
    second = "https://blog.csdn.net/alice/article/details/23456"
    http.get.side_effect = [
        body_response(
            json.dumps(
                {
                    "result_vos": [
                        {
                            "url": "https://download.csdn.net/download/12345",
                            "title": "Download",
                        },
                        {
                            "url": "https://m.blog.csdn.net/ada/article/details/12345",
                            "title": "Mobile",
                        },
                        {
                            "url": f"{first}/?tracking=1",
                            "title": "<em>Python</em> &amp; asyncio",
                            "description": "Learn <em>asyncio</em>",
                            "author": " Ada ",
                        },
                        {"url": first, "title": "Duplicate"},
                        {"url": second, "title": "Second"},
                        {
                            "url": "https://blog.csdn.net/bob/article/details/34567",
                            "title": "Beyond the configured limit",
                        },
                    ]
                }
            )
        ),
        body_response(
            '<h1 id="articleContentId">Python &amp; asyncio</h1>'
            '<div id="content_views"><p>Article body</p></div>'
        ),
    ]

    assert parser.supports_search
    results = await parser.search("  Python asyncio  ", page=2, count=2)
    assert [(item.item_id, item.url) for item in results] == [
        ("12345", first),
        ("23456", second),
    ]
    assert (results[0].title, results[0].subtitle, results[0].author) == (
        "Python & asyncio",
        "Learn asyncio",
        "Ada",
    )
    request = urlsplit(http.get.call_args.args[0])
    assert (request.hostname, request.path) == ("so.csdn.net", "/api/v3/search")
    assert parse_qs(request.query) == {
        "q": ["Python asyncio"],
        "t": ["blog"],
        "p": ["2"],
        "ps": ["2"],
    }
    selected = await parser.parse(*parser.search_url(results[0].url))
    assert (selected.url, selected.title, selected.text) == (
        first,
        "Python & asyncio",
        "Article body",
    )


@pytest.mark.asyncio
async def test_csdn_search_distinguishes_empty_results_from_invalid_response(
    make_parser, http, body_response
):
    parser = make_parser(CSDNParser)
    http.get.side_effect = [
        body_response('{"result_vos": []}'),
        body_response("<html>Unavailable</html>"),
    ]

    assert await parser.search("no matches") == []
    with pytest.raises(ParseException):
        await parser.search("unavailable")


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [200, 521])
async def test_csdn_reads_optional_public_comments(
    make_parser, http, body_response, downloader, status
):
    parser = make_parser(CSDNParser)
    parser.cfg.rules.max_comments = 1
    url = "https://blog.csdn.net/ada/article/details/12345"
    avatar_url = "https://profile-avatar.csdnimg.cn/ada.jpg"
    http.get.side_effect = [
        body_response(
            '<h1 id="articleContentId">Article</h1><div id="content_views">Body</div>'
        )
    ]
    comments = body_response(
        json.dumps(
            {
                "code": 200,
                "data": {
                    "count": 12,
                    "list": [
                        {"info": {"content": ""}},
                        {
                            "info": {
                                "nickName": "Ada",
                                "content": "Thanks &amp; good luck!",
                                "digg": 5,
                                "avatar": avatar_url,
                            }
                        },
                        {"info": {"content": "Beyond the configured limit"}},
                    ],
                },
            }
        )
    )
    comments.status = status
    http.request.side_effect = [comments]

    result = await parser.parse(*parser.search_url(url))

    assert result.text == "Body"
    http.request.assert_called_once_with(
        "POST",
        "https://blog.csdn.net/phoenix/web/v1/comment/list/12345",
        allow_redirects=False,
        params={"page": 1, "size": 1, "fold": "unfold", "commentId": ""},
        headers={"Referer": url},
    )
    if status == 200:
        assert result.comment_count == 12
        (comment,) = result.comments
        assert (comment.author, comment.text, comment.like_count) == (
            "Ada",
            "Thanks & good luck!",
            5,
        )
        assert comment.avatar is downloader.download.return_value
        downloader.download.assert_called_once_with(avatar_url, default_suffix=".jpg")
        assert "Ada（5 赞）：Thanks & good luck!" in result.comments_text
    else:
        assert result.comments == []
        assert result.comment_count is None


@pytest.mark.asyncio
async def test_cnblogs_preserves_formula_modes_and_code_language(
    make_parser, http, body_response
):
    parser = make_parser(CNBlogsParser)
    http.get.side_effect = [
        body_response(
            '<h1 id="cb_post_title_url">Article</h1><div id="cnblogs_post_body">'
            r'<p>Before <span class="math inline">\(z_i\)</span> after.</p>'
            '<div class="math display">'
            r"\[L = -\sum_{i=1}^{K} y_i \log \hat{y}_i"
            "\n" + r"\]" + "</div>"
            '<pre><code class="language-python">if a &lt; b:<br>    print(a)\n</code></pre>'
            "</div>"
        )
    ]
    url = CASES["cnblogs"]["formula"].url
    result = await parser.parse(*parser.search_url(url))

    sentence, formula, code = result.contents
    assert isinstance(sentence, TextContent)
    assert sentence.inline_parts == ("Before ", MathContent("z_i"), " after.")
    assert formula == MathContent(r"L = -\sum_{i=1}^{K} y_i \log \hat{y}_i", True)
    assert code == CodeBlockContent("if a < b:\n    print(a)\n", "python")
    assert result.text == f"{sentence.text}\n{formula.plain_text}\n{code.text}"


@pytest.mark.asyncio
async def test_cnblogs_keeps_direct_videos_in_article_order(
    make_parser, http, body_response, downloader
):
    parser = make_parser(CNBlogsParser)
    webm_url = "https://gitee.com/ada/book/raw/master/assets/demo.webm"
    mp4_url = "https://www.cnblogs.com/assets/demo.mp4"
    http.get.side_effect = [
        body_response(
            '<h1 id="cb_post_title_url">Article</h1><div id="cnblogs_post_body">'
            "<p>Before</p><video>"
            '<source src="https://gitee.com.example.invalid/other.webm">'
            f'<source src="{webm_url}" type="video/webm">'
            '</video><p>Between</p><video src="/assets/demo.mp4"></video>'
            "<p>After</p></div>"
        )
    ]
    url = CASES["cnblogs"]["video"].url
    result = await parser.parse(*parser.search_url(url))

    before, webm, between, mp4, after = result.contents
    assert [before.text, between.text, after.text] == ["Before", "Between", "After"]
    assert [video.format for video in result.video_contents] == ["webm", "mp4"]
    assert result.send_groups[0].contents[1:] == [before, webm, between, mp4, after]
    assert downloader.download.call_args_list == [
        call(webm_url, default_suffix=".webm", headers={"Referer": result.url}),
        call(mp4_url, default_suffix=".mp4", headers={"Referer": result.url}),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("feed_available", [True, False])
async def test_cnblogs_uses_matching_public_feed_avatar(
    make_parser, http, body_response, downloader, feed_available
):
    parser = make_parser(CNBlogsParser)
    article = body_response(
        '<h1 id="cb_post_title_url">Article</h1><div id="cnblogs_post_body">Body</div>'
        '<div id="post_detail"><p class="postDesc">'
        '<a href="https://www.cnblogs.com/ada">Ada</a></p></div>'
    )
    avatar = "https://pic.cnblogs.com/face/ada.jpg"
    if feed_available:
        http.get.side_effect = [
            article,
            body_response(
                '<article class="post-item">'
                '<a class="post-item-author" href="https://www.cnblogs.com/other">Ada</a>'
                '<img class="avatar" src="https://pic.cnblogs.com/face/other.jpg">'
                "</article>"
            ),
            body_response(
                '<article class="post-item">'
                '<a class="post-item-author" href="https://www.cnblogs.com/ada/">Ada</a>'
                f'<img class="avatar" src="{avatar}">'
                "</article>"
            ),
        ]
    else:
        http.get.side_effect = [article, TimeoutError()]
    url = "https://www.cnblogs.com/ada/p/12345"
    result = await parser.parse(*parser.search_url(url))

    assert result.text == "Body"
    assert result.author and result.author.name == "Ada"
    if feed_available:
        assert result.author.avatar is downloader.download.return_value
        downloader.download.assert_called_once_with(
            avatar, default_suffix=".jpg", headers={"Referer": result.url}
        )
    else:
        assert result.author.avatar is None
        downloader.download.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("header", "avatar_url"),
    [
        (
            "//i3.hoopchina.com.cn/user/ada.png",
            "https://i3.hoopchina.com.cn/user/ada.png",
        ),
        (None, None),
        ("https://example.com/ada.png", None),
    ],
)
async def test_mobile_hupu_uses_public_main_post(
    make_parser, http, body_response, header, avatar_url
):
    parser = make_parser(HupuParser)
    page_props = {
        "threadData": {
            "data": {
                "basicInfo": {"tid": 12345, "status": 0},
                "visibleRange": "ALL_SEE",
                "moduleConfigList": {"user": {"moduleContent": {"header": header}}},
            }
        },
        "threadInfo": {
            "t_detail": {
                "tid": 12345,
                "title": "Thread",
                "content": '<p>Main post</p><video src="//v.hupu.com/clip.mp4"></video>',
            },
            "t_author": {"username": "Ada", "header": None},
        },
        "initialRepliesData": {"content": "Do not show replies"},
    }
    state = json.dumps({"props": {"pageProps": page_props}})
    http.get.side_effect = [
        body_response(f'<script id="__NEXT_DATA__">{state}</script>')
    ]
    result = await parser.parse(*parser.search_url("https://m.hupu.com/bbs/12345.html"))

    assert result.url == "https://bbs.hupu.com/12345.html"
    assert result.author and result.author.name == "Ada"
    avatar_calls = download_calls(parser.downloader, ".jpg")
    if avatar_url:
        assert result.author.avatar is parser.downloader.download.return_value
        assert [request.args[0] for request in avatar_calls] == [avatar_url]
    else:
        assert result.author.avatar is None
        assert not avatar_calls
    assert result.text == "Main post"
    assert len(result.video_contents) == 1
    assert len(download_calls(parser.downloader, ".mp4")) == 1


@pytest.mark.asyncio
async def test_hupu_text_post_sends_preview_card(
    make_parser, http, body_response, plugin_dir
):
    parser = make_parser(HupuParser)
    config = parser.cfg
    config.send.render_card = True
    config.font_path = plugin_dir / "resources" / "HYSongYunLangHeiW-1.ttf"
    config.video_button_path = plugin_dir / "resources" / "media_button.png"
    config.logo_dir = plugin_dir / "views" / "parser" / "logos"
    thread = {"tid": 644733506, "title": "Thread", "content": "<p>Main post</p>"}
    state = json.dumps({"props": {"pageProps": {"detail": {"thread": thread}}}})
    http.get.side_effect = [
        body_response(f'<script id="__NEXT_DATA__">{state}</script>')
    ]
    result = await parser.parse(
        *parser.search_url("https://bbs.hupu.com/644733506.html")
    )
    sender = MessageSender(config, ParserService(config))
    sender.renderer.load_resources()
    event = Mock(send=AsyncMock(), chain_result=lambda segments: segments)

    assert await sender.send_parse_result(event, result)

    (delivery,) = event.send.await_args_list
    card, title, body = delivery.args[0]
    assert isinstance(card, Image)
    assert isinstance(title, Plain) and title.text == "Thread"
    assert isinstance(body, Plain) and body.text == "Main post"


@pytest.mark.asyncio
async def test_v2ex_falls_back_to_plain_topic_text(make_parser, http, body_response):
    parser = make_parser(V2EXParser)
    http.get.side_effect = [
        body_response(
            json.dumps([{"id": 12345, "title": "Topic", "content": "<x>\ntext"}])
        )
    ]
    result = await parser.parse(
        *parser.search_url("https://www.v2ex.com/t/12345#reply12")
    )

    assert result.title == "Topic"
    assert result.text == "<x>\ntext"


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


@pytest.mark.asyncio
async def test_toutiao_preserves_the_public_playback_query(
    make_parser, http, body_response
):
    parser = make_parser(ToutiaoParser)
    query = "Action=GetPlayInfo&X-Amz-Credential=a%2Fb"
    token = base64.b64encode(json.dumps({"GetPlayInfoToken": query}).encode()).decode()
    state = quote(
        json.dumps(
            {
                "articleInfo": {
                    "gid": "12345",
                    "title": "Video",
                    "playAuthTokenV2": token,
                }
            }
        )
    )
    video_url = "https://v11-x.toutiaovod.com/public/clip?signature=abc"
    variants = {
        "Result": {
            "Data": {
                "PlayInfoList": [
                    {"MainPlayUrl": "https://example.invalid/clip", "Bitrate": 100},
                    {"MainPlayUrl": video_url, "Bitrate": 50, "Format": "mp4"},
                ]
            }
        }
    }
    http.get.side_effect = [
        body_response(f"<script>{state}</script>"),
        body_response(json.dumps(variants)),
    ]
    result = await parser.parse(
        *parser.search_url("https://www.toutiao.com/video/12345/")
    )

    assert len(result.video_contents) == 1
    assert str(http.get.call_args.args[0]) == f"https://vod.bytedanceapi.com/?{query}"
    assert download_calls(parser.downloader, ".mp4")[-1].args == (video_url,)


@pytest.mark.asyncio
async def test_toutiao_micro_post_reads_thread_base(make_parser, http, body_response):
    parser = make_parser(ToutiaoParser)
    base = {
        "groupId": "12345",
        "content": "Post",
        "user": {"info": {"name": "Ada"}},
        "largeImageList": [{"urlList": [{"url": "https://p3.toutiaoimg.com/a.jpg"}]}],
    }
    state = quote(json.dumps({"articleInfo": {"thread": {"threadBase": base}}}))
    http.get.side_effect = [body_response(f"<script>{state}</script>")]
    result = await parser.parse(*parser.search_url("https://m.toutiao.com/w/12345/"))

    assert result.text == "Post"
    assert result.author and result.author.name == "Ada"
    assert len(result.img_contents) == 1
    http.request.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("available", [True, False])
async def test_toutiao_reads_optional_public_comments(
    make_parser, http, body_response, downloader, available
):
    parser = make_parser(ToutiaoParser)
    parser.cfg.rules.max_comments = 2
    article_id = "1234567890123456789"
    url = f"https://www.toutiao.com/article/{article_id}/"
    avatar_url = "https://p3-sign.toutiaoimg.com/avatar.png?x-signature=a%2Fb%3D"
    state = quote(
        json.dumps({"articleInfo": {"gid": article_id, "content": "Article body"}})
    )
    http.get.side_effect = [body_response(f"<script>{state}</script>")]
    payload = {
        "err_no": 0,
        "total_number": 12,
        "data": [
            {"ad": {}},
            {
                "comment": {
                    "text": " First comment ",
                    "user_name": "Ada",
                    "create_time": 1700000000,
                    "digg_count": 5,
                    "reply_count": 2,
                    "user_profile_image_url": avatar_url,
                }
            },
            {
                "comment": {
                    "text": "Second comment",
                    "user_profile_image_url": "https://example.invalid/avatar.png",
                }
            },
            {"comment": {"text": "Third comment"}},
        ],
    }
    http.request.side_effect = [
        body_response(json.dumps(payload) if available else "<html>Unavailable</html>")
    ]

    result = await parser.parse(*parser.search_url(url))

    assert result.text == "Article body"
    http.request.assert_called_once()
    assert http.request.call_args.args == (
        "GET",
        "https://www.toutiao.com/article/v2/tab_comments/",
    )
    params = http.request.call_args.kwargs["params"]
    assert params["group_id"] == params["item_id"] == article_id
    assert params["offset"] == 0
    assert params["count"] == 2
    if available:
        assert result.comment_count == 12
        comment, second_comment = result.comments
        assert (comment.author, comment.text) == ("Ada", "First comment")
        assert (comment.timestamp, comment.like_count, comment.reply_count) == (
            1700000000,
            5,
            2,
        )
        assert comment.avatar is downloader.download.return_value
        downloader.download.assert_called_once_with(avatar_url, default_suffix=".jpg")
        assert (second_comment.text, second_comment.avatar) == ("Second comment", None)
    else:
        assert result.comments == []
        assert result.comment_count is None


@pytest.mark.asyncio
@pytest.mark.parametrize("catalog_available", [True, False])
async def test_toutiao_restores_inline_comment_stickers(
    make_parser, http, body_response, response, downloader, catalog_available
):
    parser = make_parser(ToutiaoParser)
    parser.cfg.rules.max_comments = 1
    state = quote(json.dumps({"articleInfo": {"gid": "12345", "content": "Body"}}))
    text = "前缀[捂脸]中间[未知标记][捂脸]"
    comments = {"err_no": 0, "data": [{"comment": {"text": text}}]}
    catalog = {"emoji_mapping": [{"value": "[捂脸]", "code": 19}]}
    http.get.side_effect = [body_response(f"<script>{state}</script>")]
    http.request.side_effect = [
        body_response(json.dumps(comments)),
        body_response(json.dumps(catalog))
        if catalog_available
        else response(status=503),
    ]

    result = await parser.parse(
        *parser.search_url("https://m.toutiao.com/article/12345/")
    )

    (comment,) = result.comments
    assert comment.text == text
    assert http.request.call_count == 2
    if catalog_available:
        prefix, first, middle, second = comment.body
        assert isinstance(prefix, TextContent) and prefix.text == "前缀"
        assert isinstance(middle, TextContent) and middle.text == "中间[未知标记]"
        assert isinstance(first, StickerContent) and isinstance(second, StickerContent)
        assert first.fallback_text == second.fallback_text == "[捂脸]"
        assert first.source is second.source
        downloader.download.assert_called_once_with(
            "https://lf-tt-sourcecdn-tos.bytegecko.com/obj/byte-gurd-source/1381/"
            "gecko/resource/ugc_emoji/emoticon/emoji_19@3x.png",
            default_suffix=".png",
        )
    else:
        assert comment.body == ()
        downloader.download.assert_not_called()


@pytest.mark.asyncio
async def test_gitlab_nested_project_excludes_confidential_work_items(
    make_parser, http, body_response
):
    parser = make_parser(GitLabParser)
    url = "https://gitlab.com/namespace/subgroup/project"
    project = {
        "id": 42,
        "path_with_namespace": "namespace/subgroup/project",
        "visibility": "public",
        "web_url": url,
    }
    issue_url = f"{url}/-/work_items/1"
    issue = {
        "project_id": 42,
        "iid": 1,
        "confidential": True,
        "issue_type": "issue",
        "web_url": issue_url,
        "title": "Issue",
    }
    http.get.side_effect = [
        body_response(json.dumps(project)),
        body_response(json.dumps(issue)),
        body_response(json.dumps(project)),
        body_response(json.dumps({**issue, "confidential": False})),
    ]
    with pytest.raises(ContentUnavailableError):
        await parser.parse(*parser.search_url(issue_url))
    result = await parser.parse(*parser.search_url(issue_url))

    assert result.url == issue_url
    assert result.title == "namespace/subgroup/project #1 · Issue"
    assert (
        http.get.call_args_list[0].args[0].endswith("/namespace%2Fsubgroup%2Fproject")
    )


@pytest.mark.asyncio
async def test_gitee_ignores_issue_from_another_repository(
    make_parser, http, body_response
):
    parser = make_parser(GiteeParser)
    url = "https://gitee.com/team/repo"
    issue_url = f"{url}/issues/IAB123"
    repo = {
        "id": 42,
        "full_name": "team/repo",
        "public": True,
        "private": False,
        "html_url": f"{url}.git",
    }
    issue = {
        "number": "IAB123",
        "repository": {"id": 99},
        "html_url": issue_url,
        "title": "Issue",
    }
    http.get.side_effect = [
        body_response(json.dumps(repo)),
        body_response(json.dumps(issue)),
    ]
    with pytest.raises(ContentUnavailableError):
        await parser.parse(*parser.search_url(issue_url))


@pytest.mark.asyncio
async def test_tieba_uses_config_cookie_and_preserves_first_post(
    make_parser, http, body_response
):
    parser = make_parser(TiebaParser, cookies="BDUSS=fixture; TIEBA_NEW_PC=1")
    url = "https://tieba.baidu.com/p/12345"
    http.get.side_effect = [
        body_response(
            """<h3 class="core_title_txt">Thread</h3>
            <div class="l_post" data-field='{"author":{"user_name":"Ada"}}'>
              <div class="d_post_content">Before<img data-original="//imgsrc.baidu.com/a.jpg">
              After<video src="https://video.bdstatic.com/b.mp4"></video></div>
            </div><div class="l_post"><div class="d_post_content">Reply</div></div>"""
        )
    ]
    result = await parser.parse(*parser.search_url(url))

    assert parser.login_flow and parser.check_login
    assert result.title == "Thread"
    assert result.author and result.author.name == "Ada"
    assert [type(item) for item in result.contents] == [
        TextContent,
        ImageContent,
        TextContent,
        VideoContent,
    ]
    assert result.text == "Before\nAfter"
    assert (
        http.get.call_args.kwargs["headers"]["Cookie"]
        == "BDUSS=fixture; TIEBA_NEW_PC=0"
    )


@pytest.mark.asyncio
async def test_public_wechat_article_preserves_inline_order(
    make_parser, http, body_response, downloader, tmp_path
):
    parser = make_parser(WeChatArticleParser)
    url = "https://mp.weixin.qq.com/s/fixture_article"
    image_bytes = b"\x89PNG\r\n\x1a\nimage data"
    image_path = tmp_path / "cover.png"
    image_path.write_bytes(image_bytes)
    load_image = AsyncMock(return_value=image_path)
    downloader.download.side_effect = lambda url, **_: MediaSource.from_url(
        url, load_image
    )
    http.get.side_effect = [
        body_response(
            """<h1 id="activity-name">Article</h1><span id="js_name">Publisher</span>
            <div id="js_content"><p>Paragraph</p><img data-src="https://mmbiz.qpic.cn/cover">
            <p>Continuation</p><img data-src="https://example.invalid/private"></div>""",
        ),
    ]
    result = await parser.parse(*parser.search_url(url))

    http.get.assert_called_once()
    assert http.get.call_args.args == (url,)
    assert http.get.call_args.kwargs["allow_redirects"] is False
    headers = http.get.call_args.kwargs["headers"]
    assert headers["Referer"] == url
    assert "Chrome/131.0.0.0" in headers["User-Agent"]
    assert headers["Accept"].startswith("text/html,")
    assert headers["Accept-Language"].startswith("zh-CN,")
    assert "Cookie" not in headers
    assert result.title == "Article"
    assert result.author and result.author.name == "Publisher"
    assert result.timestamp is None
    assert [type(item) for item in result.contents] == [
        TextContent,
        ImageContent,
        TextContent,
    ]
    assert result.text == "Paragraph\nContinuation"
    (image,) = result.img_contents
    assert image.url == "https://mmbiz.qpic.cn/cover"
    assert image.path is None
    assert download_calls(downloader, ".jpg") == [
        call(image.url, headers={"Referer": url}, default_suffix=".jpg")
    ]
    load_image.assert_not_awaited()
    assert (await image.get_path()).read_bytes() == image_bytes


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("quality", "max_size", "expected_height"),
    [
        (None, 10_000, 606),
        ("480", 10_000, 480),
        ("1080", 10_000, 1080),
        ("1080", 5_000, 606),
        ("270", 10_000, None),
    ],
)
async def test_wechat_article_selects_video_within_configured_limits(
    make_parser, http, body_response, downloader, quality, max_size, expected_height
):
    settings = {} if quality is None else {"video_quality": quality}
    parser = make_parser(WeChatArticleParser, **settings)
    parser.cfg.max_size = max_size
    downloader.download.side_effect = lambda url, **_: MediaSource.from_url(
        url, AsyncMock()
    )
    http.get.side_effect = [
        body_response(
            r"""
            <h1 id="activity-name">Article</h1>
            <div id="js_content">
                <p>Before</p><iframe data-mpvid="wxv_example"></iframe><p>After</p>
            </div>
            <script>
            window.cgiDataNew = {
                video_page_infos: [{
                    video_id: 'wxv_example',
                    mp_video_trans_info: [
                        { width: '854' * 1, height: 480, filesize: 2300, duration: 10,
                          url: 'http://mpvideo.qpic.cn/480.mp4?a=1\x26amp;b=2' },
                        { width: 1920, height: 1080, filesize: 7500, duration: 10,
                          url: 'http://mpvideo.qpic.cn/1080.mp4?a=1\x26amp;b=2' },
                        { width: 1080, height: 606, filesize: 5000, duration: 10,
                          url: 'http://mpvideo.qpic.cn/606.mp4?a=1\x26amp;b=2' },
                        { width: 480, height: 270, filesize: 800, duration: 10,
                          url: 'https://mpvideo.qpic.cn.example.invalid/270.mp4' },
                    ],
                }],
            };
            </script>
            """
        )
    ]
    url = "https://mp.weixin.qq.com/s/fixture_article"
    result = await parser.parse(*parser.search_url(url))
    assert "Before" in result.text and "After" in result.text
    (group,) = result.send_groups
    assert group.contents[1:] == result.contents
    if expected_height is None:
        assert not result.video_contents
        return
    assert [type(item) for item in result.contents] == [
        TextContent,
        VideoContent,
        TextContent,
    ]
    (video,) = result.video_contents
    assert video.dimensions and video.dimensions[1] == expected_height
    assert video.duration == 10
    assert video.url == f"https://mpvideo.qpic.cn/{expected_height}.mp4?a=1&b=2"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("show_cover", "meta_cover", "script_cover", "expected_cover"),
    [
        (True, "//mmbiz.qpic.cn/og", "https://mmbiz.qpic.cn/js", "og"),
        (True, "https://example.invalid/cover", "https://mmbiz.qpic.cn/js", "js"),
        (True, "https://example.invalid/cover", "", None),
        (True, "https://mmbiz.qpic.cn/inline", "", None),
        (False, "https://mmbiz.qpic.cn/og", "", None),
    ],
)
async def test_wechat_article_cover_and_publish_time(
    make_parser,
    http,
    body_response,
    downloader,
    show_cover,
    meta_cover,
    script_cover,
    expected_cover,
):
    parser = make_parser(WeChatArticleParser, show_cover=show_cover)
    downloader.download.side_effect = lambda url, **_: MediaSource.from_url(
        url, AsyncMock()
    )
    url = "https://mp.weixin.qq.com/s/fixture_article"
    http.get.side_effect = [
        body_response(
            f"""
            <meta property="og:title" content="Article">
            <meta property="og:image" content="{meta_cover}">
            <script>var msg_cdn_url = '{script_cover}'; var ct = "1700000000";</script>
            <div id="js_content"><p>Before</p><img data-src="https://mmbiz.qpic.cn/inline">
            <p>After</p></div>""",
        )
    ]
    result = await parser.parse(*parser.search_url(url))
    expected_urls = ["https://mmbiz.qpic.cn/inline"]
    if expected_cover:
        expected_urls.insert(0, f"https://mmbiz.qpic.cn/{expected_cover}")
    assert [image.url for image in result.img_contents] == expected_urls
    assert result.timestamp == 1700000000
    assert result.text == "Before\nAfter"
    (group,) = result.send_groups
    header = group.contents[0]
    assert isinstance(header, TextContent)
    assert header.text == "Article\n发布时间：2023-11-14 22:13:20"
    assert group.contents[1:] == result.contents
    http.get.assert_called_once()


@pytest.mark.asyncio
async def test_wechat_picture_post_reads_caption_and_gallery_in_order(
    make_parser, http, body_response, downloader
):
    parser = make_parser(WeChatArticleParser)
    downloader.download.side_effect = lambda url, **_: MediaSource.from_url(
        url, AsyncMock()
    )
    http.get.side_effect = [
        body_response(
            r"""
            <meta property="og:title" content="Gallery">
            <meta property="og:image" content="https://mmbiz.qpic.cn/preview">
            <body class="page_share_common page_share_img">
            <div id="img_list"></div><div id="js_base_container"></div>
            <div id="js_content"></div>
            <script>
            window.cgiDataNew = {
                nick_name: 'Publisher',
                content_noencode: 'First line\nIt\'s sunny &amp; warm. };',
                create_timestamp: '1700000000' * 1,
                picture_page_info_list: [
                    {
                        cdn_url: 'https://mmbiz.qpic.cn/first?x=1&amp;y=2',
                        width: '1320' * 1,
                        share_cover: {cdn_url: 'https://mmbiz.qpic.cn/thumbnail'},
                    },
                    {cdn_url: 'https://example.invalid/external'},
                    {cdn_url: '//mmbiz.qpic.cn/second'},
                ],
            };
            window.picture_page_info_list = window.cgiDataNew.picture_page_info_list;
            </script>
            </body>
            """
        ),
    ]
    url = CASES["wechat_article"]["picture_post"].url
    result = await parser.parse(*parser.search_url(url))

    assert result.title == "Gallery"
    assert result.author and result.author.name == "Publisher"
    assert result.timestamp == 1700000000
    assert result.text == "First line\nIt's sunny & warm. };"
    assert [image.url for image in result.img_contents] == [
        "https://mmbiz.qpic.cn/first?x=1&y=2",
        "https://mmbiz.qpic.cn/second",
    ]
    group = result.send_groups[0]
    assert group.contents[1:] == result.contents
    assert [type(item) for item in result.contents] == [
        ImageContent,
        ImageContent,
        TextContent,
    ]


@pytest.mark.asyncio
async def test_fanqie_share_resolves_book_metadata(
    make_parser, http, response, body_response
):
    parser = make_parser(FanqieParser)
    share_url = "https://changdunovel.com/t/example"
    book_url = "https://fanqienovel.com/page/12345"
    http.get.side_effect = [
        response(status=302, headers={"Location": book_url}),
        body_response(
            """<meta property="og:title" content="Book"><meta name="author" content="Lin">
            <meta property="og:description" content="Synopsis">
            <meta property="og:image" content="https://p1.byteimg.com/cover.jpg">"""
        ),
    ]
    result = await parser.parse(*parser.search_url(share_url))

    assert result.url == book_url
    assert result.title == "Book"
    assert result.author and result.author.name == "Lin"
    assert result.text == "Synopsis"
    assert len(result.img_contents) == 1


@pytest.mark.asyncio
async def test_fanqie_book_previews_public_details_and_chapter_links(
    make_parser, http, body_response, downloader
):
    parser = make_parser(FanqieParser)
    book_url = "https://fanqienovel.com/page/12345"
    state = {
        "page": {
            "bookId": "12345",
            "bookName": "Book",
            "author": "Lin",
            "avatarUri": "https://p3-reading.fqnovelpic.com/avatar.jpg",
            "abstract": "Synopsis",
            "creationStatus": 0,
            "categoryV2": json.dumps([{"Name": "History"}, {"Name": "Adventure"}]),
            "wordNumber": 120000,
            "chapterTotal": "42",
            "chapterListWithVolume": [[{"itemId": "10001", "title": "Opening"}]],
            "lastChapterItemId": "10042",
            "lastChapterTitle": "Ending",
        }
    }
    http.get.side_effect = [
        body_response(f"<script>window.__INITIAL_STATE__={json.dumps(state)}</script>")
    ]

    result = await parser.parse(*parser.search_url(book_url))

    assert result.title == "Book"
    assert result.author and result.author.avatar
    downloader.download.assert_called_once_with(
        "https://p3-reading.fqnovelpic.com/avatar.jpg", default_suffix=".jpg"
    )
    assert result.text == "已完结 · History / Adventure · 120,000 字 · 42 章\nSynopsis"
    assert result.contents == [
        LinkContent("https://fanqienovel.com/reader/10001", "开始阅读"),
        LinkContent("https://fanqienovel.com/reader/10042", "最新章节：Ending"),
    ]
    assert result.text in result.send_groups[0].contents[0].text


@pytest.mark.asyncio
async def test_fanqie_reader_preview_uses_only_matching_chapter_metadata(
    make_parser, http, body_response
):
    parser = make_parser(FanqieParser, cookies="session=fixture")
    chapter_url = "https://fanqienovel.com/reader/10001"
    chapter = {
        "itemId": "10001",
        "bookId": "12345",
        "title": "Opening",
        "bookName": "Book",
        "author": "Lin",
        "chapterWordNumber": "2000",
        "firstPassTime": "1768059102",
        "content": "Chapter body",
    }
    state = {"reader": {"chapterData": chapter}}
    http.get.side_effect = [
        body_response(f"<script>window.__INITIAL_STATE__={json.dumps(state)}</script>")
    ]
    result = await parser.parse(*parser.search_url(f"({chapter_url}?from=share)"))
    assert result.url == chapter_url
    assert result.title == "Opening"
    assert result.text == "《Book》 · 2,000 字"
    assert result.timestamp == 1768059102
    assert result.contents == [
        LinkContent("https://fanqienovel.com/page/12345", "作品主页")
    ]
    assert "Cookie" not in http.get.call_args.kwargs["headers"]

    chapter["itemId"] = "10002"
    http.get.side_effect = [
        body_response(f"<script>window.__INITIAL_STATE__={json.dumps(state)}</script>")
    ]
    with pytest.raises(ContentUnavailableError):
        await parser.parse(*parser.search_url(chapter_url))


@pytest.mark.asyncio
async def test_github_only_accepts_repository_homepage(
    make_parser, http, body_response
):
    parser = make_parser(GitHubParser)
    url = "https://github.com/example/project"
    with pytest.raises(ParseException):
        parser.search_url(f"{url}/issues/1")
    http.get.side_effect = [
        body_response(
            '<meta property="og:image" content="https://opengraph.githubassets.com/code/example/project">'
        )
    ]
    result = await parser.parse(*parser.search_url(url))
    assert result.title == "example/project"
    assert len(result.img_contents) == 1
    (group,) = result.send_groups
    assert group.contents == result.img_contents
    assert group.render_card is False


@pytest.mark.asyncio
async def test_public_page_rejects_untrusted_redirect(make_parser, http, response):
    parser = make_parser(WeChatArticleParser)
    http.get.side_effect = [
        response(
            status=302, headers={"Location": "https://example.invalid/s/elsewhere"}
        )
    ]
    with pytest.raises(ContentUnavailableError):
        await parser.parse(*parser.search_url("https://mp.weixin.qq.com/s/original"))
    http.get.assert_called_once()


@pytest.mark.asyncio
async def test_wechat_article_reports_verification_redirect(
    make_parser, http, response
):
    parser = make_parser(WeChatArticleParser)
    http.get.side_effect = [
        response(status=302, headers={"Location": "/mp/wappoc_appmsgcaptcha?fixture=1"})
    ]
    with pytest.raises(VerificationRequiredError):
        await parser.parse(*parser.search_url("https://mp.weixin.qq.com/s/original"))
    http.get.assert_called_once()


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
    result = await service.parse_message(card.url, "test-session", channel_card=card)
    assert result and result.title == ("Full title" if with_id else "Preview")
    if with_id:
        assert result.text == "Full body"
        assert result.img_contents and result.video_contents
        assert http.post.call_args.kwargs["json"]["feedId"] == "B_public123"
    else:
        assert len(result.img_contents) == 1
        http.post.assert_not_called()
    assert await service.parse_message(card.url, "test-session") is None


@pytest.mark.asyncio
async def test_bilibili_episode_returns_introduction(make_parser, http, response):
    parser = make_parser(
        BilibiliParser, video_quality="_720P", video_codec_list=["AVC"]
    )
    url = "https://www.bilibili.com/bangumi/play/ep812"
    http.get.side_effect = [
        response(
            {
                "code": 0,
                "result": {
                    "season_title": "Season",
                    "evaluate": "Synopsis",
                    "episodes": [{"id": 812, "long_title": "Episode"}],
                },
            }
        )
    ]
    result = await parser.parse(*parser.search_url(url))
    assert result.title == "Season"
    assert "Episode" in result.text
    assert not result.video_contents
    assert http.get.call_args.kwargs["params"] == {"ep_id": "812"}


@pytest.mark.asyncio
async def test_douyin_live_falls_back_to_public_page(
    make_parser, http, response, body_response
):
    parser = make_parser(DouyinParser)
    payload = json.dumps(
        [
            1,
            "7:"
            + json.dumps(
                {
                    "data": {
                        "room": {
                            "title": "Live room",
                            "status": 2,
                            "owner": {"nickname": "Host"},
                        }
                    }
                }
            ),
        ]
    )
    http.get.side_effect = [
        response({}),
        body_response(f"<script>self.__rsc_f.push({payload})</script>"),
    ]
    result = await parser.parse(*parser.search_url("https://live.douyin.com/98765"))
    assert result.title == "Live room"
    assert result.author and result.author.name == "Host"
    assert not result.video_contents

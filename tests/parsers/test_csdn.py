"""Exercise CSDN article parsing and search."""

import json
from urllib.parse import parse_qs, urlsplit

import pytest

from data.plugins.astrbot_plugin_parser.core.exception import (
    ParseException,
)
from data.plugins.astrbot_plugin_parser.core.models import (
    CodeBlockContent,
    ImageContent,
    TableContent,
    TextContent,
)
from data.plugins.astrbot_plugin_parser.core.parsers import CSDNParser
from data.plugins.astrbot_plugin_parser.tests.parsers.cases import CASES


@pytest.mark.asyncio
async def test_keep_code_and_inline_image_order(make_parser, http, body_response):
    parser = make_parser(CSDNParser)
    url = "https://blog.csdn.net/ada/article/details/12345"
    http.get.side_effect = [
        body_response(
            '<h1 id="articleContentId">Article</h1><div id="content_views">'
            '<pre>  code\n    indented</pre><img src="//i-blog.csdnimg.cn/p.png">'
            "<p>After</p></div><aside>Unrelated</aside>"
        )
    ]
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
async def test_preserve_table_columns_and_order(make_parser, http, body_response):
    parser = make_parser(CSDNParser)
    http.get.side_effect = [
        body_response(
            '<h1 id="articleContentId">Article</h1><div id="content_views">'
            "<p>Before</p><table><thead><tr><th>Option</th><th>Notes</th></tr></thead>"
            "<tbody><tr><td>A | B</td><td><strong>x</strong>&lt;y<br>Next</td></tr>"
            "<tr><td>Default</td><td></td></tr></tbody></table>"
            "<pre>sample()</pre><p>After</p></div>"
        )
    ]
    result = await parser.parse(*parser.search_url(CASES["csdn"]["code"].url))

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

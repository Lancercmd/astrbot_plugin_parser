"""Exercise CNBlogs article parsing."""

from unittest.mock import call

import pytest

from data.plugins.astrbot_plugin_parser.core.models import (
    CodeBlockContent,
    ImageContent,
    MathContent,
    TableContent,
    TextContent,
)
from data.plugins.astrbot_plugin_parser.core.parsers import CNBlogsParser
from data.plugins.astrbot_plugin_parser.tests.parsers.cases import CASES


@pytest.mark.asyncio
async def test_keep_code_and_inline_image_order(make_parser, http, body_response):
    parser = make_parser(CNBlogsParser)
    url = "https://www.cnblogs.com/ada/p/12345.html"
    http.get.side_effect = [
        body_response(
            '<h1 id="cb_post_title_url">Article</h1><div id="cnblogs_post_body">'
            '<pre>  code\n    indented</pre><img src="//img2024.cnblogs.com/p.png">'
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
async def test_preserve_table_columns_and_order(make_parser, http, body_response):
    parser = make_parser(CNBlogsParser)
    http.get.side_effect = [
        body_response(
            '<h1 id="cb_post_title_url">Article</h1><div id="cnblogs_post_body">'
            "<p>Before</p><table><thead><tr><th>Option</th><th>Notes</th></tr></thead>"
            "<tbody><tr><td>A | B</td><td><strong>x</strong>&lt;y<br>Next</td></tr>"
            "<tr><td>Default</td><td></td></tr></tbody></table>"
            "<pre>sample()</pre><p>After</p></div>"
        )
    ]
    result = await parser.parse(*parser.search_url(CASES["cnblogs"]["video"].url))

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

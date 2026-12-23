"""Exercise CNBlogs article parsing."""

from unittest.mock import call

import pytest
from bs4 import BeautifulSoup

from data.plugins.astrbot_plugin_parser.core.models import (
    ImageContent,
    MarkdownContent,
)
from data.plugins.astrbot_plugin_parser.core.parsers import CNBlogsParser
from data.plugins.astrbot_plugin_parser.core.web_controller import WebItem
from data.plugins.astrbot_plugin_parser.tests.parsers.cases import (
    CASES,
    body_text,
)


@pytest.mark.asyncio
async def test_keep_code_and_inline_image_order(make_parser, http, body_response):
    parser = make_parser(CNBlogsParser)
    url = "https://www.cnblogs.com/ada/p/12345.html"
    http.get.side_effect = [
        body_response(
            '<h1 id="cb_post_title_url">Article</h1><div id="cnblogs_post_body">'
            '<pre>  code\n    indented\n```\nmore code</pre><img src="//img2024.cnblogs.com/p.png">'
            '<p><a href="https://example.com/reference)?mode=full&amp;copy;">'
            "After</a></p></div><aside>Unrelated</aside>"
        )
    ]
    result = await parser.parse(*parser.search_url(url))

    assert result.title == "Article"
    assert body_text(result) == (
        "````\n  code\n    indented\n```\nmore code\n````\n"
        "[After](<https://example.com/reference)?mode=full&amp;copy;>)"
    )
    assert [type(item) for item in result.contents] == [
        MarkdownContent,
        ImageContent,
        MarkdownContent,
    ]
    preview = WebItem.from_content(result.contents[-1]).to_payload()
    link = BeautifulSoup(preview["html"], "html.parser").find("a")
    assert link is not None
    assert link["href"] == "https://example.com/reference)?mode=full&copy;"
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

    (body,) = result.contents
    assert isinstance(body, MarkdownContent)
    assert body.text == (
        "Before\n\n| Option | Notes |\n| --- | --- |\n"
        r"| A \| B | **x**\<y Next |"
        "\n| Default |  |\n\n"
        "```\nsample()\n```\n\nAfter"
    )


@pytest.mark.asyncio
async def test_cnblogs_keeps_heading_levels_and_bold_in_preview(
    make_parser, http, body_response
):
    parser = make_parser(CNBlogsParser)
    http.get.side_effect = [
        body_response(
            '<h1 id="cb_post_title_url">Article</h1><div id="cnblogs_post_body">'
            '<h2 id="intro">Optimizers</h2><h3>1. Momentum</h3>'
            "<p>Use <strong>moving <span>averages</span></strong> and"
            "<b> gradient accumulation </b>where needed.</p>"
            "</div>"
        )
    ]
    result = await parser.parse(*parser.search_url(CASES["cnblogs"]["formula"].url))

    (body,) = result.contents
    assert isinstance(body, MarkdownContent)
    payload = WebItem.from_content(body).to_payload()
    preview = BeautifulSoup(payload["html"], "html.parser")
    assert [(tag.name, tag.get_text()) for tag in preview.find_all(["h2", "h3"])] == [
        ("h2", "Optimizers"),
        ("h3", "1. Momentum"),
    ]
    assert [tag.get_text() for tag in preview.find_all("strong")] == [
        "moving averages",
        "gradient accumulation",
    ]
    assert (
        preview.p.get_text()
        == "Use moving averages and gradient accumulation where needed."
    )


@pytest.mark.asyncio
async def test_cnblogs_preserves_formula_modes_and_code_language(
    make_parser, http, body_response
):
    parser = make_parser(CNBlogsParser)
    http.get.side_effect = [
        body_response(
            '<h1 id="cb_post_title_url">Article</h1><div id="cnblogs_post_body">'
            r'<p>Before <span class="math inline">\(z_i\)</span> after.</p>'
            "<p>New paragraph.</p>"
            '<div class="math display">'
            r"\[L = -\sum_{i=1}^{K} y_i \log \hat{y}_i"
            "\n" + r"\]" + "</div>"
            '<pre><code class="language-python">if a &lt; b:<br>    print(a)\n</code></pre>'
            "</div>"
        )
    ]
    url = CASES["cnblogs"]["formula"].url
    result = await parser.parse(*parser.search_url(url))

    (body,) = result.contents
    assert isinstance(body, MarkdownContent)
    assert body.text == (
        r"Before ` \(z_i\) ` after."
        "\n\nNew paragraph.\n\n"
        r"    \[L = -\sum_{i=1}^{K} y_i \log \hat{y}_i"
        "\n"
        r"    \]"
        "\n\n```python\nif a < b:\n    print(a)\n```"
    )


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
    assert webm.source.format is mp4.source.format is None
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

    assert body_text(result) == "Body"
    assert result.author and result.author.name == "Ada"
    if feed_available:
        assert result.author.avatar is downloader.download.return_value
        downloader.download.assert_called_once_with(
            avatar, default_suffix=".jpg", headers={"Referer": result.url}
        )
    else:
        assert result.author.avatar is None
        downloader.download.assert_not_called()

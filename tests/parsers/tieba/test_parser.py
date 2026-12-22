"""Exercise Tieba parser behavior."""

import pytest

from data.plugins.astrbot_plugin_parser.core.models import (
    ImageContent,
    MarkdownContent,
    VideoContent,
)
from data.plugins.astrbot_plugin_parser.core.parsers import TiebaParser
from data.plugins.astrbot_plugin_parser.tests.parsers.cases import body_text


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
              After<video src="https://video.bdstatic.com/b.mp4"></video>
              <video><source src="https://video.bdstatic.com/c.mp4">
              <source src="https://video.bdstatic.com/c.m3u8"></video></div>
            </div><div class="l_post"><div class="d_post_content">Reply</div></div>"""
        )
    ]
    result = await parser.parse(*parser.search_url(url))

    assert parser.login_flow and parser.check_login
    assert result.title == "Thread"
    assert result.author and result.author.name == "Ada"
    assert [type(item) for item in result.contents] == [
        MarkdownContent,
        ImageContent,
        MarkdownContent,
        VideoContent,
        VideoContent,
    ]
    assert result.source_id == "12345"
    assert body_text(result) == "Before\nAfter"
    assert [comment.text for comment in result.comments] == ["Reply"]
    assert http.get.call_args.kwargs["params"] == {"see_lz": "1", "pn": "1"}
    assert (
        http.get.call_args.kwargs["headers"]["Cookie"]
        == "BDUSS=fixture; TIEBA_NEW_PC=0"
    )

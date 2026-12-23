"""Exercise V2EX parser behavior."""

import json

import pytest

from data.plugins.astrbot_plugin_parser.core.models import MarkdownContent, TextContent
from data.plugins.astrbot_plugin_parser.core.parsers import (
    V2EXParser,
)
from data.plugins.astrbot_plugin_parser.tests.parsers.cases import body_text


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
    assert isinstance(result.contents[0], TextContent)
    assert body_text(result) == "<x>\ntext"


@pytest.mark.asyncio
async def test_v2ex_preserves_rendered_quote(make_parser, http, body_response):
    parser = make_parser(V2EXParser)
    http.get.side_effect = [
        body_response(
            json.dumps(
                [
                    {
                        "id": 12345,
                        "title": "Topic",
                        "content": "Plain fallback",
                        "content_rendered": (
                            "<blockquote>Quote</blockquote>"
                            '<p><a href="/t/67890">Reply</a></p>'
                        ),
                    }
                ]
            )
        )
    ]
    result = await parser.parse(*parser.search_url("https://www.v2ex.com/t/12345"))

    (body,) = result.contents
    assert isinstance(body, MarkdownContent)
    assert body.text == "> Quote\n\n[Reply](https://www.v2ex.com/t/67890)"

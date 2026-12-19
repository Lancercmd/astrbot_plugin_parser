"""Exercise V2EX parser behavior."""

import json

import pytest

from data.plugins.astrbot_plugin_parser.core.parsers import (
    V2EXParser,
)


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

"""Exercise Douyin parser behavior."""

import json

import pytest

from data.plugins.astrbot_plugin_parser.core.parsers import (
    DouyinParser,
)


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

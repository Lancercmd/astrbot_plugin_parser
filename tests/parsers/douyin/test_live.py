"""Exercise Douyin parser behavior."""

import json

import pytest

from data.plugins.astrbot_plugin_parser.core.models import LiveRoomContent, VideoContent
from data.plugins.astrbot_plugin_parser.core.parsers import (
    DouyinParser,
)
from data.plugins.astrbot_plugin_parser.tests.parsers.cases import contents_of_type


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("count", "expected_count", "expected_label"),
    [(0, 0, ""), (None, None, "1.2万")],
)
async def test_douyin_live_falls_back_to_public_page(
    make_parser, http, response, body_response, count, expected_count, expected_label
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
                            "userCount": count,
                            "room_view_stats": {"display_value": "1.2万"},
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
    assert not contents_of_type(result, VideoContent)
    (preview,) = contents_of_type(result, LiveRoomContent)
    assert preview.status == "live"
    assert preview.viewer_count == expected_count
    assert preview.viewer_label == expected_label
    assert preview.cover is None

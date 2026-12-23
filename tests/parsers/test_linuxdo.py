"""Exercise Linux DO community posts."""

import json

import pytest

from data.plugins.astrbot_plugin_parser.core.exception import (
    LoginRequiredError,
    VerificationRequiredError,
)
from data.plugins.astrbot_plugin_parser.core.models import (
    ImageContent,
    MarkdownContent,
)
from data.plugins.astrbot_plugin_parser.core.parsers import LinuxDoParser
from data.plugins.astrbot_plugin_parser.tests.parsers.cases import CASES, body_text


@pytest.mark.asyncio
@pytest.mark.parametrize("limit", [0, 1])
async def test_linuxdo_selects_main_post_and_scopes_cookie(
    make_parser, http, body_response, downloader, limit
):
    parser = make_parser(LinuxDoParser, cookies="_t=test-session")
    parser.cfg.collection.max_comments = limit
    url = CASES["linuxdo"]["topic"].url
    topic_id = int(url.rsplit("/", 1)[-1])
    http.get.side_effect = [
        body_response(
            json.dumps(
                {
                    "id": topic_id,
                    "title": "Discourse topic",
                    "posts_count": 5,
                    "post_stream": {
                        "posts": [
                            {
                                "post_number": 2,
                                "cooked": '<p><a href="/guides/reply">Reply</a></p>',
                                "username": "Reader",
                            },
                            {
                                "post_number": 1,
                                "created_at": "2026-01-01T00:00:00Z",
                                "display_username": "Member",
                                "avatar_template": "/avatar/{size}.png",
                                "cooked": (
                                    '<p><a href="#reply">Main post</a></p>'
                                    '<pre><code class="language-python">'
                                    "    print(42)</code></pre>"
                                    '<img src="/uploads/image.jpg">'
                                ),
                            },
                            {"post_number": 3, "cooked": "<p>Another reply</p>"},
                        ]
                    },
                }
            )
        )
    ]

    result = await parser.parse(*parser.search_url(f"https://linux.do/t/{topic_id}/42"))

    assert result.url == url
    assert result.author and result.author.name == "Member"
    assert result.timestamp == 1767225600
    assert isinstance(result.contents[0], MarkdownContent)
    assert body_text(result) == (
        f"[Main post]({url}#reply)\n\n```python\n    print(42)\n```"
    )
    assert isinstance(result.contents[1], ImageContent)
    assert result.comment_count == 4
    assert [item.text for item in result.comments] == ["Reply", "Another reply"]
    assert result.comments[0].author == "Reader"
    http.get.assert_called_once()
    assert http.get.call_args.kwargs["headers"]["Cookie"] == "_t=test-session"
    assert http.get.call_args.kwargs["allow_redirects"] is False
    assert all(
        "Cookie" not in call.kwargs.get("headers", {})
        for call in downloader.download.call_args_list
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "headers", "error"),
    [
        (401, {}, LoginRequiredError),
        (403, {"cf-mitigated": "challenge"}, VerificationRequiredError),
    ],
)
async def test_linuxdo_reports_access_requirements(
    make_parser, http, response, status, headers, error
):
    parser = make_parser(LinuxDoParser)
    http.get.side_effect = [response(status=status, headers=headers)]

    with pytest.raises(error):
        await parser.parse(*parser.search_url(CASES["linuxdo"]["topic"].url))

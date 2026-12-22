"""Exercise Gitee parser behavior."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from data.plugins.astrbot_plugin_parser.core.exception import (
    ContentUnavailableError,
    ParseException,
)
from data.plugins.astrbot_plugin_parser.core.models import (
    Author,
    MarkdownContent,
    Platform,
    Post,
)
from data.plugins.astrbot_plugin_parser.core.parsers import GiteeParser


@pytest.mark.asyncio
async def test_gitee_preserves_markdown_for_issue_in_the_requested_repository(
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
        "stargazers_count": 12,
        "forks_count": 3,
    }
    issue = {
        "number": "IAB123",
        "repository": {"id": 99},
        "html_url": issue_url,
        "title": "Issue",
        "body": "> Steps\n\n- Open the project",
    }
    http.get.side_effect = [
        body_response(json.dumps(repo)),
        body_response(json.dumps(issue)),
        body_response(json.dumps(repo)),
        body_response(json.dumps({**issue, "repository": {"id": 42}})),
        body_response(json.dumps(repo)),
    ]
    with pytest.raises(ContentUnavailableError):
        await parser.parse(*parser.search_url(issue_url))

    result = await parser.parse(*parser.search_url(issue_url))
    assert result.favorite_count is None
    (body,) = result.contents
    assert isinstance(body, MarkdownContent) and body.text == issue["body"]
    project = await parser.parse(*parser.search_url(url))
    assert project.favorite_count == 12
    assert project.extra["info"] == "Fork 3"


@pytest.mark.asyncio
async def test_gitee_search_maps_widget_hits_and_uses_offset(
    make_parser, http, response
):
    parser = make_parser(GiteeParser)
    url = "https://gitee.com/y_project/RuoYi"
    http.get.side_effect = None
    http.get.return_value = response(
        {
            "hits": {
                "hits": [
                    {
                        "fields": {
                            "id": [3116848],
                            "url": [url],
                            "description": ["RuoYi"],
                            "count.star": [42],
                        }
                    },
                    {"fields": {"id": [42], "url": [f"{url}/issues/IABC"]}},
                ]
            }
        }
    )

    assert parser.supports_search
    assert await parser.search("  RuoYi  ", page=3, count=2) == [
        Post(
            Platform("gitee", "Gitee"),
            contents=None,
            source_id="3116848",
            title="y_project/RuoYi",
            url=url,
            summary="RuoYi",
            author=Author("y_project"),
            favorite_count=42,
        )
    ]
    assert http.get.call_args.args == (
        "https://so.gitee.com/v1/search/widget/wong1slagnlmzwvsu5ya",
    )
    assert http.get.call_args.kwargs["params"] == {"q": "RuoYi", "from": 4, "size": 2}


@pytest.mark.asyncio
async def test_gitee_search_retries_same_public_query_on_405(
    make_parser, http, response, monkeypatch
):
    parser = make_parser(GiteeParser)
    http.get.side_effect = None
    http.get.return_value = response(status=405)
    process = SimpleNamespace(
        returncode=0,
        communicate=AsyncMock(
            return_value=(
                b'{"hits":{"hits":[{"fields":{"id":[42],'
                b'"url":["https://gitee.com/example/project"]}}]}}',
                None,
            )
        ),
    )
    run_curl = AsyncMock(return_value=process)
    monkeypatch.setattr("asyncio.create_subprocess_exec", run_curl)

    results = await parser.search("RuoYi & demo", page=2, count=5)

    assert [item.title for item in results] == ["example/project"]
    args = run_curl.await_args.args
    assert args[-1] == (f"{http.get.call_args.args[0]}?q=RuoYi+%26+demo&from=5&size=5")


@pytest.mark.asyncio
async def test_git_search_rejects_unexpected_response(make_parser, http, response):
    parser = make_parser(GiteeParser)
    http.get.side_effect = None
    http.get.return_value = response({"hits": {"total": {"value": 0}}})

    with pytest.raises(ParseException, match="无效结果"):
        await parser.search("example")

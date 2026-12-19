"""Exercise Gitee parser behavior."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from data.plugins.astrbot_plugin_parser.core.exception import (
    ContentUnavailableError,
    ParseException,
)
from data.plugins.astrbot_plugin_parser.core.models import SearchResult
from data.plugins.astrbot_plugin_parser.core.parsers import GiteeParser


@pytest.mark.asyncio
async def test_gitee_ignores_issue_from_another_repository(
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
    }
    issue = {
        "number": "IAB123",
        "repository": {"id": 99},
        "html_url": issue_url,
        "title": "Issue",
    }
    http.get.side_effect = [
        body_response(json.dumps(repo)),
        body_response(json.dumps(issue)),
    ]
    with pytest.raises(ContentUnavailableError):
        await parser.parse(*parser.search_url(issue_url))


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
                        }
                    },
                    {"fields": {"id": [42], "url": [f"{url}/issues/IABC"]}},
                ]
            }
        }
    )

    assert parser.supports_search
    assert await parser.search("  RuoYi  ", page=3, count=2) == [
        SearchResult(
            platform="gitee",
            item_id="3116848",
            title="y_project/RuoYi",
            url=url,
            subtitle="RuoYi",
            author="y_project",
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

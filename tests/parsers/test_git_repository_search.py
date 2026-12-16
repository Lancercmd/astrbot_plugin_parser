"""Exercise the public Gitee and GitLab repository search response formats."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from data.plugins.astrbot_plugin_parser.core.exception import ParseException
from data.plugins.astrbot_plugin_parser.core.models import SearchResult
from data.plugins.astrbot_plugin_parser.core.parsers import GiteeParser, GitLabParser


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
async def test_gitlab_search_maps_nested_projects_and_sorts_by_stars(
    make_parser, http, response
):
    parser = make_parser(GitLabParser)
    url = "https://gitlab.com/gitlab-org/charts/gitlab-runner"
    http.get.side_effect = None
    http.get.return_value = response(
        [
            {"id": 42, "web_url": url, "description": None},
            {"id": 43, "web_url": f"{url}/-/issues/1"},
        ]
    )

    assert parser.supports_search
    assert await parser.search("gitlab-runner", page=2, count=2) == [
        SearchResult(
            platform="gitlab",
            item_id="42",
            title="gitlab-org/charts/gitlab-runner",
            url=url,
            author="gitlab-org/charts",
        )
    ]
    assert http.get.call_args.args == ("https://gitlab.com/api/v4/projects",)
    assert http.get.call_args.kwargs["params"] == {
        "search": "gitlab-runner",
        "visibility": "public",
        "simple": "true",
        "order_by": "star_count",
        "sort": "desc",
        "page": 2,
        "per_page": 2,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("parser_type", [GiteeParser, GitLabParser])
async def test_git_search_rejects_unexpected_response(
    make_parser, http, response, parser_type
):
    parser = make_parser(parser_type)
    http.get.side_effect = None
    http.get.return_value = response({"hits": {"total": {"value": 0}}})

    with pytest.raises(ParseException, match="无效结果"):
        await parser.search("example")

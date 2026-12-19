"""Exercise GitLab parser behavior."""

import json

import pytest

from data.plugins.astrbot_plugin_parser.core.exception import (
    ContentUnavailableError,
    ParseException,
)
from data.plugins.astrbot_plugin_parser.core.models import SearchResult
from data.plugins.astrbot_plugin_parser.core.parsers import GitLabParser


@pytest.mark.asyncio
async def test_gitlab_nested_project_excludes_confidential_work_items(
    make_parser, http, body_response
):
    parser = make_parser(GitLabParser)
    url = "https://gitlab.com/namespace/subgroup/project"
    project = {
        "id": 42,
        "path_with_namespace": "namespace/subgroup/project",
        "visibility": "public",
        "web_url": url,
    }
    issue_url = f"{url}/-/work_items/1"
    issue = {
        "project_id": 42,
        "iid": 1,
        "confidential": True,
        "issue_type": "issue",
        "web_url": issue_url,
        "title": "Issue",
    }
    http.get.side_effect = [
        body_response(json.dumps(project)),
        body_response(json.dumps(issue)),
        body_response(json.dumps(project)),
        body_response(json.dumps({**issue, "confidential": False})),
    ]
    with pytest.raises(ContentUnavailableError):
        await parser.parse(*parser.search_url(issue_url))
    result = await parser.parse(*parser.search_url(issue_url))

    assert result.url == issue_url
    assert result.title == "namespace/subgroup/project #1 · Issue"
    assert (
        http.get.call_args_list[0].args[0].endswith("/namespace%2Fsubgroup%2Fproject")
    )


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
async def test_git_search_rejects_unexpected_response(make_parser, http, response):
    parser = make_parser(GitLabParser)
    http.get.side_effect = None
    http.get.return_value = response({"hits": {"total": {"value": 0}}})

    with pytest.raises(ParseException, match="无效结果"):
        await parser.search("example")

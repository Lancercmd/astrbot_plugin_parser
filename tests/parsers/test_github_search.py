"""Test anonymous GitHub repository search with offline API responses."""

import pytest

from data.plugins.astrbot_plugin_parser.core.exception import ParseException
from data.plugins.astrbot_plugin_parser.core.models import SearchResult
from data.plugins.astrbot_plugin_parser.core.parsers import GitHubParser


@pytest.mark.asyncio
async def test_github_search_returns_parseable_repositories(
    make_parser, http, response
):
    parser = make_parser(GitHubParser)
    url = "https://github.com/example/project"
    http.get.side_effect = None
    http.get.return_value = response(
        {
            "items": [
                {"id": 42, "html_url": url, "description": "Example repository"},
                {"id": 43, "html_url": f"{url}.wiki", "description": None},
                {"id": 44, "html_url": f"{url}/issues/1"},
            ]
        }
    )

    assert parser.supports_search
    assert await parser.search("  example language:python  ", page=2, count=3) == [
        SearchResult(
            "github",
            "42",
            "example/project",
            url,
            "Example repository",
            author="example",
        ),
        SearchResult(
            "github", "43", "example/project.wiki", f"{url}.wiki", author="example"
        ),
    ]
    args, kwargs = http.get.call_args
    assert args == ("https://api.github.com/search/repositories",)
    assert kwargs["params"] == {
        "q": "example language:python",
        "page": 2,
        "per_page": 3,
    }
    assert {"authorization", "cookie"}.isdisjoint(
        header.lower() for header in kwargs["headers"]
    )


@pytest.mark.asyncio
async def test_github_search_rejects_missing_items(make_parser, http, response):
    parser = make_parser(GitHubParser)
    http.get.side_effect = None
    http.get.return_value = response({"total_count": 0})

    with pytest.raises(ParseException, match="无效结果"):
        await parser.search("example")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "headers"), [(403, {"X-RateLimit-Remaining": "0"}), (429, {})]
)
async def test_github_search_reports_rate_limit(
    make_parser, http, response, status, headers
):
    parser = make_parser(GitHubParser)
    http.get.side_effect = None
    http.get.return_value = response(status=status, headers=headers)

    with pytest.raises(ParseException, match="请求过于频繁"):
        await parser.search("example")

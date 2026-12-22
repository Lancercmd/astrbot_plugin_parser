"""Exercise GitHub repository parsing and search."""

from unittest.mock import AsyncMock, Mock

import pytest

from astrbot.core.message.components import Image
from data.plugins.astrbot_plugin_parser.core.exception import ParseException
from data.plugins.astrbot_plugin_parser.core.models import (
    ImageContent,
    MediaSource,
    Post,
)
from data.plugins.astrbot_plugin_parser.core.parsers import GitHubParser
from data.plugins.astrbot_plugin_parser.core.renderer import PostCardRenderer
from data.plugins.astrbot_plugin_parser.core.sender import MessageSender
from data.plugins.astrbot_plugin_parser.core.service import ParserService
from data.plugins.astrbot_plugin_parser.tests.parsers.cases import contents_of_type


@pytest.mark.asyncio
async def test_github_search_returns_parseable_repositories(
    make_parser, http, response, downloader
):
    parser = make_parser(GitHubParser)
    url = "https://github.com/example/project"
    avatar = "https://avatars.githubusercontent.com/u/42?v=4"
    http.get.side_effect = None
    http.get.return_value = response(
        {
            "items": [
                {
                    "id": 42,
                    "html_url": url,
                    "description": "Example repository",
                    "stargazers_count": 12,
                    "owner": {"avatar_url": avatar},
                },
                {
                    "id": 43,
                    "html_url": f"{url}.wiki",
                    "description": None,
                    "owner": {"avatar_url": "https://example.invalid/avatar.jpg"},
                },
                {"id": 44, "html_url": f"{url}/issues/1"},
            ]
        }
    )

    assert parser.supports_search
    assert await parser.search("  example language:python  ", page=2, count=3) == [
        Post(
            parser.platform,
            contents=None,
            source_id="42",
            title="example/project",
            url=url,
        ),
        Post(
            parser.platform,
            contents=None,
            source_id="43",
            title="example/project.wiki",
            url=f"{url}.wiki",
        ),
    ]
    downloader.download.assert_not_called()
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
async def test_selected_repository_sends_the_original_preview(
    make_parser, http, response, body_response, downloader, monkeypatch, tmp_path
):
    parser = make_parser(GitHubParser)
    url = "https://github.com/example/project"
    http.get.side_effect = [
        response(
            {
                "items": [
                    {
                        "id": 42,
                        "html_url": url,
                        "description": "Repository",
                        "stargazers_count": 12,
                    }
                ]
            }
        ),
        body_response(
            '<meta property="og:image" content="https://opengraph.githubassets.com/code/example/project">'
        ),
    ]
    path = tmp_path / "preview.jpg"
    path.write_bytes(b"image")
    downloader.download.return_value = MediaSource.from_path(path)
    service = ParserService(parser.cfg)
    monkeypatch.setattr(
        service, "get_parser", lambda name: parser if name == "github" else None
    )
    renderer = PostCardRenderer(parser.cfg, service)
    render_card = AsyncMock(return_value=None)
    monkeypatch.setattr(renderer, "render_card", render_card)
    sender = MessageSender(parser.cfg, service, renderer)
    event = Mock(send=AsyncMock(), chain_result=lambda segments: segments)

    [candidate] = await parser.search("project")
    assert await sender.send_post(event, await service.parse_search_result(candidate))

    render_card.assert_not_awaited()
    event.send.assert_awaited_once()
    (image,) = event.send.await_args.args[0]
    assert isinstance(image, Image) and image.file == path.as_uri()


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


@pytest.mark.asyncio
async def test_github_only_accepts_repository_homepage(
    make_parser, http, body_response
):
    parser = make_parser(GitHubParser)
    url = "https://github.com/example/project"
    with pytest.raises(ParseException):
        parser.search_url(f"{url}/issues/1")
    http.get.side_effect = [
        body_response(
            '<meta property="og:image" content="https://opengraph.githubassets.com/code/example/project">'
        )
    ]
    result = await parser.parse(*parser.search_url(url))
    assert result.title == "example/project"
    assert len(contents_of_type(result, ImageContent)) == 1

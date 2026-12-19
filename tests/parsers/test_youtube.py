"""Test YouTube media selection."""

import pytest

from data.plugins.astrbot_plugin_parser.core.downloaders.ytdlp import YtDlpVideoInfo
from data.plugins.astrbot_plugin_parser.core.parsers.youtube import YouTubeParser
from data.plugins.astrbot_plugin_parser.tests.parsers.cases import CASES, download_calls


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("duration", "width", "height", "dimensions"),
    [
        pytest.param(35, 1280, 720, (1280, 720), id="video"),
        pytest.param(35, 1280, None, None, id="missing-height"),
        pytest.param(35, 0, 720, None, id="zero-width"),
        pytest.param(61, 1280, 720, None, id="cover-only"),
    ],
)
async def test_video_uses_cover_only_when_over_duration_limit(
    duration,
    width,
    height,
    dimensions,
    make_parser,
    http,
    response,
    downloader,
    ytdlp_downloader,
):
    parser = make_parser(YouTubeParser)
    cover = "https://cdn.example/cover.jpg"
    direct_url = "https://cdn.example/video.mp4"
    ytdlp_downloader.extract_info.return_value = YtDlpVideoInfo(
        title="Sample video",
        channel="Sample channel",
        uploader="alice",
        duration=duration,
        timestamp=1700000000,
        thumbnail=cover,
        description="",
        channel_id="UCsample",
        width=width,
        height=height,
        url=direct_url,
        size=123456,
    )
    http.post.side_effect = [
        response(
            {
                "metadata": {
                    "channelMetadataRenderer": {
                        "title": "Alice",
                        "description": "Channel description",
                        "avatar": {"thumbnails": []},
                    }
                }
            }
        )
    ]
    url = CASES["youtube"]["video"].url

    result = await parser.parse(*parser.search_url(url))

    assert result.title == "Sample video"
    assert result.author and result.author.name == "Alice"
    assert result.timestamp == 1700000000
    assert http.post.call_args.kwargs["json"]["browseId"] == "UCsample"
    assert download_calls(downloader, ".jpg")[-1].args == (cover,)
    if duration <= 60:
        (video,) = result.video_contents
        assert video.duration == duration
        assert video.dimensions == dimensions
        assert video.title == "Sample video"
        assert video.url == direct_url
        assert video.size == 123456
        assert video.format == "mp4"
        ytdlp_downloader.download.assert_called_once()
    else:
        assert len(result.img_contents) == 1
        assert not result.video_contents
        ytdlp_downloader.download.assert_not_called()

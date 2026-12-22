"""Test MeTube limits and video assembly."""

from unittest.mock import AsyncMock, Mock
from urllib.parse import parse_qs, urlsplit

import pytest

from data.plugins.astrbot_plugin_parser.core.exception import (
    DurationLimitException,
    SizeLimitException,
)
from data.plugins.astrbot_plugin_parser.core.models import MediaSource, VideoContent
from data.plugins.astrbot_plugin_parser.core.parsers.metube import MetubeParser
from data.plugins.astrbot_plugin_parser.tests.parsers.cases import (
    CASES,
    contents_of_type,
)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("duration", "max_size", "quality", "error"),
    [
        (35, 8000, "720", None),
        (35, 3000, "480", None),
        (61, 8000, None, DurationLimitException),
        (35, 1000, None, SizeLimitException),
    ],
)
async def test_youtube_link_retains_video_and_checks_limits_when_loading(
    duration, max_size, quality, error, make_parser, monkeypatch, tmp_path
):
    parser = make_parser(
        MetubeParser,
        metube_url="http://127.0.0.1:8081",
        wait_timeout=600,
        delete_after_fetch=True,
        video_quality="720",
        video_format="mp4",
        video_codec="h264",
    )
    parser.cfg.max_size = max_size
    thumbnail = "https://i.ytimg.com/example.jpg"
    metadata = AsyncMock(
        return_value={
            "title": "Sample video",
            "like_count": 35,
            "channel": "Alice",
            "duration": duration,
            "description": "Original description",
            "timestamp": 1700000000,
            "thumbnail": thumbnail,
            "formats": [
                {
                    "height": height,
                    "ext": "mp4",
                    "acodec": "aac",
                    "vcodec": "avc1",
                    "filesize": size,
                }
                for height, size in [(720, 5000), (480, 2500), (240, 1500)]
            ],
        }
    )
    destination = tmp_path / "metube.mp4"
    destination.write_bytes(b"video")
    load = AsyncMock(return_value=destination)
    download = Mock(return_value=MediaSource(load))
    monkeypatch.setattr(parser, "_extract_video_meta", metadata)
    monkeypatch.setattr(parser.metube, "download", download)
    url = CASES["metube"]["video"].url

    result = await parser.parse(*parser.search_url(url))

    metadata.assert_awaited_once_with(url)
    assert result.title == "Sample video"
    assert result.like_count == 35
    assert result.author and result.author.name == "Alice"
    assert (result.url, result.timestamp, result.duration) == (
        url,
        1700000000,
        duration,
    )
    (video,) = contents_of_type(result, VideoContent)
    assert video.duration == duration and video.description == "Original description"
    assert video.cover is not None
    parser.downloader.download.assert_called_once_with(thumbnail, default_suffix=".jpg")
    download.assert_not_called()
    if error is not None:
        with pytest.raises(error):
            await video.source.get_path()
        download.assert_not_called()
        load.assert_not_awaited()
        return

    assert await video.source.get_path() == destination
    parts = urlsplit(url)
    video_id = parse_qs(parts.query).get("v", [parts.path.rsplit("/", 1)[-1]])[0]
    download.assert_called_once_with(
        url,
        video_id=video_id,
        canonical_url=f"https://www.youtube.com/watch?v={video_id}",
        file_name=f"{video_id}.mp4",
        quality=quality,
        codec="h264",
        format="mp4",
    )
    load.assert_awaited_once_with()

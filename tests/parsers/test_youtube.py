"""Test YouTube media selection."""

from unittest.mock import AsyncMock

import pytest

from data.plugins.astrbot_plugin_parser.core.downloaders import AiohttpDownloader
from data.plugins.astrbot_plugin_parser.core.downloaders.ytdlp import (
    YtDlpDownloader,
    YtDlpVideoInfo,
)
from data.plugins.astrbot_plugin_parser.core.exception import DurationLimitException
from data.plugins.astrbot_plugin_parser.core.models import (
    ImageContent,
    VideoChapter,
    VideoContent,
)
from data.plugins.astrbot_plugin_parser.core.parsers.youtube import YouTubeParser
from data.plugins.astrbot_plugin_parser.core.public_api import serialize_post
from data.plugins.astrbot_plugin_parser.tests.parsers.cases import (
    CASES,
    contents_of_type,
    download_calls,
)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("duration", "width", "height", "dimensions"),
    [
        pytest.param(35, 1280, 720, (1280, 720), id="video"),
        pytest.param(35, 1280, None, None, id="missing-height"),
        pytest.param(35, 0, 720, None, id="zero-width"),
        pytest.param(61, 1280, 720, (1280, 720), id="over-download-limit"),
    ],
)
async def test_video_metadata_is_preserved_regardless_of_download_limit(
    duration,
    width,
    height,
    dimensions,
    make_parser,
    monkeypatch,
    http,
    response,
    downloader,
    ytdlp_downloader,
):
    parser = make_parser(YouTubeParser)
    cover = "https://cdn.example/cover.jpg"
    direct_url = "https://cdn.example/video.mp4"
    manual = "https://www.youtube.com/api/timedtext?lang=en&fmt=vtt"
    automatic = "https://www.youtube.com/api/timedtext?lang=en&fmt=srt"
    fetch_subtitle = AsyncMock()

    async def write_subtitle(url, path, **kwargs):
        await fetch_subtitle(url)
        path.write_text("WEBVTT\n", encoding="utf-8")
        return "text/vtt"

    parser.subtitle_downloader = AiohttpDownloader(parser.cfg)
    monkeypatch.setattr(parser.subtitle_downloader, "_download_once", write_subtitle)
    ytdlp_downloader.extract_info.return_value = YtDlpVideoInfo(
        title="Sample video",
        channel="Sample channel",
        uploader="alice",
        duration=duration,
        timestamp=1700000000,
        thumbnail=cover,
        description="Original description",
        channel_id="UCsample",
        width=width,
        height=height,
        url=direct_url,
        size=123456,
        like_count=26,
        view_count=2000,
        tags=("Nature", "Travel"),
        chapters=(VideoChapter("Intro", 0, 12),),
        subtitles={
            "en": [
                {"url": manual, "ext": "vtt", "name": "English"},
                {"url": "https://untrusted.invalid/subtitle.vtt", "ext": "vtt"},
            ]
        },
        automatic_captions={"en": [{"url": automatic, "ext": "srt"}]},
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
    if duration > parser.cfg.max_duration:
        real_downloader = YtDlpDownloader(parser.cfg)
        monkeypatch.setattr(
            real_downloader, "extract_info", ytdlp_downloader.extract_info
        )
        monkeypatch.setattr(parser.ytdlp, "download", real_downloader.download)

    result = await parser.parse(*parser.search_url(url))

    assert result.title == "Sample video"
    assert result.author and result.author.name == "Alice"
    assert result.author.source_id == "UCsample"
    assert result.author.profile_url == "https://www.youtube.com/channel/UCsample"
    assert result.timestamp == 1700000000
    assert result.duration == duration
    assert result.like_count == 26
    assert result.view_count == 2000
    assert result.tags == ("Nature", "Travel")
    assert http.post.call_args.kwargs["json"]["browseId"] == "UCsample"
    assert download_calls(downloader, ".jpg")[-1].args == (cover,)
    (video,) = contents_of_type(result, VideoContent)
    assert not contents_of_type(result, ImageContent)
    assert video.duration == duration
    assert video.dimensions == dimensions
    assert video.title == "Sample video"
    assert video.description == "Original description"
    assert video.cover is downloader.download.return_value
    assert video.source.url == direct_url
    assert video.source.size_bytes is None
    assert video.source.format is None
    assets = {}
    (payload,) = serialize_post(result, assets)["contents"]
    assert payload["chapters"] == [{"title": "Intro", "start": 0, "end": 12}]
    assert payload["subtitle_tracks"] == [
        {
            "language": "en",
            "format": "vtt",
            "url": manual,
            "automatic": False,
            "name": "English",
        },
        {
            "language": "en",
            "format": "srt",
            "url": automatic,
            "automatic": True,
            "name": "",
        },
    ]
    assert all(track.source not in assets for track in video.subtitle_tracks)
    fetch_subtitle.assert_not_awaited()
    assert (
        await video.subtitle_tracks[0].source.get_path()
    ).read_bytes().splitlines() == [b"WEBVTT"]
    fetch_subtitle.assert_awaited_once_with(manual)
    ytdlp_downloader.extract_info.assert_awaited_once()
    if duration > parser.cfg.max_duration:
        with pytest.raises(DurationLimitException):
            await video.source.get_path()
    else:
        ytdlp_downloader.download.assert_called_once()

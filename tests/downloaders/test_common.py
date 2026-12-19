"""Exercise the shared HTTP download behavior across transports."""

import asyncio

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from data.plugins.astrbot_plugin_parser.core.downloaders import (
    AiohttpDownloader,
    CurlCffiDownloader,
    HttpxDownloader,
)
from data.plugins.astrbot_plugin_parser.core.exception import SizeLimitException


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "downloader_type", [AiohttpDownloader, CurlCffiDownloader, HttpxDownloader]
)
@pytest.mark.parametrize("outcome", ["fits", "oversized", "missing"])
async def test_oversized_response_falls_back_to_next_url(
    downloader_type, outcome, tmp_path, make_parser_config
):
    requested = []

    async def respond(request):
        requested.append(request.path)
        if outcome == "missing" and request.path == "/primary":
            return web.Response(status=404)
        body = (
            b"fits"
            if request.path == "/backup" and outcome != "oversized"
            else b"oversized"
        )
        return web.Response(body=body)

    app = web.Application()
    app.router.add_get("/{candidate}", respond)
    config = make_parser_config("bilibili")
    config.max_size = 4
    config.network.download_retry_times = 1
    downloader = downloader_type(config)

    async with TestServer(app) as server:
        try:
            media = downloader.download(
                str(server.make_url("/primary")),
                file_name="media.mp4",
                backup_urls=(str(server.make_url("/backup")),),
            )
            if outcome != "oversized":
                path = await media.get_path()
                assert path.read_bytes() == b"fits"
                assert list(tmp_path.iterdir()) == [path]
            else:
                with pytest.raises(SizeLimitException):
                    await media.get_path()
                assert not list(tmp_path.iterdir())
            assert requested == ["/primary", "/backup"]
        finally:
            await downloader.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "downloader_type", [AiohttpDownloader, CurlCffiDownloader, HttpxDownloader]
)
@pytest.mark.parametrize(
    ("resource", "body", "content_type", "default_suffix", "expected_suffix"),
    [
        pytest.param(
            "cover.image",
            b"\x89PNG\r\n\x1a\nimage data",
            "image/jpeg",
            ".jpg",
            ".png",
            id="image",
        ),
        pytest.param(
            "sound",
            b"RIFF\x20\x00\x00\x00WAVE",
            "audio/mpeg",
            ".mp3",
            ".wav",
            id="audio",
        ),
        pytest.param(
            "clip",
            b"\x00\x00\x00\x18ftypisom",
            "video/mp4",
            ".m4a",
            ".mp4",
            id="video-mime",
        ),
        pytest.param(
            "record.bin",
            b"\x00\x00\x00\x18ftypisom",
            "audio/mp4",
            ".mp4",
            ".m4a",
            id="audio-mime",
        ),
        pytest.param(
            "report", b"%PDF-1.7", "application/octet-stream", "", ".pdf", id="pdf"
        ),
        pytest.param(
            "archive", b"PK\x03\x04", "application/zip", "", ".zip", id="archive"
        ),
        pytest.param(
            "signed.mp4", b"opaque data", "image/png", ".jpg", ".mp4", id="url"
        ),
        pytest.param(
            "unknown.blob",
            b"opaque data",
            "application/octet-stream",
            ".dat",
            ".dat",
            id="default",
        ),
        pytest.param(
            "unknown.blob",
            b"opaque data",
            "application/octet-stream",
            "",
            "",
            id="no-suffix",
        ),
    ],
)
async def test_suffix_resolution_and_cache_reuse(
    tmp_path,
    make_parser_config,
    downloader_type,
    resource,
    body,
    content_type,
    default_suffix,
    expected_suffix,
):
    requests = 0

    async def respond(_request):
        nonlocal requests
        requests += 1
        return web.Response(body=body, content_type=content_type)

    app = web.Application()
    app.router.add_get(f"/{resource}", respond)
    runner = web.AppRunner(app)
    await runner.setup()
    config = make_parser_config("fanqie")
    downloader = downloader_type(config)
    other_downloader = AiohttpDownloader(config)
    try:
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        port = runner.addresses[0][1]
        url = f"http://127.0.0.1:{port}/{resource}"
        first = downloader.download(url, default_suffix=default_suffix)
        second = other_downloader.download(url, default_suffix=default_suffix)
        assert first.url == second.url == url
        assert first.path is second.path is None
        assert requests == 0
        assert not list(tmp_path.iterdir())

        first_path, second_path = await asyncio.gather(
            first.get_path(), second.get_path()
        )
        assert first_path == second_path
        assert first_path.suffix == expected_suffix
        assert first_path.read_bytes() == body
        assert list(tmp_path.iterdir()) == [first_path]
        assert requests == 1

        raw_path = await downloader.download(url, file_name="explicit.bin")
        assert raw_path.name == "explicit.bin"
        assert raw_path.read_bytes() == body
    finally:
        await downloader.close()
        await other_downloader.close()
        await runner.cleanup()

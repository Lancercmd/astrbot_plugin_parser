"""Exercise the HTTPX media downloader."""

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from data.plugins.astrbot_plugin_parser.core.downloaders import HttpxDownloader
from data.plugins.astrbot_plugin_parser.core.exception import DownloadException


@pytest.mark.asyncio
async def test_httpx_invalid_url_falls_back_to_backup(make_parser_config):
    async def respond(request):
        return web.Response(body=b"media")

    app = web.Application()
    app.router.add_get("/backup.mp4", respond)
    downloader = HttpxDownloader(make_parser_config("bilibili"))
    invalid_url = "https://media.example.invalid:bad/video.mp4"

    async with TestServer(app) as server:
        try:
            media = downloader.download(
                invalid_url, backup_urls=(str(server.make_url("/backup.mp4")),)
            )
            assert (await media.get_path()).read_bytes() == b"media"

            with pytest.raises(DownloadException):
                await downloader.download(invalid_url, file_name="failed.mp4")
        finally:
            await downloader.close()

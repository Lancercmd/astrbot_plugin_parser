"""Exercise the curl_cffi media downloader."""

import gzip

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from data.plugins.astrbot_plugin_parser.core.downloaders import CurlCffiDownloader
from data.plugins.astrbot_plugin_parser.core.exception import SizeLimitException


@pytest.mark.asyncio
async def test_size_limit_applies_to_decoded_response(make_parser_config, tmp_path):
    config = make_parser_config("zhihu")
    config.max_size = 128
    body = b"media data" * 100
    compressed = gzip.compress(body)
    assert len(compressed) < config.max_size < len(body)

    async def respond(_request):
        return web.Response(body=compressed, headers={"Content-Encoding": "gzip"})

    app = web.Application()
    app.router.add_get("/media", respond)
    downloader = CurlCffiDownloader(config)
    async with TestServer(app) as server:
        try:
            source = downloader.download(str(server.make_url("/media")))
            with pytest.raises(SizeLimitException):
                await source.get_path()
            assert not list(tmp_path.iterdir())
        finally:
            await downloader.close()

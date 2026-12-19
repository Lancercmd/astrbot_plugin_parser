"""Exercise Zhihu QR login."""

import httpx
import pytest

from data.plugins.astrbot_plugin_parser.core.login.base import (
    LoginPollState,
)
from data.plugins.astrbot_plugin_parser.core.parsers.zhihu import ZhihuParser
from data.plugins.astrbot_plugin_parser.core.parsers.zhihu.login import (
    ZhihuLoginProvider,
)


def test_parser_exposes_qr_login(make_parser):
    parser = make_parser(ZhihuParser)
    assert parser.login_flow is not None


def bootstrap_response(
    request: httpx.Request,
    *,
    browser_id: str = "official-browser-id",
) -> httpx.Response | None:
    """Imitate Zhihu issuing a browser identifier."""
    if request.method != "GET" or request.url.path != "/signin":
        return None
    return httpx.Response(
        200,
        request=request,
        headers={"x-du-bid": browser_id},
        text="<html>signin</html>",
    )


@pytest.mark.asyncio
async def test_zhihu_qr_login_creates_challenge_from_trusted_url(make_parser_config):
    requested_paths = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested_paths.append(request.url.path)
        bootstrap = bootstrap_response(request)
        if bootstrap is not None:
            return bootstrap
        assert request.method == "POST"
        assert request.url.path == "/api/v3/account/api/login/qrcode"
        assert request.headers["x-du-bid"] == "official-browser-id"
        return httpx.Response(
            200,
            request=request,
            json={
                "token": "one-time-token",
                "link": "https://www.zhihu.com/account/scan/login",
                "expiresAt": 180,
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = ZhihuLoginProvider(make_parser_config("zhihu"), client=client)
        challenge = await provider.create_qr_challenge()

    assert challenge.session_key == "one-time-token"
    assert challenge.image_bytes.startswith(b"\x89PNG")
    assert challenge.expires_in_seconds == 180
    assert requested_paths == [
        "/signin",
        "/api/v3/account/api/login/qrcode",
    ]


@pytest.mark.asyncio
async def test_zhihu_qr_login_uses_configured_browser_identifier(make_parser_config):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["x-du-bid"] == "browser-id"
        assert "Cookie" not in request.headers
        if request.method == "GET":
            return httpx.Response(200, json={"status": 1})
        return httpx.Response(
            200,
            json={
                "token": "qr-token",
                "link": "https://www.zhihu.com/account/scan/login",
            },
        )

    config = make_parser_config("zhihu", cookies="x-du-bid=browser-id; z_c0=old")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = ZhihuLoginProvider(config, client=client)
        challenge = await provider.create_qr_challenge()
        assert (
            await provider.poll_qr_status(challenge.session_key)
        ).state == LoginPollState.SCANNED


@pytest.mark.asyncio
async def test_zhihu_qr_login_collects_only_expected_domain_cookies(make_parser_config):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/one-time-token/scan_info")
        return httpx.Response(
            200,
            request=request,
            headers=[
                (
                    "Set-Cookie",
                    "z_c0=session-secret; Domain=.zhihu.com; Path=/",
                ),
                (
                    "Set-Cookie",
                    "d_c0=device-secret; Domain=.zhihu.com; Path=/",
                ),
                (
                    "Set-Cookie",
                    "_xsrf=not-needed; Domain=.zhihu.com; Path=/",
                ),
            ],
            json={"accessToken": "must-not-save"},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        client.cookies.set("z_c0", "foreign-secret", domain="example.com")
        client.cookies.set("foreign", "must-not-save", domain="example.com")
        provider = ZhihuLoginProvider(make_parser_config("zhihu"), client=client)
        result = await provider.poll_qr_status("one-time-token")

    assert result.state == LoginPollState.SUCCESS
    assert result.cookie_header == "z_c0=session-secret; d_c0=device-secret"
    assert "_xsrf" not in result.cookie_header
    assert "foreign" not in result.cookie_header
    assert "must-not-save" not in result.cookie_header

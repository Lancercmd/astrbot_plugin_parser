"""Exercise Douyin QR login."""

import httpx
import pytest

from data.plugins.astrbot_plugin_parser.core.login.base import (
    LoginPollState,
    PlatformLoginError,
)
from data.plugins.astrbot_plugin_parser.core.parsers.douyin import DouyinParser
from data.plugins.astrbot_plugin_parser.core.parsers.douyin.login import (
    DouyinLoginProvider,
)


def test_parser_exposes_qr_login(make_parser):
    parser = make_parser(DouyinParser)
    assert parser.login_flow is not None


@pytest.mark.asyncio
async def test_douyin_qr_login_creates_challenge_from_trusted_image_url(
    make_parser_config,
):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "sso.douyin.com":
            assert request.url.params["need_logo"] == "true"
            assert request.url.params["device_platform"] == "web_app"
            assert request.headers["Origin"] == "https://www.douyin.com"
            assert "application/json" in request.headers["Accept"]
            assert "ttwid=configured-device" in request.headers["Cookie"]
            assert "sessionid" not in request.headers["Cookie"]
            return httpx.Response(
                200,
                request=request,
                json={
                    "data": {
                        "qrcode": "https://p3-passport.byteimg.com/login.jpg",
                        "token": "one-time-token",
                    }
                },
            )
        assert "Cookie" not in request.headers
        return httpx.Response(
            200,
            request=request,
            headers={"Content-Type": "image/jpeg"},
            content=b"\xff\xd8\xff\xd9",
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = DouyinLoginProvider(
            make_parser_config(
                "douyin", cookies="ttwid=configured-device; sessionid=must-not-reuse"
            ),
            client=client,
        )
        challenge = await provider.create_qr_challenge()

    assert challenge.session_key == "one-time-token"
    assert challenge.image_bytes == b"\xff\xd8\xff\xd9"
    assert challenge.expires_in_seconds == 180


@pytest.mark.asyncio
async def test_douyin_qr_login_collects_only_expected_domain_cookies(
    make_parser_config,
):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/check_qrconnect/":
            return httpx.Response(
                200,
                request=request,
                json={
                    "data": {
                        "status": "3",
                        "redirect_url": (
                            "https://sso.douyin.com/login/complete?ticket=hidden"
                        ),
                    }
                },
            )
        if request.url.host == "sso.douyin.com":
            return httpx.Response(
                302,
                request=request,
                headers=[
                    ("Location", "https://www.douyin.com/"),
                    (
                        "Set-Cookie",
                        "sessionid=session-secret; Domain=.douyin.com; Path=/",
                    ),
                    (
                        "Set-Cookie",
                        "ttwid=device-session; Domain=.douyin.com; Path=/",
                    ),
                    (
                        "Set-Cookie",
                        "not_needed=ignore-me; Domain=.douyin.com; Path=/",
                    ),
                ],
            )
        return httpx.Response(200, request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        client.cookies.set("foreign", "must-not-save", domain="example.com")
        provider = DouyinLoginProvider(make_parser_config("douyin"), client=client)
        result = await provider.poll_qr_status("one-time-token")

    assert result.state == LoginPollState.SUCCESS
    assert "sessionid=session-secret" in result.cookie_header
    assert "ttwid=device-session" in result.cookie_header
    assert "not_needed" not in result.cookie_header
    assert "foreign" not in result.cookie_header


@pytest.mark.asyncio
async def test_douyin_qr_login_rejects_untrusted_qr_url_without_leaking_token(
    make_parser_config,
):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            request=request,
            json={
                "data": {
                    "qrcode": "https://example.com/steal-login.jpg",
                    "token": "secret-one-time-token",
                }
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = DouyinLoginProvider(
            make_parser_config("douyin", cookies="ttwid=configured-device"),
            client=client,
        )
        with pytest.raises(PlatformLoginError, match="无效的二维码") as exc_info:
            await provider.create_qr_challenge()

    assert "secret-one-time-token" not in str(exc_info.value)
    assert "example.com" not in str(exc_info.value)

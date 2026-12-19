"""Exercise Weibo QR login."""

import json

import httpx
import pytest

from data.plugins.astrbot_plugin_parser.core.login.base import (
    LoginPollState,
)
from data.plugins.astrbot_plugin_parser.core.parsers.weibo import WeiBoParser
from data.plugins.astrbot_plugin_parser.core.parsers.weibo.login import (
    WeiboLoginProvider,
)


def test_parser_exposes_qr_login(make_parser):
    parser = make_parser(WeiBoParser)
    assert parser.login_flow is not None


def jsonp_response(request: httpx.Request, payload: dict) -> httpx.Response:
    callback = request.url.params["callback"]
    body = f"window.{callback} && {callback}({json.dumps(payload)});"
    return httpx.Response(
        200,
        request=request,
        text=body,
        headers={"Content-Type": "application/javascript"},
    )


@pytest.mark.asyncio
async def test_weibo_qr_login_completes_sso_and_keeps_only_minimal_cookie(
    make_parser_config,
):
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/sso/qrcode/image":
            return jsonp_response(
                request,
                {
                    "retcode": 20000000,
                    "data": {
                        "qrid": "one-time-qrid",
                        "image": "//v2.qr.weibo.cn/inf/gen?token=qr-secret",
                    },
                },
            )
        if request.url.host == "v2.qr.weibo.cn":
            assert "cookie" not in request.headers
            return httpx.Response(
                200,
                request=request,
                content=b"\x89PNG\r\n\x1a\nqr-image",
                headers={"Content-Type": "image/png"},
            )
        if request.url.path == "/sso/qrcode/check":
            assert request.url.params["qrid"] == "one-time-qrid"
            return jsonp_response(
                request,
                {
                    "retcode": 20000000,
                    "data": {"alt": "ALT%2Fone.time-secret=="},
                },
            )
        if request.url.path == "/sso/login.php":
            assert request.url.params["entry"] == "qrcodesso"
            assert request.url.params["alt"] == "ALT%2Fone.time-secret=="
            return jsonp_response(
                request,
                {
                    "retcode": "0",
                    "crossDomainUrlList": [
                        "https://passport.weibo.com/sso/crossdomain"
                        "?ticket=ticket-secret"
                    ],
                },
            )
        assert request.url.host == "passport.weibo.com"
        assert request.url.params["action"] == "login"
        return httpx.Response(
            200,
            request=request,
            headers=[
                (
                    "Set-Cookie",
                    "SUB=session-secret; Domain=.weibo.com; Path=/; Secure",
                ),
                (
                    "Set-Cookie",
                    "SUBP=profile-secret; Domain=.weibo.com; Path=/; Secure",
                ),
                (
                    "Set-Cookie",
                    "WBPSESS=page-secret; Domain=.weibo.com; Path=/; Secure",
                ),
            ],
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        client.cookies.set("SUB", "foreign-secret", domain="example.com")
        provider = WeiboLoginProvider(make_parser_config("weibo"), client=client)

        challenge = await provider.create_qr_challenge()
        result = await provider.poll_qr_status(challenge.session_key)

    assert challenge.session_key == "one-time-qrid"
    assert challenge.image_bytes.startswith(b"\x89PNG")
    assert result.state == LoginPollState.SUCCESS
    assert result.cookie_header == "SUB=session-secret"
    assert all(request.url.scheme == "https" for request in requests)

"""Exercise WeChat Channels QR login."""

import json

import httpx
import pytest

from data.plugins.astrbot_plugin_parser.core.login.base import (
    LoginPollState,
)
from data.plugins.astrbot_plugin_parser.core.parsers.shipinhao import ShipinhaoParser
from data.plugins.astrbot_plugin_parser.core.parsers.shipinhao.login import (
    YuanbaoLoginProvider,
)

QR_UUID = "021cBO5n3Vya000m"
QR_IMAGE = b"\x89PNG\r\n\x1a\nmock-png"


def test_parser_exposes_qr_login(make_parser):
    parser = make_parser(ShipinhaoParser)
    assert parser.login_flow is not None


def qr_page_response(request: httpx.Request) -> httpx.Response | None:
    if request.url.host != "open.weixin.qq.com":
        return None
    if request.url.path == "/connect/qrconnect":
        return httpx.Response(
            200,
            request=request,
            headers={"Content-Type": "text/html; charset=utf-8"},
            text=(
                '<html><img class="js_qrcode_img web_qrcode_img" '
                f'src="/connect/qrcode/{QR_UUID}"></html>'
            ),
        )
    if request.url.path == f"/connect/qrcode/{QR_UUID}":
        return httpx.Response(
            200,
            request=request,
            headers={"Content-Type": "image/png"},
            content=QR_IMAGE,
        )
    return None


def poll_response(request: httpx.Request, status: int, code: str = ""):
    return httpx.Response(
        200,
        request=request,
        headers={"Content-Type": "application/javascript"},
        content=(f"window.wx_errcode={status};window.wx_code='{code}';").encode(),
    )


@pytest.mark.asyncio
async def test_wechat_qr_login_exchanges_code_for_minimum_yuanbao_credentials(
    make_parser_config,
):
    requested_hosts = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested_hosts.append(request.url.host)
        response = qr_page_response(request)
        if response is not None:
            return response
        if request.url.host == "long.open.weixin.qq.com":
            assert "Cookie" not in request.headers
            return poll_response(request, 405, "wechat-auth-code")
        assert request.url.host == "yuanbao.tencent.com"
        assert request.url.path == "/api/joint/login"
        assert request.method == "POST"
        assert not request.url.query
        assert request.headers["Origin"] == "https://yuanbao.tencent.com"
        assert request.headers["X-Source"] == "web"
        assert json.loads(request.content) == {
            "type": "wx",
            "jsCode": "wechat-auth-code",
            "appid": "wx12b75947931a04ec",
            "apiFeature": "team",
        }
        return httpx.Response(
            200,
            request=request,
            json={
                "code": 0,
                "data": {
                    "userId": "user-secret",
                    "token": "token-secret",
                    "ignored": "must-not-save",
                },
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = YuanbaoLoginProvider(make_parser_config("shipinhao"), client=client)
        challenge = await provider.create_qr_challenge()
        result = await provider.poll_qr_status(challenge.session_key)

    assert requested_hosts == [
        "open.weixin.qq.com",
        "open.weixin.qq.com",
        "long.open.weixin.qq.com",
        "yuanbao.tencent.com",
    ]
    assert result.state == LoginPollState.SUCCESS
    assert result.cookie_header == "yb_user_id=user-secret; yb_token=token-secret"
    assert "ignored" not in result.cookie_header

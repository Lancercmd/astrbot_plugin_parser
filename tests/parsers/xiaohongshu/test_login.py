"""Exercise Xiaohongshu QR login."""

import httpx
import pytest

from data.plugins.astrbot_plugin_parser.core.login.base import (
    LoginPollState,
)
from data.plugins.astrbot_plugin_parser.core.parsers.xiaohongshu import (
    XiaohongshuParser,
)
from data.plugins.astrbot_plugin_parser.core.parsers.xiaohongshu.login import (
    XhshowRequestSigner,
    XiaohongshuLoginProvider,
)


def test_parser_exposes_qr_login(make_parser):
    parser = make_parser(XiaohongshuParser)
    assert parser.login_flow is not None


class FakeSigner:
    def __init__(self):
        self.calls = []

    def sign(self, method, uri, a1_value, payload):
        self.calls.append((method, uri, a1_value, dict(payload)))
        return {"X-S": "signed-value", "X-T": "1234567890"}


def set_a1_cookie(client: httpx.AsyncClient) -> None:
    client.cookies.set("a1", "official-anonymous-cookie", domain=".xiaohongshu.com")


def qr_create_response(**overrides) -> dict:
    data = {
        "url": "https://www.xiaohongshu.com/mobile/login/qr",
        "qr_id": "qr-id",
        "code": "one-time-code",
        "expire": 60,
        **overrides,
    }
    return {"code": 0, "data": data}


def test_redbook_xhshow_signer_uses_synchronized_timestamp(monkeypatch):
    monkeypatch.setattr(
        "data.plugins.astrbot_plugin_parser.core.parsers.xiaohongshu.login.time.time",
        lambda: 1_700_000_000.123,
    )

    headers = XhshowRequestSigner().sign(
        "POST",
        XiaohongshuLoginProvider.QR_CREATE_URI,
        "official-anonymous-cookie",
        {"qr_type": 1},
    )

    assert headers["X-S"].startswith("XYW_")
    assert headers["X-T"] == "1700000000123"


@pytest.mark.asyncio
async def test_redbook_qr_success_saves_only_whitelisted_platform_cookies(
    make_parser_config,
):
    responses = [
        httpx.Response(200, json=qr_create_response()),
        httpx.Response(
            200,
            headers=[
                (
                    "Set-Cookie",
                    "web_session=session-secret; Domain=.xiaohongshu.com; Path=/",
                ),
                (
                    "Set-Cookie",
                    "gid=must-not-save; Domain=.xiaohongshu.com; Path=/",
                ),
            ],
            json={"code": 0, "data": {"code_status": 2}},
        ),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        response = responses.pop(0)
        response.request = request
        return response

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        set_a1_cookie(client)
        client.cookies.set(
            "web_session",
            "foreign-secret",
            domain="example.com",
        )
        client.cookies.set("a1", "foreign-a1", domain="example.com")
        client.cookies.set(
            "web_session",
            "invalid;session",
            domain="invalid.xiaohongshu.com",
        )
        client.cookies.set(
            "a1",
            "invalid;a1",
            domain="invalid.xiaohongshu.com",
        )
        provider = XiaohongshuLoginProvider(
            make_parser_config("xiaohongshu"), client=client, signer=FakeSigner()
        )
        challenge = await provider.create_qr_challenge()

        result = await provider.poll_qr_status(challenge.session_key)

    assert result.state == LoginPollState.SUCCESS
    assert result.cookie_header == (
        "a1=official-anonymous-cookie; web_session=session-secret"
    )
    assert "gid" not in result.cookie_header
    assert "foreign-secret" not in result.cookie_header
    assert "foreign-a1" not in result.cookie_header
    assert "invalid" not in result.cookie_header

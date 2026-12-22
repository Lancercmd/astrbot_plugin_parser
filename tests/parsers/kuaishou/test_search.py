"""Test signed Kuaishou work search and selection."""

import json

import pytest

from data.plugins.astrbot_plugin_parser.core.exception import (
    LoginRequiredError,
    VerificationRequiredError,
)
from data.plugins.astrbot_plugin_parser.core.models import MediaSource
from data.plugins.astrbot_plugin_parser.core.parsers.kuaishou import (
    KuaiShouParser,
    sign,
)


def test_search_signer_matches_reference_vector(monkeypatch):
    times = iter((1790000000000000000, 1790000002468000000))
    monkeypatch.setattr(sign, "time_ns", lambda: next(times))
    monkeypatch.setattr(sign, "randbits", lambda bits: 0x123456789ABC)

    actual = sign.KuaishouSearchSigner().sign(
        b'{"keyword":"cats","page":"search","webPageArea":"","pcursor":""}'
    )

    assert actual == (
        "HUDR_sFnX-DtsGUFXsbDPT3TMP-sk0is6A6ZH7E4jlryNsQCuNZZRdSj1s8iIQL_CzYl1"
        "qEaCKXZ1Qul4A0B9srS50qlqmo1ekhckPk6DAhrslMP3hB67Z7lgc3p-2cIjWWAFDvwS"
        "RQLu6-_7QxYIzhKdDXvJ7k1ZiNdT-bUlhQif"
        "$HE_302fb7d2d07b172bbfdb7ac7e1032d4f697a7b7b7b7aa4e3d7c169f40a9e87d96177db7ae02d45a1002d45937b"
    )


@pytest.mark.asyncio
async def test_search_follows_cursor_and_returns_parseable_works(
    make_parser, http, response
):
    parser = make_parser(KuaiShouParser, cookies="userId=demo; kwfv1=issued")
    first_work = {"photo": {"id": "first", "caption": "First work"}}
    matching_work = {
        "photo": {
            "id": "3xburnkmj3auazc",
            "caption": "试吃",
            "coverUrl": "https://example.kwimgs.com/photo.jpg",
            "duration": 61500,
            "viewCount": "100",
        },
        "author": {"name": "Alice"},
    }
    http.post.side_effect = [
        response(
            {
                "result": 1,
                "feeds": [first_work],
                "pcursor": "1",
                "searchSessionId": "s1",
            }
        ),
        response(
            {
                "result": 1,
                "feeds": [
                    first_work,
                    matching_work,
                    {"photo": {"id": "extra", "caption": "Also returned"}},
                ],
                "pcursor": "no_more",
            }
        ),
    ]

    assert parser.supports_search
    result, extra = await parser.search("美食", page=2, count=1)

    assert (extra.source_id, extra.title) == ("extra", "Also returned")
    assert (result.title, result.author.name, result.duration, result.view_count) == (
        "试吃",
        "Alice",
        61,
        100,
    )
    assert parser.search_url(result.url)[1][0] == result.url
    assert isinstance(result.cover.source, MediaSource)
    initial, following = http.post.call_args_list
    assert json.loads(initial.kwargs["data"]) == {
        "keyword": "美食",
        "page": "search",
        "webPageArea": "",
        "pcursor": "",
    }
    assert json.loads(following.kwargs["data"]) == {
        "keyword": "美食",
        "pcursor": "1",
        "searchSessionId": "s1",
    }
    assert initial.kwargs["headers"]["Cookie"] == "userId=demo; kwfv1=issued"
    assert initial.kwargs["headers"]["kww"] == "issued"
    assert initial.kwargs["allow_redirects"] is False
    assert following.args[0].host == "www.kuaishou.com"
    assert following.args[0].query["caver"] == "2"
    assert "$HE_" in following.args[0].query["__NS_hxfalcon"]


@pytest.mark.asyncio
async def test_search_reports_missing_cookie_and_interactive_verification(
    make_parser, http, response
):
    parser = make_parser(KuaiShouParser)
    with pytest.raises(LoginRequiredError):
        await parser.search("美食")
    http.post.assert_not_called()

    parser.cfg.set_cookies("kuaishou", "userId=demo")
    http.post.side_effect = None
    http.post.return_value = response({"result": 400002})
    with pytest.raises(VerificationRequiredError):
        await parser.search("美食")
    assert http.post.call_count == 1

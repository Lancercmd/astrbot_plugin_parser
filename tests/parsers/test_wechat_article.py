"""Exercise WeChatArticle parser behavior."""

from unittest.mock import AsyncMock, call

import pytest

from data.plugins.astrbot_plugin_parser.core.exception import (
    ContentUnavailableError,
    VerificationRequiredError,
)
from data.plugins.astrbot_plugin_parser.core.models import (
    ImageContent,
    MediaSource,
    TextContent,
    VideoContent,
)
from data.plugins.astrbot_plugin_parser.core.parsers import WeChatArticleParser
from data.plugins.astrbot_plugin_parser.tests.parsers.cases import CASES, download_calls


@pytest.mark.asyncio
async def test_public_wechat_article_preserves_inline_order(
    make_parser, http, body_response, downloader, tmp_path
):
    parser = make_parser(WeChatArticleParser)
    url = "https://mp.weixin.qq.com/s/fixture_article"
    image_bytes = b"\x89PNG\r\n\x1a\nimage data"
    image_path = tmp_path / "cover.png"
    image_path.write_bytes(image_bytes)
    load_image = AsyncMock(return_value=image_path)
    downloader.download.side_effect = lambda url, **_: MediaSource.from_url(
        url, load_image
    )
    http.get.side_effect = [
        body_response(
            """<h1 id="activity-name">Article</h1><span id="js_name">Publisher</span>
            <div id="js_content"><p>Paragraph</p><img data-src="https://mmbiz.qpic.cn/cover">
            <p>Continuation</p><img data-src="https://example.invalid/private"></div>""",
        ),
    ]
    result = await parser.parse(*parser.search_url(url))

    http.get.assert_called_once()
    assert http.get.call_args.args == (url,)
    assert http.get.call_args.kwargs["allow_redirects"] is False
    headers = http.get.call_args.kwargs["headers"]
    assert headers["Referer"] == url
    assert "Chrome/131.0.0.0" in headers["User-Agent"]
    assert headers["Accept"].startswith("text/html,")
    assert headers["Accept-Language"].startswith("zh-CN,")
    assert "Cookie" not in headers
    assert result.title == "Article"
    assert result.author and result.author.name == "Publisher"
    assert result.timestamp is None
    assert [type(item) for item in result.contents] == [
        TextContent,
        ImageContent,
        TextContent,
    ]
    assert result.text == "Paragraph\nContinuation"
    (image,) = result.img_contents
    assert image.url == "https://mmbiz.qpic.cn/cover"
    assert image.path is None
    assert download_calls(downloader, ".jpg") == [
        call(image.url, headers={"Referer": url}, default_suffix=".jpg")
    ]
    load_image.assert_not_awaited()
    assert (await image.get_path()).read_bytes() == image_bytes


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("quality", "max_size", "expected_height"),
    [
        (None, 10_000, 606),
        ("480", 10_000, 480),
        ("1080", 10_000, 1080),
        ("1080", 5_000, 606),
        ("270", 10_000, None),
    ],
)
async def test_wechat_article_selects_video_within_configured_limits(
    make_parser, http, body_response, downloader, quality, max_size, expected_height
):
    settings = {} if quality is None else {"video_quality": quality}
    parser = make_parser(WeChatArticleParser, **settings)
    parser.cfg.max_size = max_size
    downloader.download.side_effect = lambda url, **_: MediaSource.from_url(
        url, AsyncMock()
    )
    http.get.side_effect = [
        body_response(
            r"""
            <h1 id="activity-name">Article</h1>
            <div id="js_content">
                <p>Before</p><iframe data-mpvid="wxv_example"></iframe><p>After</p>
            </div>
            <script>
            window.cgiDataNew = {
                video_page_infos: [{
                    video_id: 'wxv_example',
                    mp_video_trans_info: [
                        { width: '854' * 1, height: 480, filesize: 2300, duration: 10,
                          url: 'http://mpvideo.qpic.cn/480.mp4?a=1\x26amp;b=2' },
                        { width: 1920, height: 1080, filesize: 7500, duration: 10,
                          url: 'http://mpvideo.qpic.cn/1080.mp4?a=1\x26amp;b=2' },
                        { width: 1080, height: 606, filesize: 5000, duration: 10,
                          url: 'http://mpvideo.qpic.cn/606.mp4?a=1\x26amp;b=2' },
                        { width: 480, height: 270, filesize: 800, duration: 10,
                          url: 'https://mpvideo.qpic.cn.example.invalid/270.mp4' },
                    ],
                }],
            };
            </script>
            """
        )
    ]
    url = "https://mp.weixin.qq.com/s/fixture_article"
    result = await parser.parse(*parser.search_url(url))
    assert "Before" in result.text and "After" in result.text
    (group,) = result.send_groups
    assert group.contents[1:] == result.contents
    if expected_height is None:
        assert not result.video_contents
        return
    assert [type(item) for item in result.contents] == [
        TextContent,
        VideoContent,
        TextContent,
    ]
    (video,) = result.video_contents
    assert video.dimensions and video.dimensions[1] == expected_height
    assert video.duration == 10
    assert video.url == f"https://mpvideo.qpic.cn/{expected_height}.mp4?a=1&b=2"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("show_cover", "meta_cover", "script_cover", "expected_cover"),
    [
        (True, "//mmbiz.qpic.cn/og", "https://mmbiz.qpic.cn/js", "og"),
        (True, "https://example.invalid/cover", "https://mmbiz.qpic.cn/js", "js"),
        (True, "https://example.invalid/cover", "", None),
        (True, "https://mmbiz.qpic.cn/inline", "", None),
        (False, "https://mmbiz.qpic.cn/og", "", None),
    ],
)
async def test_wechat_article_cover_and_publish_time(
    make_parser,
    http,
    body_response,
    downloader,
    show_cover,
    meta_cover,
    script_cover,
    expected_cover,
):
    parser = make_parser(WeChatArticleParser, show_cover=show_cover)
    downloader.download.side_effect = lambda url, **_: MediaSource.from_url(
        url, AsyncMock()
    )
    url = "https://mp.weixin.qq.com/s/fixture_article"
    http.get.side_effect = [
        body_response(
            f"""
            <meta property="og:title" content="Article">
            <meta property="og:image" content="{meta_cover}">
            <script>var msg_cdn_url = '{script_cover}'; var ct = "1700000000";</script>
            <div id="js_content"><p>Before</p><img data-src="https://mmbiz.qpic.cn/inline">
            <p>After</p></div>""",
        )
    ]
    result = await parser.parse(*parser.search_url(url))
    expected_urls = ["https://mmbiz.qpic.cn/inline"]
    if expected_cover:
        expected_urls.insert(0, f"https://mmbiz.qpic.cn/{expected_cover}")
    assert [image.url for image in result.img_contents] == expected_urls
    assert result.timestamp == 1700000000
    assert result.text == "Before\nAfter"
    (group,) = result.send_groups
    header = group.contents[0]
    assert isinstance(header, TextContent)
    assert header.text == "Article\n发布时间：2023-11-14 22:13:20"
    assert group.contents[1:] == result.contents
    http.get.assert_called_once()


@pytest.mark.asyncio
async def test_wechat_picture_post_reads_caption_and_gallery_in_order(
    make_parser, http, body_response, downloader
):
    parser = make_parser(WeChatArticleParser)
    downloader.download.side_effect = lambda url, **_: MediaSource.from_url(
        url, AsyncMock()
    )
    http.get.side_effect = [
        body_response(
            r"""
            <meta property="og:title" content="Gallery">
            <meta property="og:image" content="https://mmbiz.qpic.cn/preview">
            <body class="page_share_common page_share_img">
            <div id="img_list"></div><div id="js_base_container"></div>
            <div id="js_content"></div>
            <script>
            window.cgiDataNew = {
                nick_name: 'Publisher',
                content_noencode: 'First line\nIt\'s sunny &amp; warm. };',
                create_timestamp: '1700000000' * 1,
                picture_page_info_list: [
                    {
                        cdn_url: 'https://mmbiz.qpic.cn/first?x=1&amp;y=2',
                        width: '1320' * 1,
                        share_cover: {cdn_url: 'https://mmbiz.qpic.cn/thumbnail'},
                    },
                    {cdn_url: 'https://example.invalid/external'},
                    {cdn_url: '//mmbiz.qpic.cn/second'},
                ],
            };
            window.picture_page_info_list = window.cgiDataNew.picture_page_info_list;
            </script>
            </body>
            """
        ),
    ]
    url = CASES["wechat_article"]["picture_post"].url
    result = await parser.parse(*parser.search_url(url))

    assert result.title == "Gallery"
    assert result.author and result.author.name == "Publisher"
    assert result.timestamp == 1700000000
    assert result.text == "First line\nIt's sunny & warm. };"
    assert [image.url for image in result.img_contents] == [
        "https://mmbiz.qpic.cn/first?x=1&y=2",
        "https://mmbiz.qpic.cn/second",
    ]
    group = result.send_groups[0]
    assert group.contents[1:] == result.contents
    assert [type(item) for item in result.contents] == [
        ImageContent,
        ImageContent,
        TextContent,
    ]


@pytest.mark.asyncio
async def test_public_page_rejects_untrusted_redirect(make_parser, http, response):
    parser = make_parser(WeChatArticleParser)
    http.get.side_effect = [
        response(
            status=302, headers={"Location": "https://example.invalid/s/elsewhere"}
        )
    ]
    with pytest.raises(ContentUnavailableError):
        await parser.parse(*parser.search_url("https://mp.weixin.qq.com/s/original"))
    http.get.assert_called_once()


@pytest.mark.asyncio
async def test_wechat_article_reports_verification_redirect(
    make_parser, http, response
):
    parser = make_parser(WeChatArticleParser)
    http.get.side_effect = [
        response(status=302, headers={"Location": "/mp/wappoc_appmsgcaptcha?fixture=1"})
    ]
    with pytest.raises(VerificationRequiredError):
        await parser.parse(*parser.search_url("https://mp.weixin.qq.com/s/original"))
    http.get.assert_called_once()

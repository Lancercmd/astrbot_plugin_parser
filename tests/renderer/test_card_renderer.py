"""Render preview cards using bundled assets and local media."""

from pathlib import Path

import pytest
from PIL import Image, ImageChops

from data.plugins.astrbot_plugin_parser.core.models import (
    Author,
    Comment,
    GraphicsContent,
    ImageContent,
    LivePhotoContent,
    MediaSource,
    ParseResult,
    Platform,
    StickerContent,
    TextContent,
    VideoContent,
)
from data.plugins.astrbot_plugin_parser.core.service import ParserService


@pytest.mark.asyncio
async def test_comment_card_uses_total_and_draws_inline_sticker_and_reply_picture(
    make_parser_config, plugin_dir: Path, tmp_path: Path
):
    config = make_parser_config("bilibili")
    config.font_path = plugin_dir / "resources" / "HYSongYunLangHeiW-1.ttf"
    config.video_button_path = plugin_dir / "resources" / "media_button.png"
    config.logo_dir = plugin_dir / "views" / "parser" / "logos"
    renderer = ParserService(config).renderer
    renderer.load_resources()

    sticker_path = tmp_path / "sticker.png"
    picture_path = tmp_path / "picture.png"
    sticker_color = (200, 25, 75)
    picture_color = (35, 150, 110)
    with Image.new("RGB", (30, 30), sticker_color) as sticker:
        sticker.save(sticker_path)
    with Image.new("RGB", (200, 140), picture_color) as picture:
        picture.save(picture_path)

    result = ParseResult(
        Platform("bilibili", "Bilibili"),
        comment_count=104,
        comments=[
            Comment(
                "Alice",
                "Before [wave] after",
                body=(
                    TextContent("Before "),
                    StickerContent(MediaSource.from_path(sticker_path), "[wave]"),
                    TextContent(" after"),
                ),
                replies=(
                    Comment(
                        "Bob",
                        "",
                        like_count=0,
                        pictures=(MediaSource.from_path(picture_path),),
                        location="IP 属地: ",
                    ),
                ),
                reply_count=4,
                location="IP属地：四川",
                device="OnePlus PLU110",
                author_liked=True,
            )
        ],
    )
    section = await renderer._calculate_comments_section(result, 750)
    assert section.title == "评论 104"
    root, reply = section.rows
    assert not root.is_reply and reply.is_reply
    assert root.details == ["四川 OnePlus PLU110 UP主赞过 4条回复"]
    assert reply.details == [""] and reply.likes == "0"
    assert [part for _, part in root.body_lines[0] if isinstance(part, str)] == [
        "Before ",
        " after",
    ]

    path = await renderer.render_card(result)
    assert path is not None
    with Image.open(path) as image:
        pixels = image.tobytes()
        assert (
            0 <= pixels.find(bytes(sticker_color)) < pixels.find(bytes(picture_color))
        )
        assert pixels.rfind(bytes(renderer.COMMENT_HEART_COLOR)) > pixels.find(
            bytes(picture_color)
        )


@pytest.mark.asyncio
async def test_comment_card_draws_block_sticker_between_text_lines(
    make_parser_config, plugin_dir: Path, tmp_path: Path
):
    config = make_parser_config("douyin")
    config.font_path = plugin_dir / "resources" / "HYSongYunLangHeiW-1.ttf"
    config.video_button_path = plugin_dir / "resources" / "media_button.png"
    config.logo_dir = plugin_dir / "views" / "parser" / "logos"
    renderer = ParserService(config).renderer
    renderer.load_resources()
    sticker_path = tmp_path / "sticker.png"
    sticker_color = (196, 47, 123)
    with Image.new("RGB", (320, 240), sticker_color) as sticker:
        sticker.save(sticker_path)
    result = ParseResult(
        Platform("douyin", "Douyin"),
        comments=[
            Comment(
                "Reader",
                "",
                body=(
                    TextContent("Before"),
                    StickerContent(
                        MediaSource.from_path(sticker_path),
                        "[图片表情]",
                        layout="block",
                    ),
                    TextContent("After"),
                ),
            )
        ],
    )

    section = await renderer._calculate_comments_section(result, 750)
    (row,) = section.rows
    before, block, after = row.body_lines
    assert before == [(0, "Before")]
    assert isinstance(block, Image.Image) and block.size == (160, 120)
    assert after == [(0, "After")]
    path = await renderer.render_card(result)
    assert path is not None
    with Image.open(path) as card:
        pixels = card.convert("RGB")
        red, green, blue = ImageChops.difference(
            pixels, Image.new("RGB", pixels.size, sticker_color)
        ).split()
        box = (
            ImageChops.lighter(ImageChops.lighter(red, green), blue)
            .point(lambda value: 0 if value else 255)
            .getbbox()
        )
        assert box is not None
        left, top, right, bottom = box
        assert (right - left, bottom - top) == (160, 120)


@pytest.mark.asyncio
async def test_comment_pictures_keep_aspect_ratio_and_wrap_in_narrow_reply(
    make_parser_config,
    plugin_dir: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    config = make_parser_config("bilibili")
    config.font_path = plugin_dir / "resources" / "HYSongYunLangHeiW-1.ttf"
    config.video_button_path = plugin_dir / "resources" / "media_button.png"
    config.logo_dir = plugin_dir / "views" / "parser" / "logos"
    renderer = ParserService(config).renderer
    renderer.load_resources()
    monkeypatch.setattr(renderer, "DEFAULT_CARD_WIDTH", renderer.MIN_CARD_WIDTH)
    heart_color = (180, 32, 172)
    monkeypatch.setattr(renderer, "COMMENT_HEART_COLOR", heart_color)

    colors = [(107, 45, 180), (25, 120, 190), (35, 150, 110), (200, 125, 35)]
    top_mark, bottom_mark = (240, 30, 90), (45, 75, 225)
    sources = []
    for index, (size, color) in enumerate(
        zip([(640, 360), (320, 180), (160, 1280), (70, 40)], colors, strict=True)
    ):
        picture_path = tmp_path / f"picture-{index}.png"
        with Image.new("RGB", size, color) as picture:
            if size == (160, 1280):
                picture.paste(top_mark, (40, 0, 120, 160))
                picture.paste(bottom_mark, (40, 1120, 120, 1280))
            picture.save(picture_path)
        sources.append(MediaSource.from_path(picture_path))

    result = ParseResult(
        Platform("bilibili", "Bilibili"),
        comments=[
            Comment(
                "Alice",
                "",
                pictures=(sources[0],),
                replies=(
                    Comment("Bob", "", pictures=tuple(sources[1:]), like_count=5),
                ),
            )
        ],
    )
    path = await renderer.render_card(result)
    assert path is not None
    with Image.open(path) as card:
        boxes = []
        for color in (*colors, heart_color):
            difference = ImageChops.difference(card, Image.new("RGB", card.size, color))
            red, green, blue = difference.split()
            channels = ImageChops.lighter(ImageChops.lighter(red, green), blue)
            mask = channels.point(lambda value: 0 if value else 255)
            box = mask.getbbox()
            assert box is not None
            boxes.append(box)

        single, wide, tall, small, heart = boxes
        assert [
            (right - left, bottom - top) for left, top, right, bottom in boxes[:4]
        ] == [(240, 135), (144, 81), (16, 128), (70, 40)]
        assert single[0] < wide[0] and single[3] < wide[1]
        assert tall[0] == wide[2] + 8 and tall[1] == wide[1]
        tall_center = (tall[0] + tall[2]) // 2
        assert card.getpixel((tall_center, tall[1] + 5)) == top_mark
        assert card.getpixel((tall_center, tall[3] - 6)) == bottom_mark
        assert small[0] == wide[0] and small[1] == tall[3] + 8
        assert small[3] < heart[1] < heart[3] <= card.height


@pytest.mark.asyncio
@pytest.mark.parametrize("layout", ["cover", "grid", "graphics", "live-photo", "mixed"])
async def test_render_card_draws_local_media_and_nested_repost(
    make_parser_config, plugin_dir: Path, tmp_path: Path, layout: str
):
    config = make_parser_config("bilibili")
    config.font_path = plugin_dir / "resources" / "HYSongYunLangHeiW-1.ttf"
    config.video_button_path = plugin_dir / "resources" / "media_button.png"
    config.logo_dir = plugin_dir / "views" / "parser" / "logos"
    renderer = ParserService(config).renderer
    renderer.load_resources()
    media_path = tmp_path / "purple.png"
    media_color = (132, 26, 188)
    with Image.new("RGB", (180, 100), media_color) as image:
        image.save(media_path)
    source = MediaSource.from_path(media_path)
    platform = Platform("bilibili", "Bilibili")
    result = ParseResult(
        platform,
        author=Author("Sample author"),
        title="Sample title",
        text="Body with a newline.\nSecond paragraph.",
        timestamp=1700000000,
        extra={"info": "Sample metadata"},
        repost=ParseResult(platform, title="Original post", text="Original body"),
    )
    if layout in {"cover", "mixed"}:
        result.contents.append(
            VideoContent(MediaSource.from_path(tmp_path / "unloaded.mp4"), cover=source)
        )
        if layout == "mixed":
            photo_path = tmp_path / "green.png"
            with Image.new("RGB", (180, 100), (25, 165, 67)) as photo:
                photo.save(photo_path)
            result.contents.insert(0, ImageContent(MediaSource.from_path(photo_path)))
            graphic_path = tmp_path / "graphic.png"
            with Image.new("RGB", (180, 100), (20, 100, 205)) as graphic:
                graphic.save(graphic_path)
            result.contents.append(
                GraphicsContent(MediaSource.from_path(graphic_path), text="Caption")
            )
    elif layout == "grid":
        result.contents.extend(
            [
                ImageContent(MediaSource.from_path(tmp_path / "missing.png")),
                ImageContent(source),
                ImageContent(source),
            ]
        )
    elif layout == "live-photo":
        result.contents.append(
            LivePhotoContent(
                MediaSource.from_path(tmp_path / "unloaded.mp4"),
                preview=ImageContent(source),
            )
        )
    else:
        result.contents.append(GraphicsContent(source, text="Caption", alt="Photo"))

    path = await renderer.render_card(result)

    assert path is not None and path.parent == tmp_path
    with Image.open(path) as image:
        assert image.format == "PNG"
        assert image.width == renderer.DEFAULT_CARD_WIDTH
        assert image.height > 200
        colors = image.getcolors(maxcolors=image.width * image.height)
        assert colors is not None
        assert any(color == media_color for _, color in colors)
        if layout == "mixed":
            assert any(color == (20, 100, 205) for _, color in colors)
            pixels = image.load()
            assert pixels is not None
            rows = (
                [pixels[x, y] for x in range(image.width)] for y in range(image.height)
            )
            row = next(row for row in rows if media_color in row)
            assert row.index((25, 165, 67)) < row.index(media_color)

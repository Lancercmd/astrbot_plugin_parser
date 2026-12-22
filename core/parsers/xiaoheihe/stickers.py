"""Restore Xiaoheihe's built-in comment stickers from the public web sprites."""

import re
from asyncio import to_thread
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image

from ...downloaders import AiohttpDownloader
from ...models import MediaSource, StickerContent, TextContent
from ...utils.comments import split_comment_body

_TOKEN = re.compile(r"\[(?:cube|heygirl)_[^\[\]\r\n]+\]")
_COLUMNS = 6

# The Xiaoheihe web client's built-in names, in the CSS sprite tile order.
_SHEETS = {
    "cube": (
        "https://imgheybox.max-c.com/heybox_web/emoji/cube/cube_emoji_v37.png",
        (
            "哭泣 酷 doge 喜欢 黑人问号 惊讶",
            "开心 捂脸哭 晕 感动 委屈 并不简单",
            "乖 笑cry 怒 滑稽 沧桑 凄凉",
            "赞 学习 叹气 加油 摊手 喷水",
            "打脸 H币 生气 困 闭嘴 吐",
            "咕咕 微笑 哇 汗 吓 睡觉",
            "2023 圣诞树 庆祝 庆祝-圣诞 你懂我 我懂你",
            "阳 比心 wota 鹅 握草 这是什么鸟",
            "上学-乐 上学-丧 打咩 超人 僵尸 小鸡",
            "窝囊 摸摸头 电牛 摘墨镜 悟空 2024",
            "良民 嬉水女王 2025 浪人砍一刀 吃鸡啦 鸡毙你",
            "机智 石化 吹口哨 思考 太酷啦 蛋糕",
            "毁灭战士 P的谎言 剑星伊芙 欧润吉 剑星渡鸦 猛男微笑",
            "时间旅者 来财 我方了 喜+1 2026 害羞",
            "吃瓜 菜doge 柠檬 比耶 爱心 玫瑰",
            "+1 -1 点赞 盒十 耶 鼓掌",
            "碰拳 马年吉祥 红包 炒菜 山姆无奈 洛的点赞",
            "灵光一闪 露莉亚 傲娇助手 认真记录 鳄鱼 星乐蒂",
            "抱拳 预言 鬼斩客 流口水",
        ),
    ),
    "heygirl": (
        "https://cdn.max-c.com/heybox_web/emoji/cube2/cube2_emoji.png",
        (
            "诶嘿 哭 白嫖怪 疑问 痴 喜欢",
            "捏脸 害羞 苦酒入喉 秃 rua! 吃瓜",
            "茄化 无语 这… 敲开心 开可乐 哈哈",
            "滑稽 偷看 喝奶茶 惊 记下来 挨刀",
        ),
    ),
}
_TILES = {
    f"[{group}_{name}]": (url, len(rows), column, row)
    for group, (url, rows) in _SHEETS.items()
    for row, names in enumerate(rows)
    for column, name in enumerate(names.split())
}


async def _load_tile(
    sheet: MediaSource, output: Path, rows: int, column: int, row: int
) -> Path:
    if output.is_file():
        return output
    path = await sheet.get_path()

    def crop() -> Path:
        with Image.open(path) as image:
            size, remainder = divmod(image.width, _COLUMNS)
            if remainder or not size or image.height != rows * size:
                raise ValueError("Unexpected Xiaoheihe sticker sheet dimensions")
            left, top = column * size, row * size
            tile = image.crop((left, top, left + size, top + size)).convert("RGBA")
        with TemporaryDirectory(dir=output.parent) as directory:
            partial_path = Path(directory) / output.name
            tile.save(partial_path)
            return partial_path.replace(output)

    return await to_thread(crop)


def comment_body(
    text: str,
    downloader: AiohttpDownloader,
    cache_dir: Path,
    sources: dict[str, MediaSource],
) -> tuple[TextContent | StickerContent, ...]:
    """Replace recognized comment tokens with deferred inline stickers.

    Args:
        text: The plain comment text.
        downloader: The downloader for Xiaoheihe CDN images.
        cache_dir: Directory for extracted sticker tiles.
        sources: Cached sprite and tile sources for this parser instance.

    Returns:
        The ordered text and sticker components.
    """
    stickers = {}
    for token in dict.fromkeys(_TOKEN.findall(text)):
        if (tile := _TILES.get(token)) is None:
            continue
        if (source := sources.get(token)) is None:
            url, rows, column, row = tile
            if (sheet := sources.get(url)) is None:
                sheet = sources[url] = downloader.download(url, default_suffix=".png")
            sheet_name = url.rsplit("/", 1)[-1].removesuffix(".png")
            output = cache_dir / f"xiaoheihe-{sheet_name}-{column}-{row}.png"
            source = sources[token] = MediaSource(
                partial(_load_tile, sheet, output, rows, column, row)
            )
        stickers[token] = StickerContent(source, token)
    return split_comment_body(text, stickers)

"""Convert QQ Channel detail payloads into ordered content and media URLs."""

from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlsplit

from ...downloaders import AiohttpDownloader
from ...models import Comment, ImageContent, StickerContent, TextContent
from ...utils.comments import comment_media_url, parse_comment_count
from ...utils.url import is_trusted_https_url

IMAGE_HOST_SUFFIXES = (
    "qpic.cn",
    "photo.store.qq.com",
    "gtimg.cn",
    "myqcloud.com",
    "qcloud.com",
)
VIDEO_HOST_SUFFIXES = ("qq.com", "gtimg.cn", "myqcloud.com", "qcloud.com")
AUDIO_HOST_SUFFIXES = VIDEO_HOST_SUFFIXES
AVATAR_HOST_SUFFIXES = (*IMAGE_HOST_SUFFIXES, "qlogo.cn")
SYSTEM_EMOJI_CDN = "https://framework.cdn-go.cn/qqmoji/latest/sysface/gif"
EMOJI_HOST_SUFFIXES = (*IMAGE_HOST_SUFFIXES, "framework.cdn-go.cn")
EMOJI_FALLBACK = "[表情]"

RICH_TEXT = 1
RICH_IMAGE = 2
RICH_VIDEO = 3
RICH_URL = 4
RICH_EMOJI = 5
RICH_AT = 6
RICH_CHANNEL = 7
RICH_TOPIC = 8
RICH_LINE_BREAK = 10
ORDERED_LIST = 1
BULLET_LIST = 2


@dataclass(frozen=True, slots=True)
class OrderedContent:
    """Hold an ordered text or media item from the feed."""

    kind: str
    value: str


def parse_feed(
    feed: Mapping[str, object],
) -> tuple[str, str, str, list[OrderedContent]]:
    """Extract a feed's title, author, avatar URL, and ordered contents.

    Args:
        feed: Public feed detail from the QQ Channel API.

    Returns:
        The title, author name, avatar URL, and ordered content blocks.
    """
    title = _clean_inline_text(_contents_text(feed.get("title")))
    poster = _mapping(feed.get("poster"))
    author = _clean_inline_text(poster.get("nick"))
    contents, video_urls = _rich_contents(feed)

    if not contents:
        body = _clean_block_text(_contents_text(feed.get("contents")))
        if body and _clean_inline_text(body) != title:
            contents.append(OrderedContent(kind="text", value=body))

    if contents and contents[0].kind == "text":
        if _clean_inline_text(contents[0].value) == title:
            contents.pop(0)

    seen_images = {
        item.value for item in contents if item.kind == "image" and item.value
    }
    for image in _sorted_media(feed.get("images")):
        image_url = _image_url(image)
        if image_url and image_url not in seen_images:
            contents.append(OrderedContent(kind="image", value=image_url))
            seen_images.add(image_url)

    seen_videos = set(video_urls)
    for video in _sorted_media(feed.get("videos")):
        video_url = _video_url(video)
        if not video_url or video_url in seen_videos:
            continue
        _append_video(contents, video_urls, video_url)
        seen_videos.add(video_url)

    seen_audio: set[str] = set()
    for audio in _sorted_media(feed.get("audios")):
        audio_url = _audio_url(audio)
        if audio_url and audio_url not in seen_audio:
            contents.append(OrderedContent(kind="audio", value=audio_url))
            seen_audio.add(audio_url)
    return title, author, _avatar_url(poster), contents


def parse_comment(
    row: Mapping[str, object],
    downloader: AiohttpDownloader,
    headers: dict[str, str],
    *,
    include_replies: bool = True,
) -> Comment | None:
    """Parse public comment text, media, and the replies included by the API.

    Args:
        row: A comment or reply from the public feed.
        downloader: The parser's downloader for attached images.
        headers: The post's media request headers.
        include_replies: Whether to include the first layer of replies.

    Returns:
        A displayable comment or reply, when one is available.
    """
    rich = _mapping(row.get("richContents"))
    body: list[TextContent | StickerContent] = []
    has_sticker = False
    for item in _mapping_list(rich.get("contents")):
        emoji = _mapping(item.get("emoji_content"))
        emoji_url = comment_media_url(emoji.get("url"), EMOJI_HOST_SUFFIXES)
        if not emoji_url and emoji.get("type") in (1, "1"):
            emoji_id = parse_comment_count(emoji.get("id"))
            if emoji_id is not None and emoji_id <= 9999:
                emoji_url = f"{SYSTEM_EMOJI_CDN}/s{emoji_id}.gif?max_age=2592000"
        if emoji_url:
            body.append(
                StickerContent(
                    downloader.download(
                        emoji_url, default_suffix=".gif", headers=headers
                    ),
                    EMOJI_FALLBACK,
                )
            )
            has_sticker = True
        elif text_part := _content_text(item):
            body.append(TextContent(text_part))

    if not has_sticker:
        text = _clean_block_text(
            "".join(part.text for part in body if isinstance(part, TextContent))
        )
        body = [TextContent(text)] if text else []
    image_urls = dict.fromkeys(
        url
        for field in (rich.get("images"), row.get("images"))
        for image in _mapping_list(field)
        if (url := _image_url(image))
    )
    if not (body or image_urls):
        return None

    poster = _mapping(row.get("postUser"))
    avatar_url = _avatar_url(poster)
    replies = ()
    if include_replies:
        replies = tuple(
            reply
            for item in _mapping_list(row.get("vecReply"))
            if (
                reply := parse_comment(item, downloader, headers, include_replies=False)
            )
            is not None
        )
    return Comment(
        author=_clean_inline_text(poster.get("nick")) or "用户",
        contents=(
            *body,
            *(
                ImageContent(
                    downloader.download(url, default_suffix=".jpg", headers=headers)
                )
                for url in image_urls
            ),
        ),
        timestamp=parse_comment_count(row.get("createTime")),
        like_count=parse_comment_count(_mapping(row.get("likeInfo")).get("count")),
        avatar=(
            downloader.download(avatar_url, default_suffix=".jpg", headers=headers)
            if avatar_url
            else None
        ),
        replies=replies,
        reply_count=parse_comment_count(row.get("replyCount")),
        location=_clean_inline_text(rich.get("ip_location_province")),
        reply_name=_clean_inline_text(_mapping(row.get("targetUser")).get("nick")),
        pinned=row.get("is_top") is True,
    )


def _avatar_url(poster: Mapping[str, object]) -> str:
    icon = _mapping(poster.get("icon"))
    for key in ("iconUrl640", "iconUrl140", "iconUrl", "iconUrl100", "iconUrl40"):
        if url := comment_media_url(icon.get(key), AVATAR_HOST_SUFFIXES):
            return url
    return ""


def _rich_contents(
    feed: Mapping[str, object],
) -> tuple[list[OrderedContent], list[str]]:
    styled = _mapping(feed.get("content_with_style"))
    paragraphs = _mapping_list(styled.get("paragraphs"))
    contents: list[OrderedContent] = []
    image_urls: list[str] = []
    video_urls: list[str] = []
    ordered_number = 0

    for paragraph in paragraphs:
        props = _mapping(paragraph.get("props"))
        list_type = _int_value(props.get("list_type"))
        ordered_number = ordered_number + 1 if list_type == ORDERED_LIST else 0
        prefix = (
            f"{ordered_number}. "
            if list_type == ORDERED_LIST
            else "- "
            if list_type == BULLET_LIST
            else ""
        )
        text_parts: list[str] = []
        prefix_pending = bool(prefix)

        for element in _mapping_list(paragraph.get("elems")):
            element_type = _int_value(element.get("type"))
            if element_type == RICH_IMAGE:
                if _flush_text(contents, text_parts, prefix if prefix_pending else ""):
                    prefix_pending = False
                image_url = _image_url(
                    _mapping(_mapping(element.get("image")).get("image"))
                )
                if image_url and image_url not in image_urls:
                    contents.append(OrderedContent(kind="image", value=image_url))
                    image_urls.append(image_url)
                continue
            if element_type == RICH_VIDEO:
                if _flush_text(contents, text_parts, prefix if prefix_pending else ""):
                    prefix_pending = False
                video_url = _video_url(
                    _mapping(_mapping(element.get("video")).get("video"))
                )
                if video_url and video_url not in video_urls:
                    _append_video(contents, video_urls, video_url)
                continue
            text_parts.append(_rich_text(element, element_type))
        _flush_text(contents, text_parts, prefix if prefix_pending else "")

    return contents, video_urls


def _flush_text(
    contents: list[OrderedContent], text_parts: list[str], prefix: str
) -> bool:
    text = _clean_block_text("".join(text_parts))
    text_parts.clear()
    if not text:
        return False
    contents.append(OrderedContent(kind="text", value=f"{prefix}{text}"))
    return True


def _append_video(
    contents: list[OrderedContent], video_urls: list[str], video_url: str
) -> None:
    contents.append(OrderedContent(kind="video", value=video_url))
    video_urls.append(video_url)


def _rich_text(element: Mapping[str, object], element_type: int) -> str:
    if element_type == RICH_TEXT:
        return str(
            _mapping(_mapping(element.get("text")).get("text_content")).get("text", "")
        )
    if element_type == RICH_URL:
        value = _mapping(_mapping(element.get("url")).get("url_content"))
        url = _safe_display_url(value.get("url"))
        label = str(value.get("displayText") or value.get("display_text") or "")
        if label and url and label != url:
            return f"{label} ({url})"
        return label or url
    if element_type == RICH_EMOJI:
        return EMOJI_FALLBACK
    if element_type == RICH_AT:
        value = _mapping(_mapping(element.get("at")).get("at_content"))
        user = _mapping(value.get("user"))
        role = _mapping(value.get("role_group_id"))
        guild = _mapping(value.get("guild_info"))
        name = user.get("nick") or role.get("name") or guild.get("name")
        return f"@{name}" if name else "@用户"
    if element_type == RICH_CHANNEL:
        value = _mapping(_mapping(element.get("channel")).get("channel_content"))
        info = _mapping(value.get("channelInfo") or value.get("channel_info"))
        name = str(info.get("name") or "").lstrip("*#")
        return f"#{name}" if name else "[频道]"
    if element_type == RICH_TOPIC:
        value = _mapping(_mapping(element.get("topic")).get("topic_content"))
        name = str(value.get("topic_name") or value.get("topicName") or "")
        return f"#{name}" if name else "[话题]"
    if element_type == RICH_LINE_BREAK:
        return "\n"
    return ""


def _contents_text(value: object) -> str:
    return "".join(
        _content_text(item) for item in _mapping_list(_mapping(value).get("contents"))
    )


def _content_text(item: Mapping[str, object]) -> str:
    if text := _mapping(item.get("text_content")).get("text"):
        return str(text)
    if item.get("emoji_content"):
        return EMOJI_FALLBACK
    if topic := _mapping(item.get("topic_content")).get("topic_name"):
        return f"#{topic}"
    if url_content := _mapping(item.get("url_content")):
        label = url_content.get("displayText") or url_content.get("display_text")
        return str(label or _safe_display_url(url_content.get("url")))
    return ""


def _image_url(value: Mapping[str, object]) -> str:
    for key in ("picUrl", "pic_url", "url", "cover_url"):
        candidate = str(value.get(key) or "")
        if is_trusted_https_url(candidate, IMAGE_HOST_SUFFIXES):
            return candidate
    variants = sorted(
        _mapping_list(value.get("vecImageUrl") or value.get("vec_image_url")),
        key=lambda item: _int_value(item.get("width")),
        reverse=True,
    )
    for variant in variants:
        candidate = str(variant.get("url") or "")
        if is_trusted_https_url(candidate, IMAGE_HOST_SUFFIXES):
            return candidate
    return ""


def _video_url(value: Mapping[str, object]) -> str:
    for key in ("playUrl", "play_url", "videoUrl", "video_url", "url"):
        candidate = str(value.get(key) or "")
        if is_trusted_https_url(candidate, VIDEO_HOST_SUFFIXES):
            return candidate
    return ""


def _audio_url(value: Mapping[str, object]) -> str:
    for key in ("playUrl", "play_url", "audioUrl", "audio_url", "url"):
        candidate = str(value.get(key) or "")
        if is_trusted_https_url(candidate, AUDIO_HOST_SUFFIXES):
            return candidate
    return ""


def _safe_display_url(value: object) -> str:
    candidate = str(value or "").strip()
    try:
        parsed = urlsplit(candidate)
        port = parsed.port
    except ValueError:
        return ""
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or port not in {None, 443}
    ):
        return ""
    return candidate


def _sorted_media(value: object) -> list[Mapping[str, object]]:
    return sorted(
        _mapping_list(value),
        key=lambda item: _int_value(item.get("display_index"), default=1 << 30),
    )


def _mapping(value: object) -> Mapping[str, object]:
    return value if isinstance(value, Mapping) else {}


def _mapping_list(value: object) -> list[Mapping[str, object]]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, Mapping)]


def _int_value(value: object, *, default: int = 0) -> int:
    try:
        return int(value) if isinstance(value, (str, int, float)) else default
    except (TypeError, ValueError):
        return default


def _clean_inline_text(value: object) -> str:
    return " ".join(str(value or "").split())


def _clean_block_text(value: object) -> str:
    lines = [" ".join(line.split()) for line in str(value or "").splitlines()]
    return "\n".join(line for line in lines if line).strip()

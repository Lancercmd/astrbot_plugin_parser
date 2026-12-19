"""Deliver parsed results to chat."""

import base64
from asyncio import timeout, to_thread
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import aclosing
from dataclasses import replace
from itertools import groupby
from pathlib import Path
from uuid import uuid4

import botpy.message
from botpy.http import Route
from PIL import Image as PILImage

from astrbot.api import logger
from astrbot.core.message.components import (
    BaseMessageComponent,
    File,
    Image,
    Node,
    Nodes,
    Plain,
    Record,
    Video,
)
from astrbot.core.platform.astr_message_event import AstrMessageEvent
from astrbot.core.platform.sources.aiocqhttp.aiocqhttp_message_event import (
    AiocqhttpMessageEvent,
)
from astrbot.core.platform.sources.qqofficial.qqofficial_message_event import (
    QQOfficialMessageEvent,
)

from .config import PluginConfig
from .exception import (
    DownloadLimitException,
    DurationLimitException,
    SizeLimitException,
    ZeroSizeException,
)
from .models import (
    AudioContent,
    CodeBlockContent,
    Content,
    FileContent,
    GraphicsContent,
    ImageContent,
    LinkContent,
    LivePhotoContent,
    MathContent,
    MediaSource,
    ParseResult,
    PollContent,
    QuoteContent,
    SendGroup,
    StickerContent,
    TableContent,
    TextContent,
    VideoContent,
)
from .service import ParserService
from .utils.selection import SearchSelectionManager
from .utils.transcode import transcode_video_audio_to_lc


class MessageSender:
    """
    消息发送器

    Convert parsed media into message components and send them.

    Parsing and content selection are handled by the parser service.
    """

    def __init__(
        self,
        config: PluginConfig,
        service: ParserService,
        *,
        render_html: Callable[..., Awaitable[str]] | None = None,
    ):
        self.cfg = config
        self.service = service
        self.renderer = service.renderer
        self.render_html = render_html
        self.search_selections = SearchSelectionManager(self.recall_search_candidates)

    async def send_search_candidates(
        self, event: AstrMessageEvent, image_bytes: bytes
    ) -> str | int | None:
        """Send a search candidate image and return its message ID when available"""
        if isinstance(event, AiocqhttpMessageEvent):
            payload: dict = {
                "message": [
                    {
                        "type": "image",
                        "data": {
                            "file": f"base64://{base64.b64encode(image_bytes).decode()}"
                        },
                    }
                ]
            }
            if event.is_private_chat():
                payload["user_id"] = event.get_sender_id()
                action = "send_private_msg"
            else:
                payload["group_id"] = event.get_group_id()
                action = "send_group_msg"
            response = await event.bot.api.call_action(action, **payload)
            message_id = (
                response.get("message_id") if isinstance(response, dict) else None
            )
            return message_id if isinstance(message_id, (str, int)) else None

        if isinstance(event, QQOfficialMessageEvent):
            platform = getattr(event.bot, "platform", None)
            if platform is None:
                await event.send(event.chain_result([Image.fromBytes(image_bytes)]))
                return None
            await platform.send_by_session(
                event.session,
                event.chain_result([Image.fromBytes(image_bytes)]),
            )
            message_ids = getattr(platform, "_session_last_message_id", {})
            message_id = message_ids.get(event.session_id)
            return message_id if isinstance(message_id, (str, int)) else None

        await event.send(event.chain_result([Image.fromBytes(image_bytes)]))
        return None

    async def recall_search_candidates(
        self, event: AstrMessageEvent, message_id: str | int | None
    ) -> None:
        """Recall a selected candidate message on supported adapters."""
        if not self.cfg.search.recall_results or message_id is None:
            return
        try:
            if isinstance(event, AiocqhttpMessageEvent):
                await event.bot.delete_msg(message_id=int(message_id))
            elif isinstance(event, QQOfficialMessageEvent):
                source = getattr(event.message_obj, "raw_message", None)
                route_path = None
                route_params = {}
                if isinstance(source, botpy.message.GroupMessage):
                    route_path = "/v2/groups/{group_openid}/messages/{message_id}"
                    route_params["group_openid"] = source.group_openid
                elif isinstance(source, botpy.message.C2CMessage):
                    route_path = "/v2/users/{openid}/messages/{message_id}"
                    route_params["openid"] = source.author.user_openid
                elif isinstance(source, botpy.message.DirectMessage):
                    route_path = "/dms/{guild_id}/messages/{message_id}"
                    route_params["guild_id"] = source.guild_id
                elif isinstance(source, botpy.message.Message):
                    await event.bot.api.recall_message(
                        channel_id=source.channel_id,
                        message_id=str(message_id),
                    )
                    return

                if route_path:
                    await event.bot.api._http.request(
                        Route(
                            "DELETE",
                            route_path,
                            message_id=str(message_id),
                            **route_params,
                        )
                    )
        except Exception as exc:
            logger.warning("Failed to recall parser search candidates: %s", exc)

    def _to_file_uri(self, path: Path) -> str:
        if not path.is_absolute():
            path = path.resolve()
        return path.as_uri()

    @staticmethod
    def _image_from_path(path: Path) -> Image:
        return Image.fromFileSystem(str(path))

    @staticmethod
    def _video_from_path(path: Path) -> Video:
        return Video.fromFileSystem(str(path))

    @staticmethod
    def _record_from_path(path: Path) -> Record:
        return Record.fromFileSystem(str(path))

    @staticmethod
    def _iter_contents(result: ParseResult):
        if result.send_groups:
            for group in result.send_groups:
                yield from group.contents
        else:
            yield from result.contents
        if result.repost and not result.send_groups:
            yield from MessageSender._iter_contents(result.repost)

    async def _render_math_sections(
        self, contents: Sequence[Content], event: AstrMessageEvent
    ) -> AsyncIterator[Content | Image]:
        def is_article_text(content: Content) -> bool:
            return isinstance(content, MathContent) or (
                isinstance(content, TextContent) and not content.export_filename
            )

        render_html = self.render_html
        template: str | None = None
        for is_text, items in groupby(contents, key=is_article_text):
            section = list(items)
            has_math = is_text and any(
                isinstance(item, MathContent)
                or (isinstance(item, TextContent) and item.inline_parts)
                for item in section
            )
            if render_html is not None and has_math:
                blocks = []
                for item in section:
                    if isinstance(item, MathContent):
                        parts = (item,)
                        display = item.display
                    elif isinstance(item, TextContent):
                        parts = item.inline_parts or (item.text,)
                        display = False
                    else:
                        continue
                    blocks.append(
                        {
                            "display": display,
                            "parts": [
                                part
                                if isinstance(part, str)
                                else {"latex": part.latex, "text": part.plain_text}
                                for part in parts
                            ],
                        }
                    )
                try:
                    if template is None:
                        template = await to_thread(
                            (self.cfg.resource_dir / "article_math.html").read_text,
                            encoding="utf-8",
                        )
                    async with timeout(15):
                        path = Path(
                            await render_html(
                                template,
                                {"blocks": blocks},
                                return_url=False,
                                options={"quality": 85},
                                umo=event.unified_msg_origin,
                            )
                        )
                    event.track_temporary_local_file(str(path))
                    with await to_thread(PILImage.open, path) as image:
                        await to_thread(image.verify)
                except Exception:
                    logger.exception("Failed to render article math")
                    render_html = None
                else:
                    yield self._image_from_path(path)
                    continue
            for item in section:
                yield item

    async def _build_segments(
        self,
        result: ParseResult,
        contents: Sequence[Content],
        *,
        event: AstrMessageEvent,
    ) -> list[BaseMessageComponent]:
        """Build chat segments in send order, skipping failed attachments.

        Args:
            result: Parsed content containing the media sources.
            contents: The parser's ordered content.
            event: The destination event that owns temporary export files.

        Returns:
            The prepared chat segments, including optional failure notices.
        """
        segs: list[BaseMessageComponent] = []

        sources = (content for content in contents if isinstance(content, MediaSource))
        async with aclosing(
            self.service.load_media(result, sources=sources)
        ) as updates:
            loaded = {update.source: update async for update in updates}

        sent_images: set[MediaSource] = set()
        async for cont in self._render_math_sections(contents, event):
            if isinstance(cont, Image):
                segs.append(cont)
                continue
            if isinstance(cont, MathContent):
                segs.append(Plain(f"\n{cont.plain_text}\n"))
                continue
            if isinstance(cont, CodeBlockContent):
                segs.append(Plain(f"\n{cont.text}\n"))
                continue
            if isinstance(cont, TableContent):
                segs.append(Plain(f"\n{cont.plain_text}\n"))
                continue
            if isinstance(cont, TextContent):
                if cont.export_filename:
                    path = self.cfg.temp_dir / f"parser_text_{uuid4().hex}.txt"
                    event.track_temporary_local_file(str(path))
                    try:
                        await to_thread(
                            path.write_text, cont.text, encoding="utf-8", newline="\n"
                        )
                        segs.append(
                            File(
                                name=cont.export_filename, file=self._to_file_uri(path)
                            )
                        )
                    except (OSError, UnicodeError):
                        logger.exception("Failed to export parser text attachment")
                        if self.cfg.send.show_download_fail_tip:
                            segs.append(Plain("文本附件生成失败"))
                elif cont.text:
                    segs.append(Plain(cont.text))
                continue
            if isinstance(cont, (LinkContent, PollContent, QuoteContent)):
                segs.append(Plain(cont.plain_text))
                continue
            if isinstance(cont, StickerContent):
                segs.append(Plain(cont.fallback_text))
                continue
            if not isinstance(cont, MediaSource):
                continue

            update = loaded[cont.origin]
            path = update.path
            preview = None
            if isinstance(cont, LivePhotoContent):
                preview = cont.preview
            elif isinstance(cont, VideoContent) and cont.animated:
                preview = cont.cover
            if preview is not None:
                if path is not None and path.is_file():
                    try:
                        path = await transcode_video_audio_to_lc(path)
                        segs.append(self._video_from_path(path))
                        continue
                    except Exception:
                        logger.exception("Failed to prepare animated clip %s", path)
                preview = preview.origin
                if preview in sent_images:
                    continue
                if preview in loaded:
                    fallback = loaded[preview].path
                else:
                    async with aclosing(
                        self.service.load_media(result, sources=(preview,))
                    ) as updates:
                        fallback = (await anext(updates)).path
                if fallback is not None and fallback.is_file():
                    try:
                        segs.append(self._image_from_path(fallback))
                        sent_images.add(preview)
                        continue
                    except Exception:
                        logger.exception(
                            "Failed to prepare animated clip preview %s", fallback
                        )
                path = None
            if path is None:
                if not self.cfg.send.show_download_fail_tip:
                    continue
                if isinstance(cont, (ImageContent, GraphicsContent)) and isinstance(
                    update.error, (DownloadLimitException, ZeroSizeException)
                ):
                    continue
                match update.error:
                    case DurationLimitException():
                        segs.append(Plain("此项媒体超过时长限制"))
                    case SizeLimitException():
                        segs.append(Plain("此项媒体超过大小限制"))
                    case _:
                        segs.append(Plain("此项媒体下载失败"))
                continue

            try:
                # A file may have been cleaned up while other attachments loaded.
                if not path.is_file():
                    raise FileNotFoundError(path)
                match cont:
                    case ImageContent():
                        segs.append(self._image_from_path(path))
                        sent_images.add(cont.origin)
                    case GraphicsContent():
                        segs.append(self._image_from_path(path))
                        if cont.text:
                            segs.append(Plain(cont.text))
                        if cont.alt:
                            segs.append(Plain(cont.alt))
                    case VideoContent() | LivePhotoContent():
                        path = await transcode_video_audio_to_lc(path)
                        segs.append(self._video_from_path(path))
                    case AudioContent():
                        segs.append(
                            File(name=path.name, file=self._to_file_uri(path))
                            if self.cfg.send.audio_to_file
                            else self._record_from_path(path)
                        )
                    case FileContent():
                        segs.append(File(name=path.name, file=self._to_file_uri(path)))
            except Exception:
                logger.exception("Failed to prepare parser media segment for %s", path)
                if self.cfg.send.show_download_fail_tip:
                    segs.append(Plain("此项媒体处理失败"))

        return segs

    def _merge_chains_if_needed(
        self,
        event: AstrMessageEvent,
        chains: list[list[BaseMessageComponent]],
        forward: bool | None = None,
        *,
        node_name: str,
    ) -> list[list[BaseMessageComponent]]:
        """Apply the forward override or configured threshold on aiocqhttp.

        Args:
            event: Chat event used to identify the adapter and sender.
            chains: Ordered message chains eligible to be sent together.
            forward: Explicit choice, or None to use the configured threshold.
            node_name: Display name of the source platform.

        Returns:
            The chains to send, with one node per chain when merged.
        """
        if not isinstance(event, AiocqhttpMessageEvent) or forward is False:
            return chains
        if forward is None and len(chains) < self.cfg.send.forward_threshold:
            return chains

        nodes = Nodes([])
        self_id = event.get_self_id()
        for chain in chains:
            nodes.nodes.append(Node(uin=self_id, name=node_name, content=chain))
        return [[nodes]]

    @staticmethod
    def _build_text_fallback(result: ParseResult) -> list[BaseMessageComponent]:
        lines: list[str] = []
        if result.header:
            lines.append(result.header)
        if result.text:
            lines.append(result.text)
        elif result.extra.get("info"):
            lines.append(str(result.extra["info"]))

        text = "\n".join(line for line in lines if line).strip()
        return [Plain(text)] if text else []

    @staticmethod
    def _collect_seg_meta(segs: list[BaseMessageComponent]) -> list[dict[str, str]]:
        """Extract message segment meta-information for failure log localization."""
        meta: list[dict[str, str]] = []

        for seg in segs:
            item = {"type": seg.__class__.__name__}
            for attr in ("file", "path", "url"):
                value = getattr(seg, attr, None)
                if value:
                    item["media"] = str(value)
                    break
            meta.append(item)

        return meta

    async def send_parse_result(
        self,
        event: AstrMessageEvent,
        result: ParseResult,
    ) -> bool:
        delivery_result = self._apply_video_only(result)
        if delivery_result is None:
            return False
        video_only = delivery_result is not result
        result = delivery_result
        groups = result.send_groups or [
            SendGroup(contents=list(self._iter_contents(result)))
        ]
        delivery_chains: list[tuple[bool | None, list[list[BaseMessageComponent]]]] = []
        card_rendered = False
        for index, group in enumerate(groups):
            render_card = (
                group.render_card
                if group.render_card is not None
                else index == 0 and self.cfg.send.render_card
            )
            contents = group.contents
            if group.combined_video is not None:
                async with aclosing(
                    self.service.load_media(
                        result,
                        sources=(group.combined_video,),
                        timeout=self.cfg.network.download_timeout,
                    )
                ) as updates:
                    combined = await anext(updates)
                if combined.path is not None:
                    contents = [
                        item
                        for item in contents
                        if not isinstance(item, LivePhotoContent)
                    ]
                    contents.append(group.combined_video)
            segs: list[BaseMessageComponent] = []
            if render_card:
                try:
                    if image_path := await self.renderer.render_card(result):
                        segs.append(self._image_from_path(image_path))
                        card_rendered = True
                except Exception:
                    logger.exception("Failed to prepare parser preview card")
            segs.extend(await self._build_segments(result, contents, event=event))
            if video_only:
                segs = [segment for segment in segs if isinstance(segment, Video)]
            chains: list[list[BaseMessageComponent]] = []
            chain: list[BaseMessageComponent] = []
            has_media = False
            for seg in segs:
                is_media = isinstance(seg, (Image, Video, Record, File))
                if is_media and has_media:
                    chains.append(chain)
                    chain = []
                    has_media = False
                chain.append(seg)
                has_media = has_media or is_media
            if chain:
                chains.append(chain)
            if chains:
                # Adjacent default groups share a threshold without crossing an override.
                if (
                    group.forward is None
                    and delivery_chains
                    and delivery_chains[-1][0] is None
                ):
                    delivery_chains[-1][1].extend(chains)
                else:
                    delivery_chains.append((group.forward, chains))

        if not delivery_chains and not video_only:
            if fallback := self._build_text_fallback(result):
                delivery_chains.append((groups[0].forward, [fallback]))
        if not card_rendered and (comments := result.comments_text):
            if delivery_chains and all(
                isinstance(segment, Plain) for segment in delivery_chains[-1][1][-1]
            ):
                delivery_chains[-1][1][-1].append(Plain(f"\n\n{comments}"))
            else:
                delivery_chains.append((False, [[Plain(comments)]]))
        if not delivery_chains:
            logger.warning("Parser result is empty. Skipping send.")
            return False

        all_sent = True
        for forward, chains in delivery_chains:
            chains = self._merge_chains_if_needed(
                event, chains, forward, node_name=result.platform.display_name
            )
            for chain in chains:
                try:
                    await event.send(event.chain_result(chain))
                except Exception as e:
                    seg_meta = self._collect_seg_meta(chain)
                    logger.error(
                        f"Failed to send parser result: {e}, segments={seg_meta}"
                    )
                    all_sent = False
        return all_sent

    def _apply_video_only(self, result: ParseResult) -> ParseResult | None:
        """Apply the platform's video-only delivery preference.

        Parsing always returns the full result so previews (WebUI, public API)
        can show everything; this filter only shapes what is delivered to chat.

        Args:
            result: Full parse result.

        Returns:
            The filtered result, or None when video-only leaves nothing to send.
        """
        parser_cfg = getattr(self.cfg.parser, result.platform.name, None)
        if parser_cfg is None:
            return result
        value = parser_cfg.raw_data().get("video_only", False)
        if isinstance(value, str):
            enabled = value.strip().lower() in {"1", "true", "yes", "on"}
        else:
            enabled = bool(value)
        if not enabled:
            return result

        videos = [cont for cont in result.contents if isinstance(cont, VideoContent)]
        if not videos:
            return None
        return replace(
            result,
            contents=videos,
            text="",
            send_groups=[
                SendGroup(contents=[video], render_card=False) for video in videos
            ],
            extra={**result.extra, "body_image_urls": [], "info": None},
            comments=[],
            comment_count=None,
        )

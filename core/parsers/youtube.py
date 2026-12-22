import re
from typing import ClassVar

import msgspec
from aiohttp import ClientError
from msgspec import Struct

from ..config import PluginConfig
from ..constants import COMMON_HEADER
from ..downloaders import AiohttpDownloader, YtDlpDownloader
from ..downloaders.ytdlp import read_subtitle_tracks
from ..models import Author, Post, VideoContent
from ..utils.cookie import CookieJar
from .base import BaseParser, Platform, handle

SUBTITLE_HOSTS = (
    "www.youtube.com",
    "youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "www.youtube-nocookie.com",
)

_VIDEO_FORMAT = "bv*[height<=720]+ba/b[height<=720]"


class YouTubeParser(BaseParser):
    """油管解析器"""

    platform: ClassVar[Platform] = Platform(name="youtube", display_name="油管")
    BASE_URL: ClassVar[str] = "https://www.youtube.com"

    def __init__(self, config: PluginConfig):
        super().__init__(config)
        self.headers = COMMON_HEADER.copy()
        self.mycfg = config.parser.youtube
        self.headers.update({"Referer": f"{self.BASE_URL}/"})
        self.cookiejar = CookieJar(config, self.mycfg, domain="youtube.com")
        self.downloader = AiohttpDownloader(
            config, headers=self.headers, proxy=self.proxy
        )
        self._resources.push_async_callback(self.downloader.close)
        self.subtitle_downloader = AiohttpDownloader(
            config,
            headers=self.headers,
            proxy=self.proxy,
            trusted_hosts=SUBTITLE_HOSTS,
            preserve_url_encoding=True,
        )
        self._resources.push_async_callback(self.subtitle_downloader.close)
        self.ytdlp = YtDlpDownloader(
            config, headers=self.headers, proxy=self.proxy or None
        )

    @handle("youtu", r"youtu\.be/[A-Za-z\d\._\?%&\+\-=/#]+")
    @handle(
        "youtube",
        r"youtube\.com/(?:watch|shorts)(?:/[A-Za-z\d_\-]+|\?v=[A-Za-z\d_\-]+)",
    )
    async def _parse_video(self, searched: re.Match[str]):
        return await self.parse_video(searched)

    async def parse_video(self, searched: re.Match[str]):
        url = searched.group(0)

        video_info = await self.ytdlp.extract_info(
            url, cookiefile=self.cookiejar.cookie_file, format=_VIDEO_FORMAT, node=True
        )
        author = await self._fetch_author_info(video_info.channel_id)

        video = self.ytdlp.download(
            url,
            cookiefile=self.cookiejar.cookie_file,
            format=_VIDEO_FORMAT,
            node=True,
        )
        video.url = video_info.url
        width, height = video_info.width, video_info.height
        dimensions = (
            (width, height)
            if width is not None and height is not None and min(width, height) > 0
            else None
        )

        return Post(
            platform=self.platform,
            title=video_info.title,
            author=author,
            contents=[
                VideoContent(
                    video,
                    cover=self.downloader.download(
                        video_info.thumbnail, default_suffix=".jpg"
                    )
                    if video_info.thumbnail
                    else None,
                    duration=video_info.duration,
                    title=video_info.title,
                    description=video_info.description,
                    dimensions=dimensions,
                    chapters=video_info.chapters,
                    subtitle_tracks=read_subtitle_tracks(
                        video_info.subtitles,
                        video_info.automatic_captions,
                        self.subtitle_downloader,
                        hosts=SUBTITLE_HOSTS,
                    ),
                )
            ],
            duration=video_info.duration,
            view_count=video_info.view_count,
            comment_count=video_info.comment_count,
            tags=video_info.tags,
            like_count=video_info.like_count,
            timestamp=video_info.timestamp,
            url=video_info.webpage_url or f"https://{url}",
        )

    async def _fetch_author_info(self, channel_id: str):
        url = f"{self.BASE_URL}/youtubei/v1/browse?prettyPrint=false"
        payload = {
            "context": {
                "client": {
                    "hl": "zh-HK",
                    "gl": "US",
                    "deviceMake": "Apple",
                    "deviceModel": "",
                    "clientName": "WEB",
                    "clientVersion": "2.20251002.00.00",
                    "osName": "Macintosh",
                    "osVersion": "10_15_7",
                },
                "user": {"lockedSafetyMode": False},
                "request": {
                    "useSsl": True,
                    "internalExperimentFlags": [],
                    "consistencyTokenJars": [],
                },
            },
            "browseId": channel_id,
        }
        async with self.session.post(
            url,
            json=payload,
            headers=self.headers,
            proxy=self.proxy,
        ) as resp:
            if resp.status >= 400:
                raise ClientError(f"YouTube browse API {resp.status} {resp.reason}")
            browse = msgspec.json.decode(await resp.read(), type=BrowseResponse)

        return Author(
            browse.name,
            avatar=self.downloader.download(browse.avatar_url, default_suffix=".jpg")
            if browse.avatar_url
            else None,
            description=browse.description,
            source_id=channel_id or None,
            profile_url=f"{self.BASE_URL}/channel/{channel_id}"
            if re.fullmatch(r"[\w-]+", channel_id, re.ASCII)
            else None,
        )


class Thumbnail(Struct):
    url: str


class AvatarInfo(Struct):
    thumbnails: list[Thumbnail]


class ChannelMetadataRenderer(Struct):
    title: str
    description: str
    avatar: AvatarInfo


class Metadata(Struct):
    channelMetadataRenderer: ChannelMetadataRenderer


class Avatar(Struct):
    thumbnails: list[Thumbnail]


class BrowseResponse(Struct):
    metadata: Metadata

    @property
    def name(self) -> str:
        return self.metadata.channelMetadataRenderer.title

    @property
    def avatar_url(self) -> str | None:
        thumbnails = self.metadata.channelMetadataRenderer.avatar.thumbnails
        return thumbnails[0].url if thumbnails else None

    @property
    def description(self) -> str:
        return self.metadata.channelMetadataRenderer.description

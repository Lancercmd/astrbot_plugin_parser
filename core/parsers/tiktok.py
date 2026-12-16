import re
from html import unescape
from typing import Any, ClassVar

from aiohttp import ClientError

from ..config import PluginConfig
from ..constants import COMMON_HEADER
from ..downloaders import AiohttpDownloader, YtDlpDownloader
from ..models import Author, ImageContent, ParseResult, Platform, VideoContent
from ..utils.cookie import CookieJar
from ..utils.media_files import generate_file_name
from ..utils.redirect import resolve_redirect
from .base import BaseParser, handle


class TikTokParser(BaseParser):
    """TikTop 解析器"""

    platform: ClassVar[Platform] = Platform(name="tiktok", display_name="TikTok")
    BASE_URL: ClassVar[str] = "https://www.tiktok.com"
    VIDEO_CODECS: ClassVar[dict[str, str]] = {
        "AVC": "best[vcodec=h264]/best[vcodec^=avc]",
        "HEV": "best[vcodec=h265]/best[vcodec^=hev]/best[vcodec^=hvc]",
    }

    def __init__(self, config: PluginConfig):
        super().__init__(config)
        self.headers = COMMON_HEADER.copy()
        self.headers.update({"Origin": self.BASE_URL, "Referer": f"{self.BASE_URL}/"})
        self.mycfg = config.parser.tiktok
        codec_list = getattr(self.mycfg, "video_codec_list", None)
        formats = []
        if isinstance(codec_list, list):
            for codec in codec_list:
                if selector := self.VIDEO_CODECS.get(str(codec).strip().upper()):
                    formats.append(selector)
        self.video_format = f"{'/'.join(formats) or self.VIDEO_CODECS['AVC']}/best"
        self.cookiejar = CookieJar(config, self.mycfg, "tiktok.com")
        self.downloader = AiohttpDownloader(
            config, headers=self.headers, proxy=self.proxy
        )
        self._resources.push_async_callback(self.downloader.close)
        self.ytdlp = YtDlpDownloader(
            config, headers=self.headers, proxy=self.proxy or None
        )

    async def _fetch_tikwm_data(self, url: str) -> dict[str, Any]:
        try:
            async with self.session.get(
                "https://www.tikwm.com/api/", params={"url": url}
            ) as resp:
                resp.raise_for_status()
                response = await resp.json()
        except (ClientError, TimeoutError, ValueError):
            return {}
        if isinstance(response, dict) and response.get("code") == 0:
            data = response.get("data")
            if isinstance(data, dict):
                return data
        return {}

    def _build_author(self, data: dict[str, Any], fallback_name: str = "") -> Author:
        author = data.get("author")
        if not isinstance(author, dict):
            author = {}
        avatar_url = author.get("avatar")
        return Author(
            name=author.get("nickname")
            or fallback_name
            or author.get("unique_id")
            or "TikTok User",
            avatar=self.downloader.download(avatar_url, default_suffix=".jpg")
            if isinstance(avatar_url, str)
            and avatar_url.startswith(("https://", "http://"))
            else None,
        )

    def _parse_photo(self, url: str, data: dict[str, Any]) -> ParseResult | None:
        images = data.get("images")
        if not isinstance(images, list) or not images:
            return None
        return self.result(
            title=unescape(data.get("title", "TikTok 图文") or "").strip(),
            author=self._build_author(data),
            contents=[
                ImageContent(
                    self.downloader.download(url=img_url, default_suffix=".jpg")
                )
                for img_url in images
            ],
            timestamp=data.get("create_time", 0),
            url=url,
        )

    @handle("tiktok.com", r"(www|vt|vm)\.tiktok\.com/[A-Za-z0-9._?%&+\-=/#@]*")
    async def _parse(self, searched: re.Match[str]):
        # 从匹配对象中获取原始URL
        url, prefix = searched.group(0), searched.group(1)

        if not url.startswith("http"):
            url = f"https://{url}"

        # 修复点：只要是 vt/vm 短链或包含 /t/ 路径的分享短链，一律先还原为最终跳转后的长链接
        if prefix in ("vt", "vm") or "/t/" in url:
            redirected_url = await resolve_redirect(
                self.session,
                url,
                proxy=self.proxy,
                retries=self.cfg.network.download_retry_times,
            )
            if redirected_url:
                url = redirected_url

        tikwm_data = None
        if "/photo/" in url:
            tikwm_data = await self._fetch_tikwm_data(url)
            if photo_result := self._parse_photo(url, tikwm_data):
                return photo_result

        try:
            video_info = await self.ytdlp.extract_info(
                url, cookiefile=self.cookiejar.cookie_file, format=self.video_format
            )
        except Exception:
            if tikwm_data is None:
                tikwm_data = await self._fetch_tikwm_data(url)
            if photo_result := self._parse_photo(url, tikwm_data):
                return photo_result
            raise

        if tikwm_data is None:
            tikwm_data = await self._fetch_tikwm_data(url)
        author = self._build_author(tikwm_data, video_info.channel)
        cover = self.downloader.download(
            url=video_info.thumbnail, default_suffix=".jpg"
        )
        cache_key = f"{url}#{self.video_format}"
        video = self.ytdlp.download(
            url,
            file_name=f"tiktok-{generate_file_name(cache_key, '.mp4')}",
            cookiefile=self.cookiejar.cookie_file,
            format=self.video_format,
        )
        video.url = video_info.url

        width, height = video_info.width, video_info.height
        dimensions = (
            (width, height)
            if width is not None and height is not None and min(width, height) > 0
            else None
        )
        return self.result(
            title=video_info.title,
            author=author,
            contents=[
                VideoContent(
                    video,
                    cover,
                    duration=video_info.duration,
                    title=video_info.title,
                    dimensions=dimensions,
                    size=video_info.size,
                    format="mp4",
                )
            ],
            timestamp=video_info.timestamp,
            url=video_info.webpage_url or url,
        )

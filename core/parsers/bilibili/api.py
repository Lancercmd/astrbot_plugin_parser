"""Bilibili API access shared by parser features."""

from __future__ import annotations

import asyncio
import html
import json
import re
from collections.abc import Callable
from typing import Any
from urllib.parse import quote

from aiohttp import ClientSession
from bilibili_api.video import Video

from astrbot.api import logger

from ...downloaders import AiohttpDownloader
from ...models import Author, ImageContent, Platform, Post
from ...utils.counts import parse_count
from ...utils.time import parse_duration
from .common import WEB_BASE_URL
from .login import BilibiliLogin


class BilibiliApiClient:
    """Provide Bilibili search and video API operations."""

    def __init__(
        self,
        session_provider: Callable[[], ClientSession],
        login: BilibiliLogin,
        headers: dict[str, str],
        retry_times: int,
        *,
        platform: Platform,
        downloader: AiohttpDownloader,
    ) -> None:
        self._session_provider = session_provider
        self.login = login
        self.headers = headers
        self.retry_times = max(1, retry_times)
        self.search_api = "https://api.bilibili.com/x/web-interface/search/type"
        self._search_ready = False
        self.platform = platform
        self.downloader = downloader

    @property
    def session(self) -> ClientSession:
        """Return the parser-owned HTTP session."""
        return self._session_provider()

    async def search_videos(
        self, keyword: str, *, page: int = 1, count: int = 10
    ) -> list[Post]:
        """Search Bilibili videos and normalize the result items.

        Args:
            keyword: Search phrase.
            page: One-based result page.
            count: Requested batch size. Bilibili returns its default page size.

        Returns:
            Normalized Bilibili video search results.
        """
        if count < 1:
            return []
        params = {"search_type": "video", "keyword": keyword, "page": page}
        headers = dict(self.headers)
        headers["Referer"] = f"https://search.bilibili.com/all?keyword={quote(keyword)}"

        for attempt in range(1, self.retry_times + 1):
            try:
                await self._prepare_search_session(keyword)
                async with self.session.get(
                    self.search_api, params=params, headers=headers
                ) as response:
                    response.raise_for_status()
                    body = await response.text()
                    data = self._parse_search_response(
                        body, response.headers.get("content-type")
                    )
            except Exception as exc:
                self._search_ready = False
                logger.warning(
                    "Bilibili search failed (%s/%s): %s",
                    attempt,
                    self.retry_times,
                    exc,
                )
                if attempt < self.retry_times:
                    await asyncio.sleep(attempt)
                continue

            if data.get("code") != 0:
                logger.warning(
                    "Bilibili search returned code=%s message=%s",
                    data.get("code"),
                    data.get("message"),
                )
                if attempt < self.retry_times:
                    await asyncio.sleep(attempt)
                continue

            response_data = data.get("data")
            rows = (
                response_data.get("result", [])
                if isinstance(response_data, dict)
                else []
            )
            if not isinstance(rows, list):
                return []
            results = []
            for row in rows:
                if not isinstance(row, dict):
                    continue
                if video_id := str(row.get("bvid") or "").strip():
                    cover = str(row.get("pic") or "").strip()
                    mid = parse_count(row.get("mid"))
                    if cover.startswith("//"):
                        cover = "https:" + cover
                    results.append(
                        Post(
                            platform=self.platform,
                            contents=None,
                            source_id=video_id,
                            title=self._plain_text(row.get("title")),
                            url=str(
                                row.get("arcurl") or f"{WEB_BASE_URL}/video/{video_id}"
                            ),
                            cover=ImageContent(
                                self.downloader.download(
                                    cover,
                                    default_suffix=".jpg",
                                    headers={
                                        **self.headers,
                                        "Referer": "https://search.bilibili.com",
                                    },
                                )
                            )
                            if cover
                            else None,
                            author=Author(
                                author,
                                source_id=str(mid) if mid else None,
                                profile_url=f"https://space.bilibili.com/{mid}"
                                if mid
                                else None,
                            )
                            if (author := str(row.get("author") or "").strip())
                            else None,
                            duration=parse_duration(row.get("duration")),
                            view_count=parse_count(row.get("play")),
                            favorite_count=parse_count(row.get("favorites")),
                        )
                    )
            return results

        return []

    async def create_video(
        self, *, bvid: str | None = None, avid: int | None = None
    ) -> Video:
        """Create a bilibili-api video object with the current login credential.

        Args:
            bvid: Bilibili video identifier.
            avid: Numeric Bilibili video identifier.

        Raises:
            ValueError: Neither identifier was supplied.
        """
        credential = await self.login.credential
        if avid:
            return Video(aid=avid, credential=credential)
        if bvid:
            return Video(bvid=bvid, credential=credential)
        raise ValueError("Either bvid or avid must be provided")

    async def get_video_info(self, video: Video) -> dict[str, Any]:
        """Fetch metadata for a Bilibili video.

        Args:
            video: Video object created by bilibili-api.

        Returns:
            Raw video metadata returned by bilibili-api.
        """
        return await video.get_info()

    async def get_download_url_data(self, video: Video, page_index: int) -> dict:
        """Fetch and normalize download metadata for a video page.

        Args:
            video: Video object created by bilibili-api.
            page_index: Zero-based page index.

        Returns:
            Download metadata with normalized video codec labels.
        """
        data = await video.get_download_url(page_index=page_index)
        for video_data in data.get("dash", {}).get("video", []):
            codecs = video_data.get("codecs", "")
            if isinstance(codecs, str) and codecs.startswith("hvc1"):
                video_data["codecs"] = f"hev,{codecs}"
        return data

    async def _prepare_search_session(self, keyword: str) -> None:
        """Warm the Bilibili web session before querying its search endpoint.

        Args:
            keyword: Search phrase used to build the referer URL.
        """
        if self._search_ready:
            return
        headers = dict(self.headers)
        headers["Referer"] = f"https://search.bilibili.com/all?keyword={quote(keyword)}"
        async with self.session.get(WEB_BASE_URL, headers=headers) as response:
            response.raise_for_status()
            await response.read()
        self._search_ready = True

    @staticmethod
    def _parse_search_response(body: str, content_type: str | None) -> dict[str, Any]:
        if (
            content_type and "json" in content_type.lower()
        ) or body.lstrip().startswith("{"):
            value = json.loads(body)
            if isinstance(value, dict):
                return value
        preview = " ".join(body.strip().split())[:160]
        raise ValueError(
            "Unexpected Bilibili search response content type: "
            f"{content_type or 'unknown'}; preview={preview}"
        )

    @staticmethod
    def _plain_text(value: Any) -> str:
        return html.unescape(re.sub(r"<[^>]+>", "", str(value or "")))

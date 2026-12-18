"""Preview public Steam store applications."""

import json
from contextlib import suppress
from functools import partial
from pathlib import Path
from re import Match
from typing import ClassVar
from urllib.parse import urlsplit

from aiohttp import ClientError
from bs4 import BeautifulSoup

from ..config import PluginConfig
from ..downloaders import AiohttpDownloader, YtDlpDownloader
from ..exception import ContentUnavailableError, ParseException
from ..models import (
    Author,
    Comment,
    Content,
    ImageContent,
    MediaSource,
    ParseResult,
    Platform,
    SendGroup,
    TextContent,
    VideoContent,
)
from ..utils.comments import fetch_comment_json, parse_comment_count
from ..utils.url import is_trusted_https_url
from ..utils.webpage import fetch_public_page
from .base import BaseParser, handle


class SteamParser(BaseParser):
    """Show game metadata, screenshots, a trailer, and player reviews."""

    platform: ClassVar[Platform] = Platform("steam", "Steam")
    STORE_HOST = "store.steampowered.com"
    CDN_DOMAINS = ("steamstatic.com", "steamcdn-a.akamaihd.net")

    def __init__(self, config: PluginConfig):
        super().__init__(config)
        self.downloader = AiohttpDownloader(config, proxy=self.proxy)
        self._resources.push_async_callback(self.downloader.close)
        self.ytdlp = YtDlpDownloader(config, proxy=self.proxy)

    @handle(
        "store.steampowered.com/app/",
        r"(?<![\w.@/-])https?://store\.steampowered\.com/app/([1-9]\d{0,9})"
        r"(?:/[\w%.-]+)?/?(?=$|[\s?#<>\])，。！？])",
    )
    async def _parse_app(self, searched: Match[str]) -> ParseResult:
        """Fetch public store details and defer screenshot and trailer downloads.

        Args:
            searched: The matched Steam store URL.

        Returns:
            The public store preview and deferred media.
        """
        app_id = searched[1]
        url = f"https://{self.STORE_HOST}/app/{app_id}/"
        payload, _ = await fetch_public_page(
            self.session,
            f"https://{self.STORE_HOST}/api/appdetails/?appids={app_id}&l=schinese&cc=cn",
            (self.STORE_HOST,),
        )
        entry = json.loads(payload).get(app_id) or {}
        app = entry.get("data") or {}
        if not entry.get("success") or str(app.get("steam_appid")) != app_id:
            raise ContentUnavailableError("Steam 商店未公开提供该应用的信息")

        header_image = app.get("header_image") or ""
        images = dict.fromkeys(
            [
                header_image,
                *(shot.get("path_full") for shot in app.get("screenshots", [])[:4]),
            ]
        )
        contents: list[Content] = [
            ImageContent(self.downloader.download(image, default_suffix=".jpg"))
            for image in images
            if isinstance(image, str) and is_trusted_https_url(image, self.CDN_DOMAINS)
        ]
        for movie in app.get("movies") or []:
            mp4 = movie.get("mp4") or {}
            direct = mp4.get("max") or mp4.get("480") or ""
            hls = movie.get("hls_h264") or ""
            if is_trusted_https_url(direct, self.CDN_DOMAINS):
                source = self.downloader.download(direct, default_suffix=".mp4")
            elif is_trusted_https_url(hls, self.CDN_DOMAINS):
                # Steam provides a master playlist with separate video and audio.
                source = self.ytdlp.download_video_relaxed(
                    hls, format="bv*[height<=720]+ba/b[height<=720]/b"
                )
            else:
                continue
            cover_url = movie.get("thumbnail") or ""
            contents.append(
                VideoContent(
                    source,
                    title=movie.get("name") or "",
                    cover=self.downloader.download(cover_url, default_suffix=".jpg")
                    if is_trusted_https_url(cover_url, self.CDN_DOMAINS)
                    else None,
                )
            )
            break

        description = BeautifulSoup(
            app.get("short_description") or "", "html.parser"
        ).get_text(" ", strip=True)
        release = (app.get("release_date") or {}).get("date")
        price = (
            "免费"
            if app.get("is_free")
            else (app.get("price_overview") or {}).get("final_formatted")
        )
        details = [
            description,
            f"发行日期 {release}" if release else "",
            f"价格 {price}" if price else "",
        ]
        developers = "、".join(app.get("developers") or [])
        comments = []
        comment_count = None
        limit = self.cfg.rules.max_comments or 0
        if limit > 0:
            payload = await fetch_comment_json(
                self.session,
                "https://api.steampowered.com/IUserReviewsService/GetAppReviews/v1/",
                params={
                    "appid": app_id,
                    "filter": 1,  # Recent
                    "languages[0]": "schinese",
                    "purchase_type": 0,  # All purchases
                    "num_per_page": min(limit, 100),
                },
            )
            if isinstance(response := payload.get("response"), dict):
                if isinstance(reviews := response.get("reviews"), list):
                    comments = [
                        review
                        for row in reviews[:limit]
                        if (review := self._read_review(row)) is not None
                    ]
                if isinstance(summary := response.get("query_summary"), dict):
                    comment_count = parse_comment_count(summary.get("total_reviews"))
        result = self.result(
            url=url,
            title=app["name"],
            author=Author(
                developers,
                avatar=MediaSource(
                    partial(self._load_developer_avatar, url, header_image)
                ),
            )
            if developers
            else None,
            text="\n".join(filter(None, details)),
            contents=contents,
            comments=comments,
            comment_count=comment_count,
        )
        if contents and not self.cfg.send.render_card:
            summary = "\n".join(part for part in (result.header, result.text) if part)
            result.send_groups = [SendGroup(contents=[TextContent(summary), *contents])]
        return result

    async def _load_developer_avatar(self, url: str, header_image: str) -> Path:
        developer_avatar = ""
        game_icon = ""
        with suppress(ClientError, TimeoutError, ParseException):
            page, _ = await fetch_public_page(
                self.session, f"{url}?l=schinese&cc=cn", (self.STORE_HOST,)
            )
            store = BeautifulSoup(page, "html.parser")
            if icon := store.select_one(".apphub_AppIcon img[src]"):
                game_icon = icon.get("src", "")

            for link in store.select("#developers_list a[href]"):
                profile_url = str(link["href"])
                if profile_url.startswith(("/developer/", "/curator/")):
                    profile_url = f"https://{self.STORE_HOST}{profile_url}"
                if not is_trusted_https_url(profile_url, (self.STORE_HOST,)):
                    continue
                if not urlsplit(profile_url).path.startswith(
                    ("/developer/", "/curator/")
                ):
                    continue
                profile, _ = await fetch_public_page(
                    self.session, profile_url, (self.STORE_HOST,)
                )
                if avatar := BeautifulSoup(profile, "html.parser").select_one(
                    "img.curator_avatar[src]"
                ):
                    developer_avatar = avatar.get("src", "")
                break

        for image in dict.fromkeys((developer_avatar, game_icon, header_image)):
            if isinstance(image, str) and is_trusted_https_url(image, self.CDN_DOMAINS):
                with suppress(ClientError, TimeoutError, ParseException):
                    return await self.downloader.download(image, default_suffix=".jpg")
        raise ContentUnavailableError("Steam avatar is unavailable")

    @staticmethod
    def _read_review(row: object) -> Comment | None:
        match row:
            case {"review": str(content)} if text := content.strip():
                pass
            case _:
                return None

        match row.get("voted_up"):
            case True:
                text = f"推荐\n{text}"
            case False:
                text = f"不推荐\n{text}"

        replies = ()
        if isinstance(response := row.get("developer_response"), str) and (
            reply := response.strip()
        ):
            replies = (
                Comment(
                    author="开发者",
                    text=reply,
                    timestamp=parse_comment_count(row.get("timestamp_dev_responded")),
                ),
            )
        return Comment(
            author="Steam 用户",
            text=text,
            timestamp=parse_comment_count(row.get("timestamp_created")),
            like_count=parse_comment_count(row.get("votes_up")),
            reply_count=parse_comment_count(row.get("comment_count")),
            replies=replies,
        )

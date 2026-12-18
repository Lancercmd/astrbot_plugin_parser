"""Parse public WeChat Official Account articles and picture posts."""

from datetime import datetime
from html import unescape
from re import Match, fullmatch, search, sub
from typing import ClassVar
from urllib.parse import parse_qs, urljoin, urlsplit

import json5
from bs4 import BeautifulSoup
from bs4.element import Comment, NavigableString, Tag

from ..config import PluginConfig
from ..downloaders import AiohttpDownloader
from ..exception import ContentUnavailableError, VerificationRequiredError
from ..models import (
    Author,
    Content,
    ImageContent,
    ParseResult,
    Platform,
    SendGroup,
    TextContent,
    VideoContent,
)
from ..utils.url import is_trusted_https_url
from ..utils.webpage import read_page_body
from .base import BaseParser, handle


class WeChatArticleParser(BaseParser):
    """Extract public article text and media in their original order."""

    platform: ClassVar[Platform] = Platform("wechat_article", "微信公众号")
    IMAGE_DOMAINS = ("qpic.cn", "qlogo.cn", "mmbiz.qlogo.cn", "weixin.qq.com")
    VIDEO_HOSTS = ("mpvideo.qpic.cn",)
    USER_AGENT = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    )

    def __init__(self, config: PluginConfig):
        super().__init__(config)
        self.downloader = AiohttpDownloader(config, proxy=self.proxy)
        self._resources.push_async_callback(self.downloader.close)
        self.video_downloader = AiohttpDownloader(
            config, proxy=self.proxy, trusted_hosts=self.VIDEO_HOSTS
        )
        self._resources.push_async_callback(self.video_downloader.close)
        self.video_resolution_limit = {
            "270": 270,
            "480": 480,
            "720": 720,
            "1080": 1080,
        }.get(getattr(config.parser.wechat_article, "video_quality", None), 720)

    async def _fetch_article_html(self, url: str) -> str:
        """Request the public article with desktop browser headers.

        Args:
            url: HTTPS URL of the article.

        Returns:
            The decoded article HTML.

        Raises:
            ContentUnavailableError: The URL is unsupported or the article is unavailable.
            VerificationRequiredError: WeChat redirects to its verification page.
            ClientResponseError: The response has an unexpected HTTP status.
        """
        domains = ("mp.weixin.qq.com",)
        if not is_trusted_https_url(url, domains):
            raise ContentUnavailableError("公众号文章链接无效")
        headers = {
            "Accept": (
                "text/html,application/xhtml+xml,application/xml;q=0.9,"
                "image/avif,image/webp,*/*;q=0.8"
            ),
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Referer": url,
            "User-Agent": self.USER_AGENT,
        }
        async with self.session.get(
            url, headers=headers, allow_redirects=False
        ) as response:
            if 300 <= response.status < 400:
                destination = urljoin(url, response.headers.get("Location", ""))
                if not is_trusted_https_url(destination, domains):
                    raise ContentUnavailableError("网页跳转到不受支持的地址")
                if urlsplit(destination).path == "/mp/wappoc_appmsgcaptcha":
                    raise VerificationRequiredError("微信公众号要求在官方页面完成验证")
                raise ContentUnavailableError(
                    "公众号文章链接发生跳转，请使用最终文章链接"
                )
            if response.status in {404, 410}:
                raise ContentUnavailableError("网页不存在或已下架")
            response.raise_for_status()
            body = await read_page_body(response)
            return body.decode(response.charset or "utf-8", errors="replace")

    def _video_content(self, variants: list, article_url: str) -> VideoContent | None:
        best = None
        best_resolution = (0, 0)
        for variant in variants:
            if not isinstance(variant, dict):
                continue
            source = variant.get("url")
            if not isinstance(source, str):
                continue
            video_url = unescape(source).strip()
            if video_url.startswith(("//", "http://")):
                video_url = "https:" + video_url.removeprefix("http:")
            if (
                not is_trusted_https_url(video_url, self.VIDEO_HOSTS)
                or urlsplit(video_url).hostname not in self.VIDEO_HOSTS
            ):
                continue
            try:
                width = int(variant["width"])
                height = int(variant["height"])
                size = int(variant["filesize"])
                duration = float(variant["duration"])
            except (KeyError, TypeError, ValueError, OverflowError):
                continue
            short_edge = min(width, height)
            if not (
                0 < short_edge <= self.video_resolution_limit
                and 0 < size <= self.cfg.max_size
                and 0 <= duration <= self.cfg.max_duration
            ):
                continue
            resolution = (short_edge, width * height)
            if resolution > best_resolution:
                best = (video_url, width, height, size, duration)
                best_resolution = resolution
        if best is None:
            return None
        video_url, width, height, size, duration = best
        return VideoContent(
            self.video_downloader.download(
                video_url,
                default_suffix=".mp4",
                headers={"Referer": article_url, "User-Agent": self.USER_AGENT},
            ),
            dimensions=(width, height),
            size=size,
            duration=duration,
            format="mp4",
        )

    def _article_contents(
        self, body: Tag, url: str, videos: dict[str, list]
    ) -> list[Content]:
        for node in body.select("script, style, noscript"):
            node.decompose()
        contents: list[Content] = []
        text_parts: list[str] = []
        for node in body.descendants:
            if isinstance(node, NavigableString) and not isinstance(node, Comment):
                text_parts.append(str(node))
            if not isinstance(node, Tag):
                continue
            media: ImageContent | VideoContent | None = None
            if node.name == "img":
                source = (
                    node.get("data-src") or node.get("data-original") or node.get("src")
                )
                image_url = urljoin(url, source) if isinstance(source, str) else ""
                if not is_trusted_https_url(image_url, self.IMAGE_DOMAINS):
                    continue
                media = ImageContent(
                    self.downloader.download(
                        image_url, default_suffix=".jpg", headers={"Referer": url}
                    )
                )
            elif node.name == "iframe":
                video_id = node.get("data-mpvid")
                if isinstance(video_id, str) and video_id in videos:
                    media = self._video_content(videos[video_id], url)
            elif node.name in {
                "p",
                "div",
                "section",
                "li",
                "br",
                "blockquote",
            }:
                text_parts.append("\n")
            if media is not None:
                if text := "".join(text_parts).strip():
                    contents.append(TextContent(text))
                text_parts.clear()
                contents.append(media)
        if text := "".join(text_parts).strip():
            contents.append(TextContent(text))
        return contents

    def _article_data(self, page: BeautifulSoup) -> dict[str, object] | None:
        # Quoted strings can contain the same characters as the assignment terminator.
        quoted = r"'(?:[^'\\]|\\[\s\S])*'" r'|"(?:[^"\\]|\\[\s\S])*"'
        for script in page.find_all("script"):
            source = script.string or ""
            if "window.cgiDataNew" not in source:
                continue
            match = search(
                rf"""\bwindow\.cgiDataNew\s*=\s*(\{{(?:{quoted}|[^'";])*?\}})\s*;""",
                source,
            )
            if match is None:
                continue
            # WeChat writes some numeric values as quoted strings multiplied by one.
            data = sub(rf"({quoted})(?:\s*\*\s*1\b)?", r"\1", match[1])
            try:
                article_data = json5.loads(data)
            except (ValueError, RecursionError) as exc:
                raise ContentUnavailableError("微信公众号图片帖数据无效") from exc
            if isinstance(article_data, dict):
                return article_data
        return None

    @handle(
        "mp.weixin.qq.com/s",
        r"(?<![\w.@/-])https?://mp\.weixin\.qq\.com/s"
        r"""(?:/[A-Za-z0-9_-]+(?:\?[^\s<>"'，。！？]*)?|\?[^\s<>"'，。！？]+)""",
    )
    async def _parse_article(self, searched: Match[str]) -> ParseResult:
        url = "https://" + searched.group(0).split("://", 1)[1]
        parsed = urlsplit(url)
        if parsed.path == "/s" and "__biz" not in parse_qs(parsed.query):
            raise ContentUnavailableError("公众号文章链接缺少文章标识")
        html = await self._fetch_article_html(url)
        page = BeautifulSoup(html, "html.parser")
        is_picture_post = page.select_one("body.page_share_img") is not None
        title = page.select_one("#activity-name")
        meta_title = page.find("meta", property="og:title")
        fallback = meta_title.get("content") if meta_title else None
        author = page.select_one("#js_name")
        title_text = title.get_text(strip=True) if title else str(fallback or "")
        author_name = author.get_text(strip=True) if author else None
        if is_picture_post:
            picture_post = self._article_data(page)
            if picture_post is None:
                raise ContentUnavailableError("微信公众号图片帖数据不可访问")
            contents: list[Content] = []
            pictures = picture_post.get("picture_page_info_list")
            if isinstance(pictures, list):
                for picture in pictures:
                    source = (
                        picture.get("cdn_url") if isinstance(picture, dict) else None
                    )
                    if not isinstance(source, str):
                        continue
                    image_url = unescape(source).strip()
                    if image_url.startswith(("//", "http://")):
                        image_url = "https:" + image_url.removeprefix("http:")
                    if not is_trusted_https_url(image_url, self.IMAGE_DOMAINS):
                        continue
                    contents.append(
                        ImageContent(
                            self.downloader.download(
                                image_url,
                                default_suffix=".jpg",
                                headers={"Referer": url},
                            )
                        )
                    )
            if not contents:
                raise ContentUnavailableError("微信公众号图片帖没有可访问的图片")
            if isinstance(caption := picture_post.get("content_noencode"), str):
                if caption := unescape(caption).strip():
                    contents.append(TextContent(caption))
            if not title_text and isinstance(
                post_title := picture_post.get("title"), str
            ):
                title_text = unescape(post_title).strip()
            if not author_name and isinstance(
                nickname := picture_post.get("nick_name"), str
            ):
                author_name = unescape(nickname).strip()
            seconds = str(picture_post.get("create_timestamp", ""))
            timestamp = int(seconds) if fullmatch(r"[0-9]{1,10}", seconds) else 0
        else:
            body = page.select_one("#js_content")
            if body is None:
                raise ContentUnavailableError("微信公众号文章正文不可访问")
            videos = {}
            if body.select_one("iframe[data-mpvid]"):
                try:
                    article_data = self._article_data(page)
                except ContentUnavailableError:
                    article_data = None
                video_infos = (article_data or {}).get("video_page_infos")
                if isinstance(video_infos, list):
                    for video in video_infos:
                        if not isinstance(video, dict):
                            continue
                        video_id = video.get("video_id")
                        variants = video.get("mp_video_trans_info")
                        if isinstance(video_id, str) and isinstance(variants, list):
                            videos[video_id] = variants
            contents = self._article_contents(body, url, videos)
            if not contents:
                raise ContentUnavailableError("微信公众号文章正文为空")
            scripts = "\n".join(
                script.string or "" for script in page.find_all("script")
            )
            published = search(
                r"""\bvar\s+ct\s*=\s*(?P<quote>["']?)(?P<seconds>[0-9]{1,10})"""
                r"""(?P=quote)(?=\s*(?:;|$))""",
                scripts,
            )
            timestamp = int(published["seconds"]) if published else 0

            if getattr(self.cfg.parser.wechat_article, "show_cover", None) is not False:
                meta_cover = page.select_one('meta[property="og:image"]')
                script_cover = search(
                    r"""\bvar\s+msg_cdn_url\s*=\s*(["'])(.*?)\1""", scripts
                )
                for source in (
                    meta_cover.get("content") if meta_cover else None,
                    unescape(script_cover[2]).replace(r"\/", "/")
                    if script_cover
                    else None,
                ):
                    if not isinstance(source, str):
                        continue
                    cover_url = source.strip()
                    if cover_url.startswith("//"):
                        cover_url = f"https:{cover_url}"
                    if not is_trusted_https_url(cover_url, self.IMAGE_DOMAINS):
                        continue
                    if not any(
                        isinstance(item, ImageContent) and item.url == cover_url
                        for item in contents
                    ):
                        contents.insert(
                            0,
                            ImageContent(
                                self.downloader.download(
                                    cover_url,
                                    default_suffix=".jpg",
                                    headers={"Referer": url},
                                )
                            ),
                        )
                    break

        title_text = title_text or "微信公众号文章"
        header = title_text
        if timestamp:
            published_at = datetime.fromtimestamp(timestamp, self.cfg.timezone)
            header += f"\n发布时间：{published_at:%Y-%m-%d %H:%M:%S}"

        return self.result(
            url=url,
            title=title_text,
            author=Author(author_name) if author_name is not None else None,
            timestamp=timestamp or None,
            text="\n".join(
                item.text for item in contents if isinstance(item, TextContent)
            ),
            contents=contents,
            send_groups=[
                SendGroup(contents=[TextContent(header), *contents], render_card=False)
            ],
        )

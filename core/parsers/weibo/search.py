"""Search public posts through Weibo's mobile endpoint."""

import asyncio
import re
from html import unescape
from time import time
from urllib.parse import urlencode

import msgspec
from aiohttp import ClientSession, ClientTimeout
from yarl import URL

from ...downloaders import AiohttpDownloader
from ...exception import LoginRequiredError, ParseException
from ...models import Author, ImageContent, Platform, Post
from ...utils.url import is_trusted_https_url
from ...utils.webpage import fetch_public_page, read_page_body

MOBILE_URL = "https://m.weibo.cn"
COVER_DOMAINS = ("sinaimg.cn", "weibocdn.com")
_SEARCH_URL = URL(f"{MOBILE_URL}/api/container/getIndex")
_VISITOR_HOST = "visitor.passport.weibo.cn"
_USER_AGENT = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 11_0 like Mac OS X) AppleWebKit/604.1.38 "
    "(KHTML, like Gecko) Version/11.0 Mobile/15A372 Safari/604.1"
)


class WeiboSearch:
    """Keep reusable visitor cookies isolated from the parser's account session."""

    def __init__(self, *, proxy: str | None, timeout: int | None) -> None:
        self._proxy = proxy
        self._timeout = ClientTimeout(total=timeout)
        self._session: ClientSession | None = None
        self._visitor_lock = asyncio.Lock()
        self._visitor_generation = 0

    async def close(self) -> None:
        """Close the visitor HTTP session when the parser is unloaded."""
        if self._session is not None:
            await self._session.close()

    async def search(
        self,
        keyword: str,
        *,
        page: int,
        platform: Platform,
        downloader: AiohttpDownloader,
        account_session: ClientSession | None = None,
        account_cookies: list[tuple[str, str]] | None = None,
    ) -> list[Post]:
        """Return one page of matching posts as parser search candidates.

        Args:
            keyword: Search terms.
            page: One-based page number on Weibo.
            platform: The platform recorded on the returned posts.
            downloader: The parser's downloader for search covers.
            account_session: Parser session for requests with account credentials.
            account_cookies: Configured Weibo credentials for authenticated pages.

        Returns:
            Distinct posts in the order returned by Weibo.

        Raises:
            LoginRequiredError: Weibo requires a signed-in account for the page.
            ParseException: Weibo returned an invalid or unsuccessful response.
        """
        referer = urlencode({"containerid": f"100103type=1&q={keyword}"})
        headers = {
            "User-Agent": _USER_AGENT,
            "Accept": "application/json, text/plain, */*",
            "X-Requested-With": "XMLHttpRequest",
            "Referer": f"{MOBILE_URL}/p/searchall?{referer}",
        }
        params = {"containerid": f"100103type=61&q={keyword}&t=0"}
        if page > 1:
            params["page"] = str(page)

        if account_session is None:
            if page > 1:
                raise LoginRequiredError(
                    "Weibo requires login to search beyond the first page"
                )
            if self._session is None:
                self._session = ClientSession(proxy=self._proxy, timeout=self._timeout)
            session = self._session
            generation = await self._ensure_visitor(session)
        else:
            session = account_session
            generation = None

        while True:
            async with session.get(
                _SEARCH_URL,
                params=params,
                headers=headers,
                cookies=account_cookies,
                allow_redirects=False,
            ) as response:
                if response.status in (401, 403):
                    raise LoginRequiredError("Weibo rejected the search session")
                if response.status != 200:
                    raise ParseException(
                        f"Weibo search returned HTTP {response.status}"
                    )
                try:
                    payload = msgspec.json.decode(await read_page_body(response))
                except msgspec.DecodeError as exc:
                    raise ParseException("Weibo search returned invalid JSON") from exc
            if not isinstance(payload, dict):
                raise ParseException("Weibo search returned an invalid response")
            if payload.get("ok") != -100:
                break
            if generation is None:
                raise LoginRequiredError("Weibo requires login to search this page")
            await self._ensure_visitor(session, rejected_generation=generation)
            generation = None

        if payload.get("ok") != 1:
            raise ParseException("Weibo did not return search results")
        data = payload.get("data")
        cards = data.get("cards") if isinstance(data, dict) else None
        if not isinstance(cards, list):
            raise ParseException("Weibo search returned invalid result cards")

        results: dict[str, Post] = {}
        for card in cards:
            if isinstance(card, dict) and (
                result := _normalize_post(card.get("mblog"), platform, downloader)
            ):
                results.setdefault(result.source_id, result)
        return list(results.values())

    async def _ensure_visitor(
        self, session: ClientSession, *, rejected_generation: int | None = None
    ) -> int:
        async with self._visitor_lock:
            has_session = "SUB" in session.cookie_jar.filter_cookies(_SEARCH_URL)
            if has_session and rejected_generation != self._visitor_generation:
                return self._visitor_generation

            if rejected_generation == self._visitor_generation:
                session.cookie_jar.clear_domain("weibo.cn")
            # Weibo's visitor page issues the inputs for its anonymous session endpoint.
            page, _ = await fetch_public_page(
                session,
                f"{MOBILE_URL}/",
                ("m.weibo.cn", _VISITOR_HOST),
                headers={"User-Agent": _USER_AGENT},
            )
            version = re.search(r"&ver=(\d+)", page)
            request_id = re.search(r'request_id\s*=\s*"(\w+)"', page)
            if not version or not request_id:
                raise ParseException("Weibo did not return a visitor challenge")

            async with session.post(
                f"https://{_VISITOR_HOST}/visitor/genvisitor2",
                headers={"User-Agent": _USER_AGENT},
                data={
                    "cb": "visitor_gray_callback",
                    "ver": version[1],
                    "request_id": request_id[1],
                    "tid": "",
                    "from": "weibo",
                    "webdriver": "false",
                    "rid": str(int(time() * 1000)),
                    "return_url": f"{MOBILE_URL}/",
                },
                allow_redirects=False,
            ) as response:
                if (
                    response.status != 200
                    or "SUB" not in session.cookie_jar.filter_cookies(_SEARCH_URL)
                ):
                    raise ParseException("Weibo did not issue a visitor session")
            self._visitor_generation += 1
            return self._visitor_generation


def _normalize_post(
    post: object, platform: Platform, downloader: AiohttpDownloader
) -> Post | None:
    if not isinstance(post, dict):
        return None
    identifier = post.get("id") or post.get("mid") or post.get("bid")
    if not isinstance(identifier, str) and type(identifier) is not int:
        return None
    item_id = str(identifier)
    if not re.fullmatch(r"[A-Za-z0-9]+", item_id):
        return None

    text = post.get("text")
    title = ""
    if isinstance(text, str):
        text = re.sub(r"<br\s*/?>", " ", text, flags=re.IGNORECASE)
        title = " ".join(unescape(re.sub(r"<[^>]*>", "", text)).split())
    user = post.get("user")
    author = user.get("screen_name") if isinstance(user, dict) else ""
    cover = post.get("thumbnail_pic") or post.get("bmiddle_pic")
    page_info = post.get("page_info")
    if not cover and isinstance(page_info, dict):
        page_pic = page_info.get("page_pic")
        cover = page_pic.get("url") if isinstance(page_pic, dict) else None
    return Post(
        platform=platform,
        contents=None,
        source_id=item_id,
        title=title or "微博",
        url=f"{MOBILE_URL}/detail/{item_id}",
        author=Author(author) if isinstance(author, str) and author else None,
        cover=ImageContent(downloader.download(cover, default_suffix=".jpg"))
        if isinstance(cover, str) and is_trusted_https_url(cover, COVER_DOMAINS)
        else None,
    )

"""Search and normalize Kuaishou works over HTTP."""

import re
from urllib.parse import quote

import msgspec
from aiohttp import ClientSession
from yarl import URL

from ...downloaders import AiohttpDownloader
from ...exception import LoginRequiredError, ParseException, VerificationRequiredError
from ...models import Author, ImageContent, Platform, Post
from ...utils.comments import parse_comment_count
from ...utils.cookie import CookieJar, is_safe_cookie_value
from ...utils.url import is_trusted_https_url
from .sign import KuaishouSearchSigner

_WEB = "https://www.kuaishou.com"
_SEARCH_URL = _WEB + KuaishouSearchSigner.PATH
SHARE_PHOTO_URL = "https://m.gifshow.com/fw/photo/"
COVER_DOMAINS = ("kuaishou.com", "kwai.net", "yximgs.com", "kwimgs.com")


async def search_works(
    session: ClientSession,
    cookies: CookieJar,
    keyword: str,
    page: int,
    count: int,
    *,
    platform: Platform,
    downloader: AiohttpDownloader,
) -> list[Post]:
    """Fetch a page of matching works from the Kuaishou website.

    Args:
        session: Parser HTTP session with platform proxy and timeout settings.
        cookies: Parser cookie jar containing the configured website session.
        keyword: Search terms.
        page: One-based page number.
        count: Number of candidates to seek before stopping cursor requests.
        platform: The platform recorded on the returned posts.
        downloader: The parser's downloader for search covers.

    Returns:
        Normalized works in search order.

    Raises:
        LoginRequiredError: A website session is missing or has expired.
        VerificationRequiredError: Kuaishou asks the user to verify their session.
        ParseException: The website rejected the request or returned invalid data.
    """
    cookie_header = cookies.get_cookie_header_for_url(_SEARCH_URL)
    if not cookie_header:
        raise LoginRequiredError("Kuaishou work search requires a website Cookie")

    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "Origin": _WEB,
        "Referer": f"{_WEB}/search/video?searchKey={quote(keyword, safe='')}",
        "Cookie": cookie_header,
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
    }
    web_session = cookies.get(path=KuaishouSearchSigner.PATH, domain="www.kuaishou.com")
    if is_safe_cookie_value(web_token := web_session.get("kwfv1")):
        headers["kww"] = web_token

    signer = KuaishouSearchSigner()
    query = {"keyword": keyword, "page": "search", "webPageArea": "", "pcursor": ""}
    result_page = 1
    results: list[Post] = []
    seen: set[str] = set()
    visited_cursors: set[str] = set()
    search_session = ""
    while True:
        body = msgspec.json.encode(query)
        signature = signer.sign(body)
        url = URL(
            f"{_SEARCH_URL}?__NS_hxfalcon={signature}&caver={signer.VERSION}",
            encoded=True,
        )
        async with session.post(
            url, data=body, headers=headers, allow_redirects=False
        ) as response:
            if response.status in (401, 403):
                raise LoginRequiredError("Kuaishou rejected the website session")
            if response.status != 200:
                raise ParseException(f"Kuaishou search returned HTTP {response.status}")
            try:
                payload = msgspec.json.decode(await response.read())
            except msgspec.DecodeError as exc:
                raise ParseException("Kuaishou search returned invalid JSON") from exc
        if not isinstance(payload, dict):
            raise ParseException("Kuaishou search returned an invalid response")
        status = payload.get("result")
        if status in (109, 152016):
            raise LoginRequiredError("Kuaishou website session expired")
        if status == 400002:
            raise VerificationRequiredError(
                "Kuaishou requires interactive verification"
            )
        if status != 1:
            code = status if type(status) is int else "unknown"
            raise ParseException(f"Kuaishou search failed (result {code})")

        rows = payload.get("feeds") or payload.get("list") or []
        if not isinstance(rows, list):
            raise ParseException("Kuaishou search results have an invalid format")
        for work in rows:
            if result := _normalize_work(work, platform, downloader):
                if result.source_id not in seen:
                    seen.add(result.source_id)
                    results.append(result)
        if len(results) >= count:
            if result_page == page:
                return results
            result_page += 1
            results.clear()

        cursor = str(payload.get("pcursor") or "")
        search_session = str(payload.get("searchSessionId") or search_session)
        if not rows or not search_session or cursor in ("", "no_more", "-1"):
            break
        if cursor in visited_cursors:
            break
        visited_cursors.add(cursor)
        query = {
            "keyword": keyword,
            "pcursor": cursor,
            "searchSessionId": search_session,
        }
    return results if result_page == page else []


def _normalize_work(
    work: object, platform: Platform, downloader: AiohttpDownloader
) -> Post | None:
    if not isinstance(work, dict) or not isinstance(
        photo := work.get("photo", work), dict
    ):
        return None
    identifier = photo.get("id") or photo.get("photoId")
    if not isinstance(identifier, str) and type(identifier) is not int:
        return None
    item_id = str(identifier)
    if not re.fullmatch(r"[A-Za-z0-9]+", item_id):
        return None
    author = work.get("author")
    name = author.get("name") if isinstance(author, dict) else None
    cover = photo.get("coverUrl") or photo.get("coverUrls")
    if isinstance(cover, list) and cover:
        cover = cover[0].get("url") if isinstance(cover[0], dict) else cover[0]
    duration_ms = parse_comment_count(photo.get("duration"))
    return Post(
        platform=platform,
        contents=None,
        source_id=item_id,
        title=str(photo.get("caption") or photo.get("title") or "").strip()
        or "快手作品",
        url=f"{SHARE_PHOTO_URL}{item_id}",
        cover=ImageContent(downloader.download(cover, default_suffix=".jpg"))
        if isinstance(cover, str) and is_trusted_https_url(cover, COVER_DOMAINS)
        else None,
        author=Author(name)
        if isinstance(name, str) and (name := name.strip())
        else None,
        duration=duration_ms // 1000 if duration_ms is not None else None,
        view_count=parse_comment_count(photo.get("viewCount")),
    )

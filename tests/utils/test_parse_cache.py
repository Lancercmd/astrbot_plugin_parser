"""Test single-flight parse sharing and short-lived result reuse."""

import asyncio

import pytest

from data.plugins.astrbot_plugin_parser.core.utils.parse_cache import ParseCache


@pytest.mark.asyncio
async def test_concurrent_resolves_share_one_factory_call():
    cache: ParseCache[str] = ParseCache(ttl=300)
    calls = 0

    async def factory() -> str | None:
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.05)
        return "shared"

    first, second = await asyncio.gather(
        cache.resolve("key", factory),
        cache.resolve("key", factory),
    )
    assert first == second == "shared"
    assert calls == 1


@pytest.mark.asyncio
async def test_completed_result_is_reused_until_ttl_expires():
    cache: ParseCache[str] = ParseCache(ttl=300)
    calls = 0

    async def factory() -> str | None:
        nonlocal calls
        calls += 1
        return "value"

    assert await cache.resolve("key", factory) == "value"
    assert await cache.resolve("key", factory) == "value"
    assert calls == 1

    expires, _ = cache._entries["key"]
    cache._entries["key"] = (expires - 301, "value")
    assert await cache.resolve("key", factory) == "value"
    assert calls == 2


@pytest.mark.asyncio
async def test_zero_ttl_joins_in_flight_but_skips_reuse():
    cache: ParseCache[str] = ParseCache(ttl=0)
    calls = 0

    async def factory() -> str | None:
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.05)
        return "value"

    first, second = await asyncio.gather(
        cache.resolve("key", factory),
        cache.resolve("key", factory),
    )
    assert first == second == "value"
    assert calls == 1

    assert await cache.resolve("key", factory) == "value"
    assert calls == 2


@pytest.mark.asyncio
async def test_failures_are_shared_but_not_cached():
    cache: ParseCache[str] = ParseCache(ttl=300)
    calls = 0

    async def factory() -> str | None:
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.05)
        if calls == 1:
            raise RuntimeError("boom")
        return "value"

    results = await asyncio.gather(
        cache.resolve("key", factory),
        cache.resolve("key", factory),
        return_exceptions=True,
    )
    assert all(isinstance(r, RuntimeError) for r in results)
    assert calls == 1

    assert await cache.resolve("key", factory) == "value"
    assert calls == 2

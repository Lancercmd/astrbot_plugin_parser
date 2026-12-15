"""Share concurrent parses of one resource and briefly reuse their results."""

from __future__ import annotations

import asyncio
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from typing import Generic, TypeVar

T = TypeVar("T")


class ParseCache(Generic[T]):
    """Coalesce concurrent parses of one key and reuse recent results.

    Callers of :meth:`resolve` for the same key share a single in-flight
    parse, so a burst of duplicate requests produces one upstream request
    and one shared result. Completed results are reused for a limited time
    so later duplicates skip parsing entirely, and failures are never
    cached so retries still reach the platform.
    """

    def __init__(self, ttl: float, max_entries: int = 64) -> None:
        """Configure the reuse window and cache bound.

        Args:
            ttl: Seconds to reuse a completed result; zero disables reuse
                while concurrent callers still share one parse.
            max_entries: Maximum cached results before the oldest is evicted.
        """
        self._ttl = max(0.0, float(ttl))
        self._max_entries = max(1, max_entries)
        self._entries: OrderedDict[str, tuple[float, T]] = OrderedDict()
        self._inflight: dict[str, asyncio.Task[T | None]] = {}

    def get(self, key: str) -> T | None:
        """Return a live cached result for the key, if any.

        Args:
            key: Cache identity of the parsed resource.

        Returns:
            The cached result, or None when absent or expired.
        """
        entry = self._entries.get(key)
        if entry is None:
            return None
        expires, value = entry
        if time.monotonic() >= expires:
            del self._entries[key]
            return None
        self._entries.move_to_end(key)
        return value

    async def resolve(
        self, key: str, factory: Callable[[], Awaitable[T | None]]
    ) -> T | None:
        """Return a cached or freshly parsed result, joining in-flight work.

        Args:
            key: Cache identity of the parsed resource.
            factory: Coroutine producing the result when nothing is reusable.

        Returns:
            The shared result, or None when parsing produced nothing.
        """
        cached = self.get(key)
        if cached is not None:
            return cached
        task = self._inflight.get(key)
        if task is None:
            task = asyncio.create_task(self._produce(key, factory))
            self._inflight[key] = task
        return await task

    async def _produce(
        self, key: str, factory: Callable[[], Awaitable[T | None]]
    ) -> T | None:
        """Run one parse for the key and cache it when successful."""
        try:
            result = await factory()
        except BaseException:
            self._inflight.pop(key, None)
            raise
        self._inflight.pop(key, None)
        if result is not None and self._ttl > 0:
            self._entries[key] = (time.monotonic() + self._ttl, result)
            self._entries.move_to_end(key)
            while len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)
        return result

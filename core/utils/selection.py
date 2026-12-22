"""Manage numbered media search replies in chat."""

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from uuid import uuid4

from astrbot.api import logger
from astrbot.core.platform.astr_message_event import AstrMessageEvent
from astrbot.core.utils.session_waiter import (
    SessionController,
    SessionFilter,
    session_waiter,
)

from ..models import Post


class SearchSelection(SessionFilter):
    """Candidates and reply routing for one chat search."""

    def __init__(
        self,
        event: AstrMessageEvent,
        recall: Callable[[AstrMessageEvent, str | int | None], Awaitable[None]],
    ):
        self.event = event
        self.key = (event.unified_msg_origin, event.get_sender_id())
        self.candidates: dict[int, Post] = {}
        self.message_id: str | int | None = None
        self.waiter: asyncio.Task | None = None
        self.selected = False
        self.replaced = False
        self._session_id = f"parser-search:{uuid4().hex}"
        self._recall = recall

    def candidates_for(self, event: AstrMessageEvent) -> tuple[Post, ...]:
        """Return the distinct candidates selected by an eligible reply.

        Args:
            event: The incoming chat message.

        Returns:
            The candidates in reply order, or an empty tuple for an invalid reply.
        """
        if (
            self.replaced
            or self.selected
            or self.key != (event.unified_msg_origin, event.get_sender_id())
        ):
            return ()
        values = event.message_str.split()
        if any(not value.isdecimal() for value in values):
            return ()
        try:
            numbers = dict.fromkeys(int(value) for value in values)
            return tuple(self.candidates[number] for number in numbers)
        except (KeyError, ValueError):
            return ()

    def filter(self, event: AstrMessageEvent) -> str:
        """Match the registration event and eligible numbered replies.

        Args:
            event: The registration event or an incoming chat message.

        Returns:
            The waiter key for a matching event.
        """
        if event is self.event or self.candidates_for(event):
            return self._session_id
        return f"{self._session_id}:unmatched"

    async def recall(self) -> None:
        """Release the stored menu ID and try to recall the message once."""
        if self.message_id is not None:
            message_id, self.message_id = self.message_id, None
            await self._recall(self.event, message_id)


class SearchSelectionManager:
    """Keep one active selection per chat and requester."""

    def __init__(
        self,
        recall: Callable[[AstrMessageEvent, str | int | None], Awaitable[None]],
    ):
        self._recall = recall
        self._selections: dict[tuple[str, str], SearchSelection] = {}

    @asynccontextmanager
    async def open(self, event: AstrMessageEvent) -> AsyncGenerator[SearchSelection]:
        """Replace the previous selection and scope the new command.

        Args:
            event: The new search command.

        Yields:
            The new selection, which may be replaced during asynchronous work.
        """
        selection = SearchSelection(event, self._recall)
        previous = self._selections.get(selection.key)
        self._selections[selection.key] = selection
        try:
            if previous is not None:
                previous.replaced = True
                if previous.waiter is not None:
                    previous.waiter.cancel()
                await previous.recall()
            yield selection
        finally:
            if not selection.selected:
                self._discard(selection)

    async def wait(
        self,
        selection: SearchSelection,
        deliver: Callable[[AstrMessageEvent, Post], Awaitable[bool]],
    ) -> None:
        """Accept one valid reply and deliver its choices in order.

        Args:
            selection: The search that displayed the candidates.
            deliver: Send the selected result and report whether it succeeded.
        """
        if selection.replaced:
            return

        @session_waiter(timeout=120)
        async def select(controller: SessionController, event: AstrMessageEvent):
            candidates = selection.candidates_for(event)
            if not candidates:
                return
            selection.selected = True
            controller.stop()
            try:
                all_delivered = True
                for candidate in candidates:
                    if selection.replaced:
                        return
                    try:
                        if not await deliver(event, candidate):
                            all_delivered = False
                    except Exception:
                        logger.exception("Failed to deliver a selected search result")
                        all_delivered = False
                if all_delivered:
                    await selection.recall()
            finally:
                self._discard(selection)

        # Own the registration task so a replacement can stop the waiter.
        selection.waiter = asyncio.create_task(select(selection.event, selection))
        try:
            (outcome,) = await asyncio.gather(selection.waiter, return_exceptions=True)
            if isinstance(outcome, TimeoutError):
                logger.info("Search result selection timed out")
            elif isinstance(outcome, BaseException) and not isinstance(
                outcome, asyncio.CancelledError
            ):
                raise outcome
        finally:
            selection.waiter = None

    def _discard(self, selection: SearchSelection) -> None:
        if self._selections.get(selection.key) is selection:
            del self._selections[selection.key]

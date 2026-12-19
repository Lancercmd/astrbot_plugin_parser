"""Test numbered search replies and replacement commands."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from astrbot.core.platform.astr_message_event import AstrMessageEvent
from astrbot.core.platform.astrbot_message import AstrBotMessage, MessageMember
from astrbot.core.platform.message_type import MessageType
from astrbot.core.platform.platform_metadata import PlatformMetadata
from astrbot.core.star.register.star_handler import get_handler_full_name
from astrbot.core.star.star_handler import star_handlers_registry
from astrbot.core.utils.session_waiter import SessionController
from data.plugins.astrbot_plugin_parser import main as parser_main
from data.plugins.astrbot_plugin_parser.core.models import Platform, SearchBatch
from data.plugins.astrbot_plugin_parser.core.utils.selection import (
    SearchSelectionFilter,
    SearchSelectionManager,
)


@pytest.mark.asyncio
async def test_numbered_selection_claims_before_stopping_waiter(monkeypatch):
    plugin = parser_main.ParserPlugin.__new__(parser_main.ParserPlugin)
    parsed_result = object()
    event = Mock(
        unified_msg_origin="session",
        get_sender_id=Mock(return_value="sender"),
        plain_result=Mock(),
    )
    reply = Mock(
        unified_msg_origin="session",
        get_sender_id=Mock(return_value="sender"),
        message_str="1",
        plain_result=Mock(),
        send=AsyncMock(),
    )
    controller = SessionController()
    stop = Mock(wraps=controller.stop)
    controller.stop = stop
    service = Mock(
        spec=parser_main.ParserService,
        parse_url=AsyncMock(return_value=parsed_result),
    )
    plugin.service = service

    async def send_result(selection_event, result):
        assert result is parsed_result
        assert controller.future.done()
        return True

    sender = Mock(
        spec=parser_main.MessageSender,
        search_selections=SimpleNamespace(
            is_current=Mock(return_value=True),
            claim=Mock(return_value=True),
            clear=AsyncMock(),
        ),
        send_parse_result=AsyncMock(side_effect=send_result),
    )
    plugin.sender = sender
    plugin.cfg = Mock(spec=parser_main.PluginConfig, search=SimpleNamespace(timeout=60))

    def session_waiter(timeout):
        def decorate(handler):
            async def wait(selection_event, session_filter):
                await handler(controller, reply)

            return wait

        return decorate

    monkeypatch.setattr(parser_main, "session_waiter", session_waiter)

    assert (
        await plugin._wait_for_search_selection(
            event,
            "selection",
            SearchSelectionFilter(
                event, "selection", get_handler_full_name(plugin.search_items)
            ),
            [SimpleNamespace(url="https://example.invalid/video/1")],
            "找片",
        )
        is None
    )

    service.parse_url.assert_awaited_once_with("https://example.invalid/video/1")
    sender.search_selections.claim.assert_called_once_with(event, "selection")
    sender.send_parse_result.assert_awaited_once_with(reply, parsed_result)
    stop.assert_called_once_with()


@pytest.mark.asyncio
@pytest.mark.parametrize("alias", ["B站搜索", "b站搜索"])
async def test_search_alias_replaces_the_numbered_selection(alias):
    def make_event(text):
        message = AstrBotMessage()
        message.type = MessageType.GROUP_MESSAGE
        message.sender = MessageMember(user_id="sender", nickname="Sender")
        event = AstrMessageEvent(
            text,
            message,
            PlatformMetadata(id="test", name="test", description="Test"),
            "session",
        )
        event.is_at_or_wake_command = True
        return event

    plugin = parser_main.ParserPlugin.__new__(parser_main.ParserPlugin)
    plugin.cfg = SimpleNamespace(search=SimpleNamespace(result_limit=10))
    plugin.service = SimpleNamespace(
        searchable_platforms=lambda: [
            Platform("bilibili", "B站"),
            Platform("acfun", "A站"),
        ],
        search_batch=AsyncMock(
            return_value=SearchBatch(attempted_platforms=["bilibili"])
        ),
    )
    recall = AsyncMock()
    selections = SearchSelectionManager(recall)
    plugin.sender = SimpleNamespace(search_selections=selections)
    handler_name = get_handler_full_name(plugin.search_items)
    (command_filter,) = star_handlers_registry.get_handler_by_full_name(
        handler_name
    ).event_filters

    original = make_event("找片 上一次搜索")
    assert command_filter.filter(original, {})
    original.set_extra(
        "handlers_parsed_params", {handler_name: original.get_extra("parsed_params")}
    )
    selection_id, selection_filter = await selections.begin(original, handler_name)
    selections.set_message(original, selection_id, "menu")
    assert selection_filter.filter(original) == selection_filter.filter(make_event("1"))

    replacement = make_event(f"{alias}\t多词  关键词")
    assert command_filter.filter(replacement, {})
    params = replacement.get_extra("parsed_params")
    replacement.set_extra("handlers_parsed_params", {handler_name: params})
    assert selection_filter.filter(replacement) != selection_filter.filter(original)

    assert (
        len([result async for result in plugin.search_items(replacement, **params)])
        == 1
    )
    plugin.service.search_batch.assert_awaited_once_with(
        "多词 关键词", platform_name="bilibili", count=10
    )
    recall.assert_awaited_once_with(replacement, "menu")
    assert not selection_filter.active

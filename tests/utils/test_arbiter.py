"""EmojiLikeArbiter 竞态回归测试：同群双 Bot 恰一胜、宁丢不双发。"""

from __future__ import annotations

import asyncio
import time

import pytest

from data.plugins.astrbot_plugin_parser.core.utils.arbiter import (
    ArbiterContext,
    EmojiLikeArbiter,
)


class SharedEmoji:
    """两 Bot 共享的表情状态（按可见时间模拟服务端传播延迟）。"""

    def __init__(self) -> None:
        # (emoji_id, user) -> visible_at
        self._likes: dict[tuple[int, int], float] = {}
        self.delays: dict[int, float] = {}  # user -> 传播延迟，缺省 0

    def set(self, emoji_id: int, user: int) -> None:
        self._likes[(emoji_id, user)] = time.monotonic() + self.delays.get(user, 0)

    def fetch(self, emoji_id: int) -> list[int]:
        now = time.monotonic()
        return sorted(
            user
            for (eid, user), vis in self._likes.items()
            if eid == emoji_id and vis <= now
        )


class FakeBot:
    """CQHTTP 语义的最小假 Bot；fail_fetch 模拟接口抖动。"""

    def __init__(self, shared: SharedEmoji, self_id: int, fail_fetch: bool = False) -> None:
        self.shared = shared
        self.self_id = self_id
        self.fail_fetch = fail_fetch

    async def set_msg_emoji_like(self, message_id, emoji_id, emoji_type, set) -> None:
        assert set is True
        self.shared.set(int(emoji_id), self.self_id)

    async def fetch_emoji_like(self, message_id, emoji_id=None, emojiId=None, emojiType=None, count=20):
        if self.fail_fetch:
            raise RuntimeError("fetch boom")
        users = self.shared.fetch(int(emojiId or emoji_id))
        return {"emojiLikesList": [{"tinyId": str(u)} for u in users]}


def _ctx(self_id: int, msg_time: int = 1797000000) -> ArbiterContext:
    return ArbiterContext(message_id=42, msg_time=msg_time, self_id=self_id)


@pytest.fixture
def fast_arbiter(monkeypatch):
    """压缩协议窗口与加固节奏，让传播延迟场景可控且快速。"""
    monkeypatch.setattr(EmojiLikeArbiter, "_WAIT_SEC", 0.15)
    monkeypatch.setattr(EmojiLikeArbiter, "_FEEDBACK_WAIT_SEC", 0.2)
    monkeypatch.setattr(EmojiLikeArbiter, "_FEEDBACK_EXTRA_DELAY", 0.4)
    monkeypatch.setattr(EmojiLikeArbiter, "_SOLO_RECHECK_DELAY", 0.6)
    monkeypatch.setattr(EmojiLikeArbiter, "_FETCH_RETRY_GAP", 0.3)
    return EmojiLikeArbiter()


async def _compete_two(arbiter: EmojiLikeArbiter, shared: SharedEmoji) -> list[bool]:
    bot_a, bot_b = FakeBot(shared, 10001), FakeBot(shared, 10002)
    return list(
        await asyncio.gather(
            arbiter.compete(bot_a, _ctx(10001)),
            arbiter.compete(bot_b, _ctx(10002)),
        )
    )


@pytest.mark.asyncio
class TestNoDoubleWin:
    async def test_ideal_visibility_exactly_one_winner(self, fast_arbiter):
        results = await _compete_two(fast_arbiter, SharedEmoji())
        assert sorted(results) == [False, True], results

    async def test_delayed_propagation_no_double_win(self, fast_arbiter):
        # 传播延迟落在窗口之后、反馈两段轮询之间：
        # 参与者列表靠 Phase4 空重试补全，反馈靠第二段轮询补见
        shared = SharedEmoji()
        shared.delays = {10001: 0.3, 10002: 0.3}
        results = await _compete_two(fast_arbiter, shared)
        assert sorted(results) == [False, True], results

    async def test_both_fetch_failing_never_double_wins(self, fast_arbiter):
        shared = SharedEmoji()
        bot_a, bot_b = FakeBot(shared, 10001, fail_fetch=True), FakeBot(
            shared, 10002, fail_fetch=True
        )
        results = list(
            await asyncio.gather(
                fast_arbiter.compete(bot_a, _ctx(10001)),
                fast_arbiter.compete(bot_b, _ctx(10002)),
            )
        )
        assert results == [False, False], results

    async def test_always_empty_list_loses(self, fast_arbiter):
        class EmptyBot(FakeBot):
            async def fetch_emoji_like(self, **kwargs):
                return {"emojiLikesList": []}

        shared = SharedEmoji()
        results = list(
            await asyncio.gather(
                fast_arbiter.compete(EmptyBot(shared, 10001), _ctx(10001)),
                fast_arbiter.compete(EmptyBot(shared, 10002), _ctx(10002)),
            )
        )
        assert results == [False, False], results


@pytest.mark.asyncio
class TestSinglePaths:
    async def test_pre_claimed_message_loses(self, fast_arbiter):
        shared = SharedEmoji()
        shared.set(289, 99999)
        assert await fast_arbiter.compete(FakeBot(shared, 10001), _ctx(10001)) is False

    async def test_lone_bot_wins_after_solo_recheck(self, fast_arbiter):
        assert await fast_arbiter.compete(FakeBot(SharedEmoji(), 10001), _ctx(10001)) is True

    async def test_claim_failure_loses(self, fast_arbiter):
        class NoSetBot(FakeBot):
            async def set_msg_emoji_like(self, **kwargs):
                raise RuntimeError("set boom")

        assert await fast_arbiter.compete(NoSetBot(SharedEmoji(), 10001), _ctx(10001)) is False


class TestOrder:
    def test_order_deterministic_and_rotation(self):
        arbiter = EmojiLikeArbiter()
        users = [20002, 10001, 20002]
        order = arbiter._decide_order(users, msg_time=1797000000)
        assert order == [10001, 20002]
        # 同一 msg_time 各方计算一致；不同时间片可轮转到另一方
        other = arbiter._decide_order([10001, 20002], msg_time=1797000060)
        assert set(order) == set(other) and len(other) == 2

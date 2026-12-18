"""
EmojiLikeArbiter 协议实现（生产级）

本实现是 EmojiLikeArbiter 协议的参考实现：
- 无状态
- 弱一致
- 确定性递补
- CQHTTP（OneBot v11）语义级通用

协议一致性仅依赖：
- 同一条消息
- 同一组参与者集合
- 同一 msg_time
- 同一排序规则
- 同一固定时间窗口

协议核心不依赖任何机器人框架；仅假设 bot 对象支持 CQHTTP 标准 action。
观测日志走宿主日志器（astrbot.api），便于现场诊断双发/丢单。
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

from astrbot.api import logger


@dataclass(frozen=True)
class ArbiterContext:
    """
    仲裁所需的最小不可变上下文。

    任一字段缺失或非法，均视为不满足协议前提。
    """

    message_id: int
    msg_time: int
    self_id: int


class EmojiLikeArbiter:
    """
    基于 CQHTTP 表情点赞状态的弱一致分布式仲裁器（支持确定性递补）。

    协议特性：
    - 仲裁顺序一次性确定
    - 递补不重新仲裁，仅推进顺序指针
    - 表情 124 作为"胜出权存在性证明"

    判定边界加固（不改变协议常量，只收紧本地观测）：
    - 查询失败与"无点赞"区分：拿不准时保守判负，宁丢单不双发
    - 单参与者快路径在窗口后复查一次，防止双方各自看到"只有自己"
    - 递补反馈分两段轮询，容忍表情传播延迟
    """

    # ================= 协议常量（严禁配置化） =================

    _EMOJI_ID = 289
    _EMOJI_TYPE = "1"
    _WAIT_SEC = 1.0

    _FEEDBACK_EMOJI_ID = 124
    _FEEDBACK_EMOJI_TYPE = "1"
    _FEEDBACK_WAIT_SEC = 0.7

    _TIME_SLICE = 60

    # ======== 本地加固节奏（非协议常量，仅为观测冗余） ========

    # 查询异常时的重试次数与间隔
    _FETCH_RETRIES = 1
    _FETCH_RETRY_GAP = 0.4
    # 单参与者快路径的复查延迟与次数（防双方各自看到"只有自己"）
    _SOLO_RECHECK_DELAY = 1.0
    _SOLO_RECHECKES = 1
    # 递补反馈的第二段轮询延迟
    _FEEDBACK_EXTRA_DELAY = 0.7

    # ================= 对外唯一入口 =================

    async def compete(self, bot: Any, ctx: ArbiterContext) -> bool:
        """
        执行一次完整的 EmojiLikeArbiter 仲裁流程。

        :param bot: 任意 CQHTTP Bot（支持 set_msg_emoji_like / fetch_emoji_like）
        :param ctx: 仲裁上下文（由框架侧构造）
        :return: 当前 Bot 是否为实际胜出者
        """

        mid = ctx.message_id

        # Phase 1：初始窗口检测（查询异常不盲占坑：拿不准就判负）
        try:
            users = await self._fetch_users_retry(bot, mid, self._EMOJI_ID)
        except Exception as e:
            logger.warning(f"[arbiter] mid={mid} Phase1 查询失败，保守判负: {e}")
            return False
        if users:
            logger.debug(f"[arbiter] mid={mid} Phase1 已被占坑，判负")
            return False

        # Phase 2：占坑
        try:
            await bot.set_msg_emoji_like(
                message_id=mid,
                emoji_id=self._EMOJI_ID,
                emoji_type=self._EMOJI_TYPE,
                set=True,
            )
        except Exception as e:
            logger.warning(f"[arbiter] mid={mid} Phase2 占坑失败: {e}")
            return False

        # Phase 3：仲裁窗口等待
        await asyncio.sleep(self._WAIT_SEC)

        # Phase 4：参与者收集（空列表重试；仍空 → 判负，宁丢单不双发）
        try:
            users = await self._fetch_users_empty_retry(bot, mid, self._EMOJI_ID)
        except Exception as e:
            logger.warning(f"[arbiter] mid={mid} Phase4 查询失败，保守判负: {e}")
            return False
        if not users:
            logger.warning(f"[arbiter] mid={mid} Phase4 参与者列表持续为空，保守判负")
            return False

        # Phase 5：胜出顺序计算（仅一次）
        order = self._decide_order(users, ctx.msg_time)
        if not order:
            logger.warning(f"[arbiter] mid={mid} Phase5 顺序计算为空，判负")
            return False

        # Fast-Path：单参与者 —— 窗口后复查，防止双方各自看到"只有自己"
        if len(order) == 1:
            for _ in range(self._SOLO_RECHECKES):
                await asyncio.sleep(self._SOLO_RECHECK_DELAY)
                try:
                    again = await self._fetch_users_retry(
                        bot, mid, self._EMOJI_ID
                    )
                except Exception as e:
                    logger.warning(f"[arbiter] mid={mid} 单参与者复查失败，保守判负: {e}")
                    return False
                if not again:
                    logger.warning(f"[arbiter] mid={mid} 单参与者复查列表为空，保守判负")
                    return False
                if len(again) > 1:
                    # 对方在窗口后才被观测到 → 重新计算顺序，走完整递补
                    logger.info(
                        f"[arbiter] mid={mid} 复查发现追加参与者 {again}，转递补流程"
                    )
                    order = self._decide_order(again, ctx.msg_time)
                    if not order:
                        return False
                    break
            else:
                won = order[0] == ctx.self_id
                logger.info(
                    f"[arbiter] mid={mid} 单参与者快路径 win={won} (self={ctx.self_id})"
                )
                return won

        # Phase 6：确定性递补确认
        for candidate in order:
            if candidate == ctx.self_id:
                try:
                    await bot.set_msg_emoji_like(
                        message_id=mid,
                        emoji_id=self._FEEDBACK_EMOJI_ID,
                        emoji_type=self._FEEDBACK_EMOJI_TYPE,
                        set=True,
                    )
                except Exception as e:
                    logger.warning(f"[arbiter] mid={mid} Phase6 反馈设置失败: {e}")

            # 反馈分两段轮询：容忍表情传播延迟后再进位
            await asyncio.sleep(self._FEEDBACK_WAIT_SEC)
            fed = await self._has_feedback(bot, mid)
            if not fed:
                await asyncio.sleep(self._FEEDBACK_EXTRA_DELAY)
                fed = await self._has_feedback(bot, mid)

            if fed:
                won = candidate == ctx.self_id
                logger.info(
                    f"[arbiter] mid={mid} 递补确认 winner={candidate} "
                    f"self={ctx.self_id} win={won}"
                )
                return won

        logger.warning(
            f"[arbiter] mid={mid} 递补结束未见反馈，判负 self={ctx.self_id} order={order}"
        )
        return False

    # ================= 内部方法 =================

    async def _fetch_users_once(
        self,
        bot: Any,
        message_id: int,
        emoji_id: int,
    ) -> list[int]:
        """
        拉取指定表情的点赞用户列表；查询异常向上抛出（与"空"区分）。
        """
        resp = await bot.fetch_emoji_like(
            message_id=message_id,
            emoji_id=str(emoji_id),
            emojiId=str(emoji_id),
            emojiType=self._EMOJI_TYPE,
            count=20,
        )

        likes = (resp or {}).get("emojiLikesList") or []
        users: list[int] = []
        for item in likes:
            try:
                users.append(int(item["tinyId"]))
            except Exception:
                continue
        return users

    async def _fetch_users_retry(
        self, bot: Any, message_id: int, emoji_id: int
    ) -> list[int]:
        """查询并按次数重试；最后一次仍异常则抛出。"""
        last: Exception | None = None
        for attempt in range(self._FETCH_RETRIES + 1):
            try:
                return await self._fetch_users_once(bot, message_id, emoji_id)
            except Exception as e:  # noqa: PERF203 - 拿不准时保守判负
                last = e
                if attempt < self._FETCH_RETRIES:
                    await asyncio.sleep(self._FETCH_RETRY_GAP)
        assert last is not None
        raise last

    async def _fetch_users_empty_retry(
        self, bot: Any, message_id: int, emoji_id: int
    ) -> list[int]:
        """空列表额外重试两次（占坑后自己的点赞也应可见，空=传播/接口延迟）。"""
        users: list[int] = []
        for attempt in range(3):
            users = await self._fetch_users_retry(bot, message_id, emoji_id)
            if users:
                return users
            if attempt < 2:
                await asyncio.sleep(self._FETCH_RETRY_GAP)
        return users

    async def _has_feedback(self, bot: Any, message_id: int) -> bool:
        """
        判断是否观测到胜出确认信号（表情 124）。
        """
        try:
            users = await self._fetch_users_retry(
                bot,
                message_id,
                self._FEEDBACK_EMOJI_ID,
            )
        except Exception:
            # 反馈查询失败视作"未见"：进位前还有一段轮询兜底
            return False
        return bool(users)

    def _decide_order(self, users: list[int], msg_time: int) -> list[int]:
        """
        基于确定性规则生成胜出递补顺序。

        保证：
        - 顺序在所有 Bot 上完全一致
        - 不随时间推进而变化
        """
        participants = sorted(set(users))
        if not participants:
            return []

        base = (msg_time // self._TIME_SLICE) % len(participants)
        return [
            participants[(base + i) % len(participants)]
            for i in range(len(participants))
        ]

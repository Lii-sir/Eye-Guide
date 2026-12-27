"""最新帧单槽：用新等待帧覆盖旧等待帧，控制积压。"""

from __future__ import annotations

import asyncio

from eyeguide.domain.session import FrameJob


class LatestFrameSlot:
    """仅保留一个待执行帧；正在执行的帧由 worker 另行持有。"""

    def __init__(self) -> None:
        self._pending: FrameJob | None = None
        self._event = asyncio.Event()
        self._lock = asyncio.Lock()

    async def put(self, job: FrameJob) -> FrameJob | None:
        """替换等待帧并返回旧帧；唤醒由调用方在处理回执后单独触发。"""
        async with self._lock:
            replaced = self._pending
            self._pending = job
            return replaced

    def wake(self) -> None:
        self._event.set()

    async def wait_ready(self) -> None:
        """先等待入帧再排公平执行资格，空会话不能占住全局推理工作器。"""
        await self._event.wait()

    async def take(self) -> FrameJob | None:
        await self._event.wait()
        async with self._lock:
            # 取帧与清除通知一起完成，避免取走一帧后误清新帧的到达通知。
            job = self._pending
            self._pending = None
            self._event.clear()
            return job

    async def close(self) -> FrameJob | None:
        """清空等待帧并唤醒 worker，由运行时的停止状态终止处理循环。"""
        async with self._lock:
            discarded = self._pending
            self._pending = None
            self._event.set()
            return discarded

    @property
    def pending_count(self) -> int:
        return int(self._pending is not None)

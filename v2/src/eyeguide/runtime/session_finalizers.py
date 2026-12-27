"""管理会话异步收尾；停止等待超时不能让持久化任务失去生命周期管理。"""

import asyncio
import logging


logger = logging.getLogger(__name__)


class SessionFinalizers:
    def __init__(self) -> None:
        self._tasks: set[asyncio.Task] = set()
        self.failures = 0

    def track(self, task: asyncio.Task) -> None:
        self._tasks.add(task)
        task.add_done_callback(self._completed)

    def _completed(self, task: asyncio.Task) -> None:
        self._tasks.discard(task)
        if task.cancelled():
            self.failures += 1
            logger.error("会话收尾任务被取消，不能视为已保存")
        elif task.exception() is not None:
            self.failures += 1
            # 不输出数据库连接串、SQL 或原始异常内容。
            logger.error("会话收尾失败：%s", type(task.exception()).__name__)

    @property
    def pending_count(self) -> int:
        return sum(not task.done() for task in self._tasks)

    async def drain(self, timeout: float = 5.0) -> None:
        """停机时有界等待，不用取消后台任务伪装底层推理已结束。"""
        if not self._tasks:
            return
        _, pending = await asyncio.wait(tuple(self._tasks), timeout=timeout)
        if pending:
            raise RuntimeError("会话收尾仍未完成，停机超时")

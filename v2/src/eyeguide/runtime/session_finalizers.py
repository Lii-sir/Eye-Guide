"""管理会话收尾与在途图像校验；请求等待超时不能提前丢弃后台工作。"""

import asyncio
import logging


logger = logging.getLogger(__name__)


class SessionFinalizers:
    def __init__(self, diagnostics=None) -> None:
        self._tasks: set[asyncio.Task] = set()
        self.failures = 0
        self._diagnostics = diagnostics

    def track(self, task: asyncio.Task) -> None:
        self._tasks.add(task)
        task.add_done_callback(self._completed)

    def _completed(self, task: asyncio.Task) -> None:
        self._tasks.discard(task)
        category = ("图像校验" if task.get_name().startswith("image-check-") else
                    "实例续租" if task.get_name() == "instance-renewal" else
                    "会话期限检查" if task.get_name() == "session-expiry" else "会话收尾")
        if task.cancelled():
            self.failures += 1
            if self._diagnostics:
                self._diagnostics.error("FINALIZER_FAILED", "finalizer")
            logger.error("%s任务被取消，不能视为已完成", category)
        elif task.exception() is not None:
            self.failures += 1
            if self._diagnostics:
                self._diagnostics.error("FINALIZER_FAILED", "finalizer")
            # 不输出数据库连接串、SQL 或原始异常内容。
            logger.error("%s失败：%s", category, type(task.exception()).__name__)

    @property
    def pending_count(self) -> int:
        return sum(not task.done() for task in self._tasks)

    async def drain(self, timeout: float = 5.0) -> None:
        """停机时有界等待，不用取消后台任务伪装底层推理已结束。"""
        if not self._tasks:
            return
        _, pending = await asyncio.wait(tuple(self._tasks), timeout=timeout)
        if pending:
            raise RuntimeError("后台校验或会话收尾仍未完成，停机超时")

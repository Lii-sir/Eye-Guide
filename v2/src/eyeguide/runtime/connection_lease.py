"""连接空闲租约与身份复核；本机时长只用单调时钟，JWT 到期使用服务器墙钟。"""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
import math

from eyeguide.domain.identity import IdentityError
from eyeguide.ports.clock import Clock


@dataclass(frozen=True)
class ConnectionPolicy:
    check_interval_seconds: float = 1.0
    validation_timeout_seconds: float = 5.0
    send_timeout_seconds: float = 2.0
    image_validation_timeout_seconds: float = 2.0
    max_message_bytes: int = 4_194_304

    def __post_init__(self) -> None:
        for value in (self.check_interval_seconds, self.validation_timeout_seconds,
                      self.send_timeout_seconds, self.image_validation_timeout_seconds):
            if not math.isfinite(value) or value <= 0:
                raise ValueError("连接检查周期与超时必须为有限正数")
        if isinstance(self.max_message_bytes, bool) or not isinstance(self.max_message_bytes, int) or self.max_message_bytes <= 0:
            raise ValueError("消息体字节上限必须为正整数")


class ConnectionLease:
    def __init__(
        self, clock: Clock, idle_timeout_ms: float, expires_at: float | None,
        validate: Callable[[], None], policy: ConnectionPolicy,
    ) -> None:
        self._clock = clock
        self._idle_seconds = idle_timeout_ms / 1000.0
        self._expires_at = expires_at
        self._validate = validate
        self._policy = policy
        self._last_valid_message = clock.monotonic()
        self._lock = asyncio.Lock()
        self._failure: IdentityError | None = None

    def _check_deadlines(self) -> None:
        if self._failure is not None:
            raise self._failure
        if self._expires_at is not None and self._clock.wall_ms() / 1000.0 >= self._expires_at:
            raise IdentityError("AUTH_EXPIRED", "访问令牌已过期")
        if self._clock.monotonic() - self._last_valid_message >= self._idle_seconds:
            raise IdentityError("SESSION_CLOSED", "心跳租约已到期")

    async def check(self) -> None:
        """串行复核，同一连接不会同时发起多个公钥/数据库检查。"""
        try:
            self._check_deadlines()
            async with self._lock:
                self._check_deadlines()
                # 超时只停止业务等待，不声称能强制终止底层同步验证线程。
                await asyncio.wait_for(asyncio.to_thread(self._validate), self._policy.validation_timeout_seconds)
                self._check_deadlines()
        except IdentityError as error:
            self._failure = error
            raise
        except Exception as error:
            self._failure = IdentityError("INTERNAL_ERROR", "连接有效性暂时无法确认", retryable=True)
            raise self._failure from error

    def touch(self) -> None:
        """仅在格式、归属及内容校验通过的客户端消息处调用。"""
        self._last_valid_message = self._clock.monotonic()

    async def watch(self, stop_event: asyncio.Event, fail: Callable[[IdentityError], None]) -> None:
        while not stop_event.is_set():
            delay = min(self._policy.check_interval_seconds,
                        self._idle_seconds - (self._clock.monotonic() - self._last_valid_message))
            if self._expires_at is not None:
                delay = min(delay, self._expires_at - self._clock.wall_ms() / 1000.0)
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=max(0, delay))
                return
            except asyncio.TimeoutError:
                try:
                    await self.check()
                except IdentityError as error:
                    fail(error)
                    return

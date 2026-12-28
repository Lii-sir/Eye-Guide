"""连接占用与消息准入；不使用客户端时间，也不通过等待队列掩盖超限。"""

import math
import threading
from dataclasses import dataclass
from collections import Counter
from uuid import UUID, uuid4

from eyeguide.domain.identity import IdentityError
from eyeguide.ports.clock import Clock


@dataclass(frozen=True)
class ResourceLimits:
    max_connections: int = 2
    max_user_connections: int = 2
    max_image_validations: int = 2
    max_user_image_validations: int = 1

    def __post_init__(self) -> None:
        for value in (self.max_connections, self.max_user_connections,
                      self.max_image_validations, self.max_user_image_validations):
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError("资源配额必须为正整数")


class UserQuota:
    """进程级与用户级双重配额；票据释放幂等，不把超限请求排队等待。"""

    def __init__(self, total: int, per_user: int) -> None:
        self._total = total
        self._per_user = per_user
        self._tickets: dict[UUID, UUID] = {}
        self._users: Counter = Counter()
        self._lock = threading.Lock()

    def claim(self, user_id: UUID) -> UUID | None:
        with self._lock:
            if len(self._tickets) >= self._total or self._users[user_id] >= self._per_user:
                return None
            ticket = uuid4()
            self._tickets[ticket] = user_id
            self._users[user_id] += 1
            return ticket

    def release(self, ticket: UUID) -> None:
        with self._lock:
            user_id = self._tickets.pop(ticket, None)
            if user_id is not None:
                self._users[user_id] -= 1
                if self._users[user_id] == 0:
                    del self._users[user_id]

    @property
    def active_count(self) -> int:
        with self._lock:
            return len(self._tickets)


class ConnectionSlots:
    """进程内先占位再进行异步握手，释放必须匹配原占用令牌。"""

    def __init__(self, limits: ResourceLimits | None = None) -> None:
        limits = limits or ResourceLimits()
        self._quota = UserQuota(limits.max_connections, limits.max_user_connections)
        self._claims: dict[UUID, UUID] = {}
        self._lock = threading.Lock()

    def claim(self, session_id: UUID, user_id: UUID) -> UUID | None:
        with self._lock:
            if session_id in self._claims:
                return None
            claim_id = self._quota.claim(user_id)
            if claim_id is None:
                raise IdentityError("BUSY", "连接资源配额已满", retryable=True)
            self._claims[session_id] = claim_id
            return claim_id

    def release(self, session_id: UUID, claim_id: UUID) -> None:
        with self._lock:
            if self._claims.get(session_id) == claim_id:
                self._claims.pop(session_id)
                self._quota.release(claim_id)

    @property
    def active_count(self):
        return self._quota.active_count


class ResourceBudget:
    """同一应用的正式路径和兼容路径共用预算，不宣称跨进程全局配额。"""

    def __init__(self, limits: ResourceLimits) -> None:
        self.limits = limits
        self.connections = ConnectionSlots(limits)
        self.images = UserQuota(limits.max_image_validations, limits.max_user_image_validations)


class MessageAdmission:
    def __init__(self, clock: Clock, upload_fps: float) -> None:
        if not math.isfinite(upload_fps) or upload_fps <= 0:
            raise ValueError("上传速率必须为有限正数")
        self._clock = clock
        self._rate = upload_fps
        self._capacity = math.ceil(upload_fps)
        self._tokens = float(self._capacity)
        self._refilled_at = clock.monotonic()
        self._last_seq = 0

    def accept_sequence(self, seq: int) -> None:
        if seq <= self._last_seq:
            raise IdentityError("BAD_MESSAGE", "客户端序号必须为正数并严格递增")
        # 结构合法但随后被限流/载荷校验拒绝的消息也消耗序号，不能原序号重发。
        self._last_seq = seq

    def allow_upload(self) -> bool:
        """令牌桶允许有限突发，长期速率受 ready 下发值约束；拒绝不等待。"""
        now = self._clock.monotonic()
        elapsed = max(0.0, now - self._refilled_at)
        self._tokens = min(float(self._capacity), self._tokens + elapsed * self._rate)
        self._refilled_at = max(now, self._refilled_at)
        if self._tokens < 1.0:
            return False
        self._tokens -= 1.0
        return True

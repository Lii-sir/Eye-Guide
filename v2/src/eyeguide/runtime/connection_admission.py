"""连接占用与消息准入；不使用客户端时间，也不通过等待队列掩盖超限。"""

import math
import threading
from uuid import UUID, uuid4

from eyeguide.domain.identity import IdentityError
from eyeguide.ports.clock import Clock


class ConnectionSlots:
    """进程内先占位再进行异步握手，释放必须匹配原占用令牌。"""

    def __init__(self) -> None:
        self._claims: dict[UUID, UUID] = {}
        self._lock = threading.Lock()

    def claim(self, session_id: UUID) -> UUID | None:
        with self._lock:
            if session_id in self._claims:
                return None
            claim_id = uuid4()
            self._claims[session_id] = claim_id
            return claim_id

    def release(self, session_id: UUID, claim_id: UUID) -> None:
        with self._lock:
            if self._claims.get(session_id) == claim_id:
                self._claims.pop(session_id)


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

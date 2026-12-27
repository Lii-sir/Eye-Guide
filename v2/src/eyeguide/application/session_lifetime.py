"""未建流会话期限；不把记录年龄当成运行实例已经失效的证明。"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import math
from uuid import UUID

from eyeguide.ports.clock import Clock
from eyeguide.ports.identity import IdentityRepository, IdentityStore


@dataclass(frozen=True)
class SessionLifetimePolicy:
    connect_timeout_seconds: float = 60.0
    sweep_interval_seconds: float = 1.0

    def __post_init__(self):
        for value in (self.connect_timeout_seconds, self.sweep_interval_seconds):
            if not math.isfinite(value) or value <= 0:
                raise ValueError("会话期限与检查周期必须为有限正数")


class SessionLifetime:
    def __init__(self, store: IdentityStore, clock: Clock, policy: SessionLifetimePolicy):
        self._store = store
        self._clock = clock
        self.policy = policy

    def now(self) -> datetime:
        return datetime.fromtimestamp(self._clock.wall_ms() / 1000.0, tz=timezone.utc)

    def cutoff(self, now: datetime) -> datetime:
        return now - timedelta(seconds=self.policy.connect_timeout_seconds)

    def expire(self, repository: IdentityRepository, user_id: UUID | None = None) -> int:
        now = self.now()
        return repository.expire_unconnected_sessions(self.cutoff(now), now, user_id)

    def expire_all(self) -> int:
        with self._store.transaction() as repository:
            return self.expire(repository)

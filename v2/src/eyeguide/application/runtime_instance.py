"""实例身份、续租与失效恢复；生产租约以数据库时间为准。"""

from dataclasses import dataclass
from datetime import datetime, timezone
import math
import os
from uuid import UUID, uuid4

from eyeguide.domain.identity import InstanceOwnershipError
from eyeguide.ports.clock import Clock
from eyeguide.ports.identity import IdentityStore


@dataclass(frozen=True)
class InstanceLeasePolicy:
    lease_seconds: float = 30.0
    renew_interval_seconds: float = 5.0

    def __post_init__(self):
        if (not math.isfinite(self.lease_seconds) or not math.isfinite(self.renew_interval_seconds)
                or not 0 < self.renew_interval_seconds < self.lease_seconds):
            raise ValueError("实例续租周期必须为正数且小于有限租期")

    @classmethod
    def from_environment(cls):
        return cls(float(os.environ.get("EYEGUIDE_INSTANCE_LEASE_SECONDS", "30")),
                   float(os.environ.get("EYEGUIDE_INSTANCE_RENEW_SECONDS", "5")))


class RuntimeInstanceService:
    def __init__(self, store: IdentityStore, policy: InstanceLeasePolicy, clock: Clock | None = None):
        self.instance_id = uuid4()
        self.policy = policy
        self.closing = False
        self._store = store
        self._clock = clock
        self._attempted = False
        self._registered = False
        self._fenced = False

    def write_time(self) -> datetime | None:
        if self._fenced:
            raise InstanceOwnershipError()
        # 仅供显式注入的测试时钟；None 使仓储在取得实例锁后读取数据库时间。
        if self._clock is None:
            return None
        return datetime.fromtimestamp(self._clock.wall_ms() / 1000, tz=timezone.utc)

    def start(self) -> None:
        if self._attempted:
            raise RuntimeError("运行实例身份不可重用，请重新创建应用工厂")
        self._attempted = True
        with self._store.transaction() as repository:
            repository.register_runtime_instance(self.instance_id, self.policy.lease_seconds, self.write_time())
        self._registered = True
        self.recover()

    def ensure_available(self) -> None:
        if self.closing or self._fenced or not self._registered:
            raise InstanceOwnershipError("当前运行实例不可服务")
        with self._store.transaction() as repository:
            live = repository.runtime_instance_is_live(self.instance_id, self.write_time())
        if not live:
            self._fenced = True
            raise InstanceOwnershipError()

    def renew(self) -> None:
        try:
            with self._store.transaction() as repository:
                repository.renew_runtime_instance(self.instance_id, self.policy.lease_seconds, self.write_time())
        except InstanceOwnershipError:
            self._fenced = True
            raise
        if not self.closing:
            self.recover()

    def recover(self) -> int:
        self.ensure_available()
        with self._store.transaction() as repository:
            return repository.recover_runtime_instances(self.write_time())

    def validate_session(self, user_id: UUID, session_id: UUID) -> None:
        self.ensure_available()
        with self._store.transaction() as repository:
            record = repository.get_assist_session(user_id, session_id)
            if record is None or record.runtime_instance_id != self.instance_id or record.state != "active":
                raise InstanceOwnershipError("会话运行所有权已失效")

    def close(self) -> None:
        self.closing = True
        if not self._registered or self._fenced:
            return
        try:
            with self._store.transaction() as repository:
                repository.close_runtime_instance(self.instance_id, self.write_time())
        except InstanceOwnershipError:
            self._fenced = True

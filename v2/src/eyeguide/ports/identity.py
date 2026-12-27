"""身份验证与事务仓储端口，业务层不依赖 JWT 或 SQLAlchemy 类型。"""

from typing import ContextManager, Protocol
from datetime import datetime
from uuid import UUID

from eyeguide.domain.identity import Device, User, VerifiedIdentity


class TokenVerifier(Protocol):
    def verify(self, token: str) -> VerifiedIdentity: ...


class IdentityRepository(Protocol):
    def expire_unconnected_sessions(self, cutoff: datetime, ended_at: datetime, user_id: UUID | None = None) -> int: ...

    def find_user(self, identity: VerifiedIdentity) -> User | None: ...

    def find_owned_device(self, user_id: UUID, device_id: UUID) -> Device | None: ...

    def get_or_create_user(self, identity: VerifiedIdentity) -> User: ...

    def register_device(self, user_id: UUID, installation_id: UUID, label: str, app_version: str) -> Device: ...

    def get_owned_device(self, user_id: UUID, device_id: UUID) -> Device | None: ...

    def revoke_device(self, user_id: UUID, device_id: UUID) -> Device: ...


class IdentityStore(Protocol):
    def transaction(self) -> ContextManager[IdentityRepository]: ...

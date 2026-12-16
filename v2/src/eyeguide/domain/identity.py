"""已验证身份与设备值对象；不携带访问令牌或数据库连接。"""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID


@dataclass(frozen=True, slots=True)
class VerifiedIdentity:
    issuer: str
    subject: str


@dataclass(frozen=True, slots=True)
class User:
    user_id: UUID
    state: str


@dataclass(frozen=True, slots=True)
class Device:
    device_id: UUID
    user_id: UUID
    state: str
    revoked_at: datetime | None


class IdentityError(Exception):
    """业务错误仅携带可公开的信息，内部异常由入口层转换。"""

    def __init__(self, code: str, message: str, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable

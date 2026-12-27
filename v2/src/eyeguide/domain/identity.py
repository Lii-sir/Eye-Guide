"""已验证身份与设备值对象；不携带访问令牌或数据库连接。"""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID


@dataclass(frozen=True, slots=True)
class VerifiedIdentity:
    issuer: str
    subject: str
    # 仅由验证器从已验签令牌填入，供存续连接及时检查到期；旧测试身份可省略。
    expires_at: float | None = None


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


class InstanceOwnershipError(IdentityError):
    """实例租约或会话所有权已失效；调用方不得继续写入会话状态。"""

    def __init__(self, message="运行实例租约已失效", code="SESSION_CLOSED"):
        super().__init__(code, message)

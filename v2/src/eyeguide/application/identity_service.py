"""最小用户/设备用例：归属来自已验证身份，不接受请求指定 owner。"""

from uuid import UUID

from eyeguide.domain.identity import Device, IdentityError, User, VerifiedIdentity
from eyeguide.ports.identity import IdentityRepository, IdentityStore


class IdentityService:
    def __init__(self, store: IdentityStore) -> None:
        self._store = store

    @staticmethod
    def _active_user(repository: IdentityRepository, identity: VerifiedIdentity) -> User:
        user = repository.get_or_create_user(identity)
        if user.state != "active":
            raise IdentityError("FORBIDDEN", "账户已停用")
        return user

    def current_user(self, identity: VerifiedIdentity) -> User:
        with self._store.transaction() as repository:
            return self._active_user(repository, identity)

    def register_device(
        self, identity: VerifiedIdentity, installation_id: UUID, label: str, app_version: str
    ) -> Device:
        with self._store.transaction() as repository:
            user = self._active_user(repository, identity)
            device = repository.register_device(user.user_id, installation_id, label, app_version)
            # 重复注册可以返回原设备，但不能把已撤销的安装重新激活。
            if device.state == "revoked":
                raise IdentityError("DEVICE_REVOKED", "设备已撤销")
            return device

    def revoke_device(self, identity: VerifiedIdentity, device_id: UUID) -> Device:
        with self._store.transaction() as repository:
            user = self._active_user(repository, identity)
            device = repository.get_owned_device(user.user_id, device_id)
            # 对不存在和不属于本人的设备统一返回未找到，不泄露他人设备信息。
            if device is None:
                raise IdentityError("NOT_FOUND", "未找到设备")
            if device.state == "revoked":
                return device
            return repository.revoke_device(user.user_id, device_id)

    def require_active_device(self, identity: VerifiedIdentity, device_id: UUID) -> Device:
        """校验用户有效、设备归属本人且未被撤销，供会话创建与连接复用。"""
        with self._store.transaction() as repository:
            user = self._active_user(repository, identity)
            device = repository.get_owned_device(user.user_id, device_id)
            if device is None:
                raise IdentityError("NOT_FOUND", "未找到设备")
            if device.state == "revoked":
                raise IdentityError("DEVICE_REVOKED", "设备已撤销")
            return device

    def check_connected_device(self, identity: VerifiedIdentity, device_id: UUID) -> Device:
        """对已建立连接重新确认身份和设备；不重建已删除或失效的用户。"""
        with self._store.transaction() as repository:
            user = repository.find_user(identity)
            if user is None or user.state != "active":
                raise IdentityError("FORBIDDEN", "账户已停用或不可用")
            device = repository.find_owned_device(user.user_id, device_id)
            if device is None:
                raise IdentityError("FORBIDDEN", "设备归属已失效")
            if device.state != "active":
                raise IdentityError("DEVICE_REVOKED", "设备已撤销")
            return device

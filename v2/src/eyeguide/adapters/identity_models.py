"""V2 身份、偏好、会话与幂等数据模型；原型 SqliteStore 旧表另行保留。"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import Boolean, CheckConstraint, DateTime, Float, ForeignKey, Index, Integer, String, UniqueConstraint, Uuid
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class IdentityBase(DeclarativeBase):
    pass


class UserRecord(IdentityBase):
    __tablename__ = "users"
    __table_args__ = (
        UniqueConstraint("issuer", "subject", name="uq_users_issuer_subject"),
        CheckConstraint("state IN ('active', 'disabled')", name="ck_users_state"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    issuer: Mapped[str] = mapped_column(String(512))
    subject: Mapped[str] = mapped_column(String(255))
    state: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class DeviceRecord(IdentityBase):
    __tablename__ = "devices"
    __table_args__ = (
        UniqueConstraint("user_id", "installation_id", name="uq_devices_owner_installation"),
        CheckConstraint("platform = 'android'", name="ck_devices_platform"),
        CheckConstraint("state IN ('active', 'revoked')", name="ck_devices_state"),
        CheckConstraint(
            "(state = 'active' AND revoked_at IS NULL) OR (state = 'revoked' AND revoked_at IS NOT NULL)",
            name="ck_devices_revocation",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), index=True)
    installation_id: Mapped[UUID] = mapped_column(Uuid)
    label: Mapped[str] = mapped_column(String(64))
    app_version: Mapped[str] = mapped_column(String(32))
    platform: Mapped[str] = mapped_column(String(16))
    state: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class UserSettingsRecord(IdentityBase):
    __tablename__ = "user_settings"
    __table_args__ = (
        CheckConstraint("schema_version = 1", name="ck_user_settings_schema_version"),
        CheckConstraint("revision >= 0", name="ck_user_settings_revision"),
        CheckConstraint("speech_rate >= 0.5 AND speech_rate <= 2.0", name="ck_user_settings_speech_rate"),
        CheckConstraint("reminder_detail IN ('normal', 'detailed')", name="ck_user_settings_detail"),
    )

    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    schema_version: Mapped[int] = mapped_column(Integer)
    revision: Mapped[int] = mapped_column(Integer)
    speech_enabled: Mapped[bool] = mapped_column(Boolean)
    speech_rate: Mapped[float] = mapped_column(Float)
    reminder_detail: Mapped[str] = mapped_column(String(16))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AssistSessionRecord(IdentityBase):
    __tablename__ = "assist_sessions"
    __table_args__ = (
        Index("ix_assist_sessions_owner_page", "user_id", "started_at", "id"),
        Index("ix_assist_sessions_state_start", "state", "started_at"),
        CheckConstraint(
            "state IN ('created', 'active', 'stopping', 'ended', 'interrupted')",
            name="ck_assist_sessions_state",
        ),
        CheckConstraint(
            "((state IN ('ended', 'interrupted')) AND ended_at IS NOT NULL AND end_reason IS NOT NULL) "
            "OR ((state NOT IN ('ended', 'interrupted')) AND ended_at IS NULL AND end_reason IS NULL)",
            name="ck_assist_sessions_terminal",
        ),
        CheckConstraint("frames_received >= 0", name="ck_assist_sessions_received"),
        CheckConstraint("frames_processed >= 0", name="ck_assist_sessions_processed"),
        CheckConstraint("frames_dropped >= 0", name="ck_assist_sessions_dropped"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), index=True)
    device_id: Mapped[UUID] = mapped_column(ForeignKey("devices.id"), index=True)
    runtime_instance_id: Mapped[UUID | None] = mapped_column(ForeignKey("runtime_instances.id"), index=True)
    state: Mapped[str] = mapped_column(String(16))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    end_reason: Mapped[str | None] = mapped_column(String(32))
    frames_received: Mapped[int] = mapped_column(Integer)
    frames_processed: Mapped[int] = mapped_column(Integer)
    frames_dropped: Mapped[int] = mapped_column(Integer)


class RequestDeduplicationRecord(IdentityBase):
    """创建请求与会话在同一事务提交，幂等键只在所属用户和操作内有效。"""

    __tablename__ = "request_deduplications"
    __table_args__ = (
        CheckConstraint("expires_at > created_at", name="ck_request_deduplications_expiry"),
    )

    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    operation: Mapped[str] = mapped_column(String(48), primary_key=True)
    key: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    request_fingerprint: Mapped[str] = mapped_column(String(64))
    session_id: Mapped[UUID] = mapped_column(ForeignKey("assist_sessions.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class RuntimeInstanceRecord(IdentityBase):
    """租约状态不可由普通客户端设置，过期实例不会重新激活。"""

    __tablename__ = "runtime_instances"
    __table_args__ = (
        Index("ix_runtime_instances_lease", "state", "lease_expires_at"),
        CheckConstraint("state IN ('active', 'closed', 'expired')", name="ck_runtime_instances_state"),
        CheckConstraint("lease_expires_at >= renewed_at", name="ck_runtime_instances_lease"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    state: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    renewed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    lease_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

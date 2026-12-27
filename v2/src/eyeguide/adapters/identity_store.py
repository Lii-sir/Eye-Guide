"""PostgreSQL 身份仓储；SQLite 分支只用于无需外部服务的开发回归。"""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Iterator
from uuid import UUID, uuid4

from sqlalchemy import and_, create_engine, event, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session, sessionmaker

from eyeguide.adapters.identity_models import (
    AssistSessionRecord,
    DeviceRecord,
    RequestDeduplicationRecord,
    RuntimeInstanceRecord,
    UserRecord,
    UserSettingsRecord,
)
from eyeguide.domain.identity import Device, IdentityError, InstanceOwnershipError, User, VerifiedIdentity


SCHEMA_REVISION = "0005_runtime_owners"


class SqlIdentityRepository:
    def __init__(self, session: Session) -> None:
        self._session = session
        dialect = session.get_bind().dialect.name
        self._insert = postgres_insert if dialect == "postgresql" else sqlite_insert

    @staticmethod
    def _utc(value: datetime) -> datetime:
        return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)

    def database_now(self) -> datetime:
        if self._session.get_bind().dialect.name == "postgresql":
            return self._utc(self._session.scalar(select(func.clock_timestamp())))
        value = self._session.scalar(select(func.strftime("%Y-%m-%dT%H:%M:%f+00:00", "now")))
        return datetime.fromisoformat(value)

    def register_runtime_instance(self, instance_id: UUID, lease_seconds: float, now: datetime | None = None) -> None:
        now = now or self.database_now()
        self._session.add(RuntimeInstanceRecord(id=instance_id, state="active", created_at=now,
                                               renewed_at=now, lease_expires_at=now + timedelta(seconds=lease_seconds)))
        self._session.flush()

    def runtime_instance_is_live(self, instance_id: UUID, now: datetime | None = None) -> bool:
        record = self._session.get(RuntimeInstanceRecord, instance_id)
        now = now or self.database_now()
        return record is not None and record.state == "active" and self._utc(record.lease_expires_at) > now

    def _lock_live_instance(self, instance_id: UUID, now: datetime | None):
        # 所有权写操作统一先锁实例，再锁会话；数据库时间在取得锁后读取。
        self._serialize_sqlite_writes()
        record = self._session.scalar(select(RuntimeInstanceRecord).where(
            RuntimeInstanceRecord.id == instance_id).with_for_update())
        now = now or self.database_now()
        if record is None or record.state != "active" or self._utc(record.lease_expires_at) <= now:
            raise InstanceOwnershipError()
        return record, now

    def _serialize_sqlite_writes(self) -> None:
        if self._session.get_bind().dialect.name == "sqlite":
            # SQLite 无行锁：先取得写事务，再读租约，防止恢复与续租同时通过旧快照。
            self._session.execute(text("UPDATE runtime_instances SET state = state WHERE 1 = 0"))

    def renew_runtime_instance(self, instance_id: UUID, lease_seconds: float, now: datetime | None = None) -> None:
        record, now = self._lock_live_instance(instance_id, now)
        record.renewed_at = now
        record.lease_expires_at = now + timedelta(seconds=lease_seconds)
        self._session.flush()

    def recover_runtime_instances(self, now: datetime | None = None) -> int:
        self._serialize_sqlite_writes()
        injected_now = now
        now = now or self.database_now()
        candidates = self._session.scalars(select(RuntimeInstanceRecord).where(or_(
            RuntimeInstanceRecord.state == "closed",
            and_(RuntimeInstanceRecord.state == "active", RuntimeInstanceRecord.lease_expires_at <= now),
        )).with_for_update(skip_locked=True)).all()
        recovered = 0
        for instance in candidates:
            current = injected_now or self.database_now()
            if instance.state == "active" and self._utc(instance.lease_expires_at) > current:
                continue
            instance.state = "expired"
            self._session.flush()
            # 先持有实例锁并落入不可续租状态，再更新该实例的运行记录，事务原子提交。
            recovered += self._session.execute(update(AssistSessionRecord).where(
                AssistSessionRecord.runtime_instance_id == instance.id,
                AssistSessionRecord.state.in_(("active", "stopping")),
            ).values(state="interrupted", ended_at=current, end_reason="process_restart")).rowcount
        return recovered

    def close_runtime_instance(self, instance_id: UUID, now: datetime | None = None) -> None:
        record, now = self._lock_live_instance(instance_id, now)
        record.state = "closed"
        record.renewed_at = now
        record.lease_expires_at = now
        self._session.execute(update(AssistSessionRecord).where(
            AssistSessionRecord.runtime_instance_id == instance_id,
            AssistSessionRecord.state.in_(("active", "stopping")),
        ).values(state="interrupted", ended_at=now, end_reason="server_shutdown"))

    @staticmethod
    def _require_session_owner(record: AssistSessionRecord, instance_id: UUID) -> None:
        if record.runtime_instance_id != instance_id:
            raise InstanceOwnershipError("会话不属于当前运行实例", "CONNECTION_CONFLICT")

    def get_or_create_user(self, identity: VerifiedIdentity) -> User:
        self._session.execute(self._insert(UserRecord).values(
            id=uuid4(), issuer=identity.issuer, subject=identity.subject,
            state="active", created_at=datetime.now(timezone.utc),
        ).on_conflict_do_nothing(index_elements=["issuer", "subject"]))
        # PostgreSQL 中按用户先加锁，再处理设备，串行化同一用户的注册/撤销操作。
        record = self._session.scalar(select(UserRecord).where(
            UserRecord.issuer == identity.issuer, UserRecord.subject == identity.subject
        ).with_for_update())
        return User(record.id, record.state)

    def find_user(self, identity: VerifiedIdentity) -> User | None:
        """存续连接只读检查，不因心跳而创建用户或获取写锁。"""
        record = self._session.scalar(select(UserRecord).where(
            UserRecord.issuer == identity.issuer, UserRecord.subject == identity.subject,
        ))
        return None if record is None else User(record.id, record.state)

    def find_owned_device(self, user_id: UUID, device_id: UUID) -> Device | None:
        record = self._session.scalar(select(DeviceRecord).where(
            DeviceRecord.id == device_id, DeviceRecord.user_id == user_id,
        ))
        return None if record is None else self._device(record)

    @staticmethod
    def _device(record: DeviceRecord) -> Device:
        return Device(record.id, record.user_id, record.state, record.revoked_at)

    def register_device(self, user_id: UUID, installation_id: UUID, label: str, app_version: str) -> Device:
        self._session.execute(self._insert(DeviceRecord).values(
            id=uuid4(), user_id=user_id, installation_id=installation_id, label=label,
            app_version=app_version, platform="android", state="active",
            created_at=datetime.now(timezone.utc), revoked_at=None,
        ).on_conflict_do_nothing(index_elements=["user_id", "installation_id"]))
        record = self._session.scalar(select(DeviceRecord).where(
            DeviceRecord.user_id == user_id, DeviceRecord.installation_id == installation_id
        ).with_for_update())
        if record.state == "active":
            record.label = label
            record.app_version = app_version
        return self._device(record)

    def get_owned_device(self, user_id: UUID, device_id: UUID) -> Device | None:
        record = self._session.scalar(select(DeviceRecord).where(
            DeviceRecord.id == device_id, DeviceRecord.user_id == user_id
        ).with_for_update())
        return None if record is None else self._device(record)

    def revoke_device(self, user_id: UUID, device_id: UUID) -> Device:
        record = self._session.scalar(select(DeviceRecord).where(
            DeviceRecord.id == device_id, DeviceRecord.user_id == user_id
        ).with_for_update())
        record.state = "revoked"
        record.revoked_at = datetime.now(timezone.utc)
        return self._device(record)

    def get_settings(self, user_id: UUID) -> UserSettingsRecord | None:
        return self._session.scalar(
            select(UserSettingsRecord).where(UserSettingsRecord.user_id == user_id)
        )

    def save_settings(
        self,
        user_id: UUID,
        expected_revision: int,
        speech_enabled: bool,
        speech_rate: float,
        reminder_detail: str,
    ) -> UserSettingsRecord:
        record = self._session.scalar(
            select(UserSettingsRecord)
            .where(UserSettingsRecord.user_id == user_id)
            .with_for_update()
        )
        now = datetime.now(timezone.utc)
        if record is None:
            if expected_revision != 0:
                raise IdentityError("REVISION_CONFLICT", "偏好版本冲突")
            record = UserSettingsRecord(
                user_id=user_id,
                schema_version=1,
                revision=1,
                speech_enabled=speech_enabled,
                speech_rate=speech_rate,
                reminder_detail=reminder_detail,
                updated_at=now,
            )
            self._session.add(record)
            self._session.flush()
            return record
        if record.revision != expected_revision:
            raise IdentityError("REVISION_CONFLICT", "偏好版本冲突")
        record.revision += 1
        record.speech_enabled = speech_enabled
        record.speech_rate = speech_rate
        record.reminder_detail = reminder_detail
        record.updated_at = now
        self._session.flush()
        return record

    def create_assist_session(
        self, user_id: UUID, device_id: UUID, *, started_at: datetime | None = None
    ) -> AssistSessionRecord:
        record = AssistSessionRecord(
            id=uuid4(),
            user_id=user_id,
            device_id=device_id,
            state="created",
            started_at=started_at or datetime.now(timezone.utc),
            ended_at=None,
            end_reason=None,
            frames_received=0,
            frames_processed=0,
            frames_dropped=0,
        )
        self._session.add(record)
        self._session.flush()
        return record

    def create_session_idempotently(
        self, user_id: UUID, device_id: UUID, key: UUID, fingerprint: str, *, now: datetime | None = None
    ) -> AssistSessionRecord:
        """调用者先锁定用户行；同键重试、创建会话和记录幂等结果保持一个事务。"""
        operation = "create_assist_session_v2"
        now = now or datetime.now(timezone.utc)
        previous = self._session.get(RequestDeduplicationRecord, (user_id, operation, key))
        if previous is not None:
            expires_at = previous.expires_at
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=timezone.utc)
            if expires_at > now:
                if previous.request_fingerprint != fingerprint:
                    raise IdentityError("IDEMPOTENCY_CONFLICT", "幂等键已用于不同的创建请求")
                record = self.get_assist_session(user_id, previous.session_id)
                if record is None:
                    raise IdentityError("INTERNAL_ERROR", "幂等记录关联的会话不可用")
                return record
            self._session.delete(previous)
            self._session.flush()
        record = self.create_assist_session(user_id, device_id, started_at=now)
        self._session.add(RequestDeduplicationRecord(
            user_id=user_id, operation=operation, key=key, request_fingerprint=fingerprint,
            session_id=record.id, created_at=now, expires_at=now + timedelta(hours=24),
        ))
        self._session.flush()
        return record

    def get_assist_session(self, user_id: UUID, session_id: UUID) -> AssistSessionRecord | None:
        return self._session.scalar(
            select(AssistSessionRecord).where(
                AssistSessionRecord.id == session_id,
                AssistSessionRecord.user_id == user_id,
            )
        )

    def list_assist_sessions(
        self, user_id: UUID, limit: int = 50, cursor: UUID | None = None
    ) -> list[AssistSessionRecord]:
        query = select(AssistSessionRecord).where(AssistSessionRecord.user_id == user_id)
        if cursor is not None:
            # 游标只是位置，不是权限；必须先在本人记录中找到锚点。
            anchor = self.get_assist_session(user_id, cursor)
            if anchor is None:
                raise IdentityError("BAD_MESSAGE", "分页游标无效")
            query = query.where(or_(
                AssistSessionRecord.started_at < anchor.started_at,
                and_(AssistSessionRecord.started_at == anchor.started_at, AssistSessionRecord.id < anchor.id),
            ))
        query = query.order_by(AssistSessionRecord.started_at.desc(), AssistSessionRecord.id.desc()).limit(limit)
        return list(self._session.scalars(query))

    def expire_unconnected_sessions(
        self, cutoff: datetime, ended_at: datetime, user_id: UUID | None = None
    ) -> int:
        query = update(AssistSessionRecord).where(
            AssistSessionRecord.state == "created", AssistSessionRecord.started_at <= cutoff,
        )
        if user_id is not None:
            query = query.where(AssistSessionRecord.user_id == user_id)
        # 与激活操作竞争时由数据库状态条件决定唯一胜者，绝不全局回收 active/stopping。
        return self._session.execute(query.values(
            state="interrupted", ended_at=ended_at, end_reason="start_timeout",
        )).rowcount

    def mark_assist_session_active(
        self, user_id: UUID, session_id: UUID, *, instance_id: UUID,
        instance_now: datetime | None = None, created_after: datetime | None = None
    ) -> AssistSessionRecord | None:
        self._lock_live_instance(instance_id, instance_now)
        # 数据库条件更新只允许一次 created→active，独立 API 实例也不能重复激活。
        query = update(AssistSessionRecord).where(
            AssistSessionRecord.id == session_id, AssistSessionRecord.user_id == user_id,
            AssistSessionRecord.state == "created",
            AssistSessionRecord.runtime_instance_id.is_(None),
        )
        if created_after is not None:
            query = query.where(AssistSessionRecord.started_at > created_after)
        changed = self._session.execute(query.values(state="active", runtime_instance_id=instance_id)).rowcount
        if changed != 1:
            return None
        return self.get_assist_session(user_id, session_id)

    def mark_assist_session_stopping(
        self, user_id: UUID, session_id: UUID, *, instance_id: UUID, instance_now: datetime | None = None
    ) -> AssistSessionRecord | None:
        """只标记停止中；结束时间、结束原因和最终计数等真实执行完成后再写。"""
        self._lock_live_instance(instance_id, instance_now)
        record = self._session.scalar(select(AssistSessionRecord).where(
            AssistSessionRecord.id == session_id, AssistSessionRecord.user_id == user_id
        ).with_for_update())
        if record is not None and record.state not in ("ended", "interrupted"):
            self._require_session_owner(record, instance_id)
            record.state = "stopping"
            self._session.flush()
        return record

    def finish_assist_session(
        self,
        user_id: UUID,
        session_id: UUID,
        state: str,
        end_reason: str,
        frames_received: int,
        frames_processed: int,
        frames_dropped: int,
        *,
        instance_id: UUID,
        instance_now: datetime | None = None,
        ended_at: datetime | None = None,
    ) -> AssistSessionRecord | None:
        self._lock_live_instance(instance_id, instance_now)
        record = self._session.scalar(
            select(AssistSessionRecord)
            .where(AssistSessionRecord.id == session_id, AssistSessionRecord.user_id == user_id)
            .with_for_update()
        )
        if record is None:
            return None
        if record.state in ("ended", "interrupted"):
            return record
        if record.state != "created" or record.runtime_instance_id is not None:
            self._require_session_owner(record, instance_id)
        record.state = state
        record.ended_at = ended_at or datetime.now(timezone.utc)
        record.end_reason = end_reason
        record.frames_received = frames_received
        record.frames_processed = frames_processed
        record.frames_dropped = frames_dropped
        self._session.flush()
        return record


class IdentityDatabase:
    def __init__(self, url: str) -> None:
        options = {"check_same_thread": False, "timeout": 5} if url.startswith("sqlite") else {}
        self.engine = create_engine(url, pool_pre_ping=True, connect_args=options, hide_parameters=True)
        if self.engine.dialect.name not in ("postgresql", "sqlite"):
            self.engine.dispose()
            raise ValueError("仅支持 PostgreSQL 或开发测试用 SQLite")
        if self.engine.dialect.name == "sqlite":
            event.listen(self.engine, "connect", self._sqlite_foreign_keys)
        self._sessions = sessionmaker(self.engine, expire_on_commit=False)

    @staticmethod
    def _sqlite_foreign_keys(connection, connection_record) -> None:
        connection.execute("PRAGMA foreign_keys=ON")

    @contextmanager
    def transaction(self) -> Iterator[SqlIdentityRepository]:
        # 离开用例时统一提交；业务异常或写入异常会自动回滚并关闭连接。
        with self._sessions.begin() as session:
            yield SqlIdentityRepository(session)

    def assert_schema(self) -> None:
        with self.engine.connect() as connection:
            revision = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
        if revision != SCHEMA_REVISION:
            raise RuntimeError("数据库版本不匹配，请先运行 Alembic 迁移")

    def close(self) -> None:
        self.engine.dispose()

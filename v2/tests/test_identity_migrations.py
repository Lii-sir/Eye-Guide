"""迁移可在空库执行、降级再升级，并与 ORM 模型保持一致。"""

import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError

from eyeguide.adapters.identity_models import IdentityBase
from eyeguide.adapters.identity_store import IdentityDatabase, SCHEMA_REVISION
from eyeguide.application.identity_service import IdentityService
from eyeguide.domain.identity import VerifiedIdentity
from identity_support import PROJECT_ROOT, migrate


class IdentityMigrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        path = Path(self.directory.name) / "migration.sqlite3"
        self.database = IdentityDatabase("sqlite+pysqlite:///" + path.as_posix())
        self.addCleanup(self.database.close)

    def test_upgrade_and_model_consistency(self) -> None:
        migrate(self.database)
        self.database.assert_schema()
        self.assertEqual(
            set(inspect(self.database.engine).get_table_names()),
            {"users", "devices", "user_settings", "assist_sessions", "request_deduplications", "runtime_instances", "alembic_version"},
        )
        with self.database.engine.connect() as connection:
            context = MigrationContext.configure(connection)
            self.assertEqual(compare_metadata(context, IdentityBase.metadata), [])

    def test_downgrade_then_upgrade(self) -> None:
        migrate(self.database)
        config = Config(str(PROJECT_ROOT / "alembic.ini"))
        with self.database.engine.begin() as connection:
            config.attributes["connection"] = connection
            command.downgrade(config, "base")
        self.assertNotIn("users", inspect(self.database.engine).get_table_names())
        migrate(self.database)
        self.database.assert_schema()

    def test_existing_sessions_survive_upgrade_from_0002(self) -> None:
        migrate(self.database, "0002_settings_sessions")
        identity = VerifiedIdentity("https://migration.example.invalid", "existing-user")
        service = IdentityService(self.database)
        device = service.register_device(identity, uuid4(), "phone", "0.1.0")
        session_id = uuid4()
        with self.database.engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO assist_sessions (id, user_id, device_id, state, started_at, frames_received, frames_processed, frames_dropped) "
                "VALUES (:id, :user, :device, 'created', CURRENT_TIMESTAMP, 0, 0, 0)"
            ), {"id": session_id.hex, "user": device.user_id.hex, "device": device.device_id.hex})
        migrate(self.database)
        self.database.assert_schema()
        with self.database.transaction() as repository:
            restored = repository.get_assist_session(device.user_id, session_id)
        self.assertEqual(restored.id, session_id)
        self.assertEqual(restored.state, "created")
        with self.database.engine.connect() as connection:
            self.assertEqual(connection.execute(text("SELECT count(*) FROM request_deduplications")).scalar(), 0)

    def test_future_schema_is_not_silently_accepted(self) -> None:
        migrate(self.database)
        with self.database.engine.begin() as connection:
            connection.execute(text("UPDATE alembic_version SET version_num='future'"))
        with self.assertRaises(RuntimeError):
            self.database.assert_schema()

    def test_owner_migration_preserves_existing_session_and_idempotency(self) -> None:
        migrate(self.database, "0004_session_expiry")
        # 旧库不能通过新 ORM 读取尚未存在的列，用原 SQL 构造迁移前数据。
        user_id, device_id, session_id, key = (uuid4().hex for _ in range(4))
        with self.database.engine.begin() as connection:
            connection.execute(text("INSERT INTO users VALUES (:id, 'issuer', 'subject', 'active', CURRENT_TIMESTAMP)"), {"id": user_id})
            connection.execute(text(
                "INSERT INTO devices (id, user_id, installation_id, label, app_version, platform, state, created_at) "
                "VALUES (:id, :user, :installation, 'phone', '0.1.0', 'android', 'active', CURRENT_TIMESTAMP)"
            ), {"id": device_id, "user": user_id, "installation": uuid4().hex})
            connection.execute(text(
                "INSERT INTO assist_sessions (id, user_id, device_id, state, started_at, frames_received, frames_processed, frames_dropped) "
                "VALUES (:id, :user, :device, 'active', CURRENT_TIMESTAMP, 4, 3, 1)"
            ), {"id": session_id, "user": user_id, "device": device_id})
            connection.execute(text(
                "INSERT INTO request_deduplications VALUES (:user, 'create_assist_session_v2', :key, :fingerprint, :session, CURRENT_TIMESTAMP, datetime(CURRENT_TIMESTAMP, '+1 day'))"
            ), {"user": user_id, "key": key, "fingerprint": "a" * 64, "session": session_id})
        migrate(self.database)
        with self.database.engine.connect() as connection:
            self.assertEqual(connection.execute(text("SELECT session_id FROM request_deduplications")).scalar_one(), session_id)
            self.assertEqual(tuple(connection.execute(text(
                "SELECT state, runtime_instance_id, frames_processed FROM assist_sessions"
            )).one()), ("active", None, 3))

    def test_database_constraints_reject_invalid_states(self) -> None:
        migrate(self.database)
        with self.assertRaises(IntegrityError), self.database.engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO users (id, issuer, subject, state, created_at) "
                "VALUES ('00000000000000000000000000000001', 'issuer', 'subject', 'invalid', CURRENT_TIMESTAMP)"
            ))

    def test_postgres_offline_sql(self) -> None:
        output = io.StringIO()
        config = Config(str(PROJECT_ROOT / "alembic.ini"), output_buffer=output)
        with patch.dict("os.environ", {"EYEGUIDE_DATABASE_URL": "postgresql+psycopg://localhost/unused"}):
            command.upgrade(config, "head", sql=True)
        sql = output.getvalue()
        self.assertIn("CREATE TABLE users", sql)
        self.assertIn("UUID", sql)
        self.assertIn("FOREIGN KEY", sql)
        self.assertIn(SCHEMA_REVISION, sql)

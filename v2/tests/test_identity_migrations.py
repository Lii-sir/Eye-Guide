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
            {"users", "devices", "user_settings", "assist_sessions", "request_deduplications", "alembic_version"},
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
        with self.database.transaction() as repository:
            original = repository.create_assist_session(device.user_id, device.device_id)
        migrate(self.database)
        self.database.assert_schema()
        with self.database.transaction() as repository:
            restored = repository.get_assist_session(device.user_id, original.id)
        self.assertEqual(restored.id, original.id)
        self.assertEqual(restored.state, "created")
        with self.database.engine.connect() as connection:
            self.assertEqual(connection.execute(text("SELECT count(*) FROM request_deduplications")).scalar(), 0)

    def test_future_schema_is_not_silently_accepted(self) -> None:
        migrate(self.database)
        with self.database.engine.begin() as connection:
            connection.execute(text("UPDATE alembic_version SET version_num='future'"))
        with self.assertRaises(RuntimeError):
            self.database.assert_schema()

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

"""临时库实际备份/独立恢复与保护边界；不连接用户生产库。"""

from contextlib import ExitStack
import json
import os
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from eyeguide.adapters.identity_store import IdentityDatabase, SCHEMA_REVISION
from eyeguide.domain.identity import VerifiedIdentity
from eyeguide.operations.backup import OperationError, backup_database, inspect_backup, restore_database, sqlite_summary
from eyeguide.operations.deployment import load_configuration, preflight
from identity_support import migrate


class OperationsTests(unittest.TestCase):
    def test_sqlite_backup_restore_records_and_refuse_overwrite_or_corruption(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as cleanup:
            root = Path(directory)
            source = root / "source.sqlite"
            database = IdentityDatabase("sqlite+pysqlite:///" + source.as_posix())
            cleanup.callback(database.close)
            migrate(database)
            identity = VerifiedIdentity("https://issuer.example.invalid", "private-subject")
            with database.transaction() as repository:
                user = repository.get_or_create_user(identity)
                device = repository.register_device(user.user_id, uuid4(), "private-device", "0.2.0")
                repository.save_settings(user.user_id, 0, True, 1.25, "detailed")
                instance = uuid4()
                repository.register_runtime_instance(instance, 30)
                record = repository.create_assist_session(user.user_id, device.device_id)
                repository.mark_assist_session_active(user.user_id, record.id, instance_id=instance)
                repository.finish_assist_session(user.user_id, record.id, "ended", "user_stop", 5, 4, 1, instance_id=instance)
                repository.close_runtime_instance(instance)
            url = "sqlite+pysqlite:///" + source.as_posix()
            manifest = backup_database(url, root / "backup")
            self.assertNotIn("private-subject", json.dumps(manifest))
            self.assertNotIn("private-device", json.dumps(manifest))
            self.assertEqual(inspect_backup(root / "backup", SCHEMA_REVISION), manifest)
            restored = restore_database(root / "backup", sqlite_target=root / "restored.sqlite")
            self.assertTrue(restored["verified"])
            self.assertFalse(restored["switched"])
            self.assertEqual(sqlite_summary(source), sqlite_summary(root / "restored.sqlite"))
            with self.assertRaises(OperationError) as existing:
                restore_database(root / "backup", sqlite_target=source)
            self.assertEqual(existing.exception.code, "RESTORE_TARGET_EXISTS")
            with self.assertRaises(OperationError) as incompatible:
                restore_database(root / "backup", sqlite_target=root / "not-created.sqlite", expected_revision="0001_identity_devices")
            self.assertEqual(incompatible.exception.code, "SCHEMA_INCOMPATIBLE")
            self.assertFalse((root / "not-created.sqlite").exists())
            payload = root / "backup/database.sqlite"
            with payload.open("ab") as stream:
                stream.write(b"corruption")
            with self.assertRaises(OperationError) as bad:
                restore_database(root / "backup", sqlite_target=root / "corrupt-target.sqlite")
            self.assertEqual(bad.exception.code, "BACKUP_HASH_MISMATCH")
            self.assertFalse((root / "corrupt-target.sqlite").exists())

    def test_preflight_port_and_production_cannot_use_local_defaults(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {}, clear=True):
            os.environ["EYEGUIDE_RUN_DIR"] = directory
            with socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                os.environ["EYEGUIDE_PORT"] = str(listener.getsockname()[1])
                report = preflight("local-fake")
                self.assertFalse(report["ready_to_launch"])
                self.assertFalse(next(c for c in report["checks"] if c["name"] == "port")["ok"])
            production = preflight("production", check_connections=False)
            self.assertFalse(production["ready_to_launch"])
            self.assertFalse(next(c for c in production["checks"] if c["name"] == "production_real_backend")["ok"])
            os.environ["EYEGUIDE_NAVIGATION_PROVIDER"] = "amap"
            os.environ["EYEGUIDE_AMAP_WEB_API_KEY"] = "CHANGE_ME"
            no_map_key = preflight("production", check_connections=False)
            self.assertFalse(next(c for c in no_map_key["checks"] if c["name"] == "amap_web_key")["ok"])
            config = Path(directory) / "config.env"
            config.write_text('EYEGUIDE_PORT=8443\nEYEGUIDE_RUN_DIR="literal-$value"\n', encoding="utf-8")
            load_configuration(config)
            self.assertEqual(os.environ["EYEGUIDE_RUN_DIR"], directory)

"""可选 PostgreSQL 实测：仅在显式提供测试库 URL 时运行，使用随机独立 schema。"""

import os
import unittest
from uuid import uuid4

from sqlalchemy import create_engine, event, text

from eyeguide.adapters.identity_store import IdentityDatabase
from eyeguide.application.identity_service import IdentityService
from eyeguide.application.runtime_instance import InstanceLeasePolicy, RuntimeInstanceService
from eyeguide.domain.identity import IdentityError, VerifiedIdentity
from identity_support import ISSUER, migrate


@unittest.skipUnless(os.environ.get("EYEGUIDE_TEST_POSTGRES_URL"), "未配置 PostgreSQL 测试库")
class PostgresIdentityTests(unittest.TestCase):
    def test_migration_and_identity_lifecycle(self) -> None:
        url = os.environ["EYEGUIDE_TEST_POSTGRES_URL"]
        if not url.startswith("postgresql+psycopg://"):
            self.fail("测试 URL 必须使用 PostgreSQL psycopg 驱动")
        admin = create_engine(url, hide_parameters=True)
        schema = "eyeguide_test_" + uuid4().hex
        database = None
        try:
            # schema 名完全由本测试生成，清理范围不包含其他现有 schema。
            with admin.begin() as connection:
                connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            database = IdentityDatabase(url)

            @event.listens_for(database.engine, "connect")
            def select_test_schema(connection, record):
                with connection.cursor() as cursor:
                    cursor.execute(f'SET search_path TO "{schema}"')
                connection.commit()

            migrate(database)
            database.assert_schema()
            service = IdentityService(database)
            instance = RuntimeInstanceService(database, InstanceLeasePolicy())
            instance.start()
            alice = VerifiedIdentity(ISSUER, "alice")
            bob = VerifiedIdentity(ISSUER, "bob")
            installation = uuid4()
            device = service.register_device(alice, installation, "phone", "0.1.0")
            self.assertEqual(service.register_device(alice, installation, "phone", "0.1.0").device_id, device.device_id)
            key = uuid4()
            with database.transaction() as repository:
                user = repository.get_or_create_user(alice)
                first_session = repository.create_session_idempotently(user.user_id, device.device_id, key, "a" * 64)
            with database.transaction() as repository:
                user = repository.get_or_create_user(alice)
                retry = repository.create_session_idempotently(user.user_id, device.device_id, key, "a" * 64)
                self.assertEqual(retry.id, first_session.id)
                second_session = repository.create_session_idempotently(user.user_id, device.device_id, uuid4(), "b" * 64)
            with database.transaction() as repository:
                self.assertEqual(repository.mark_assist_session_active(user.user_id, first_session.id, instance_id=instance.instance_id).state, "active")
            with database.transaction() as repository:
                self.assertIsNone(repository.mark_assist_session_active(user.user_id, first_session.id, instance_id=instance.instance_id))
            with database.transaction() as repository:
                page = repository.list_assist_sessions(device.user_id, limit=1)
                self.assertEqual(page[0].id, second_session.id)
                following = repository.list_assist_sessions(device.user_id, limit=1, cursor=second_session.id)
                self.assertEqual(following[0].id, first_session.id)
            with self.assertRaises(IdentityError) as caught:
                service.revoke_device(bob, device.device_id)
            self.assertEqual(caught.exception.code, "NOT_FOUND")
            self.assertEqual(service.revoke_device(alice, device.device_id).state, "revoked")
            with self.assertRaises(IdentityError):
                service.register_device(alice, installation, "phone", "0.1.0")
        finally:
            if database is not None:
                database.close()
            try:
                with admin.begin() as connection:
                    connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            finally:
                admin.dispose()

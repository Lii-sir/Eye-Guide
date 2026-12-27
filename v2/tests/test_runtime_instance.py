"""实例租约的三个关键行为；使用隔离 SQLite 和可控时钟，不冒充 PostgreSQL 实测。"""

from datetime import datetime, timezone
from contextlib import ExitStack
from pathlib import Path
import tempfile
import time
import unittest
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select, update
from starlette.websockets import WebSocketDisconnect

from eyeguide.adapters.identity_models import AssistSessionRecord, RuntimeInstanceRecord
from eyeguide.adapters.identity_store import IdentityDatabase
from eyeguide.adapters.fake import SystemClock
from eyeguide.application.identity_service import IdentityService
from eyeguide.application.runtime_instance import InstanceLeasePolicy, RuntimeInstanceService
from eyeguide.domain.identity import InstanceOwnershipError, VerifiedIdentity
from eyeguide.contracts.examples import JPEG_B64
from eyeguide.entrypoints.api.v2_app import create_app
from eyeguide.runtime.connection_lease import ConnectionPolicy
from eyeguide.runtime.session_manager import SessionManager
from identity_support import ISSUER, TokenFixture, migrate
from test_connection_guard import ManualClock
from test_session_stopping import BlockingVision


class RuntimeInstanceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.database = IdentityDatabase("sqlite:///" + (Path(directory.name) / "instances.db").as_posix())
        self.addCleanup(self.database.close)
        migrate(self.database)
        self.clock = ManualClock()
        self.tokens = TokenFixture()
        jwks = self.tokens.mock_jwks()
        jwks.start()
        self.addCleanup(jwks.stop)
        self.headers = {"Authorization": "Bearer " + self.tokens.token()}

    def app(self, policy, **options):
        return create_app(self.database, self.tokens.verifier, clock=self.clock, instance_policy=policy,
                          connection_policy=ConnectionPolicy(check_interval_seconds=0.025), **options)

    def instance_row(self, instance):
        with self.database.engine.connect() as connection:
            return connection.execute(select(RuntimeInstanceRecord).where(
                RuntimeInstanceRecord.id == instance.instance_id)).one()

    def create_session(self, client, device_id=None):
        if device_id is None:
            device_id = client.post("/api/v2/devices", headers=self.headers, json={
                "installation_id": str(uuid4()), "label": "phone", "app_version": "0.1.0",
            }).json()["device_id"]
        response = client.post("/api/v2/assist-sessions", headers={
            **self.headers, "Idempotency-Key": str(uuid4()),
        }, json={"device_id": device_id, "protocol_version": "2.0"})
        self.assertEqual(response.status_code, 201)
        return response.json()["session_id"]

    def test_periodic_renewal_extends_lease_and_shutdown_closes_identity(self):
        app = self.app(InstanceLeasePolicy(1, 0.025))
        instance = app.state.runtime_instance
        with TestClient(app):
            previous = self.instance_row(instance).lease_expires_at
            for _ in range(2):
                self.clock.wall += 600
                deadline = time.monotonic() + 2
                while time.monotonic() < deadline:
                    current = self.instance_row(instance).lease_expires_at
                    if current > previous:
                        break
                    time.sleep(0.01)
                self.assertGreater(current, previous)
                instance.ensure_available()
                previous = current
        self.assertEqual(self.instance_row(instance).state, "closed")
        self.assertNotEqual(instance.instance_id, self.app(InstanceLeasePolicy()).state.runtime_instance.instance_id)

    def test_startup_recovers_only_expired_owners_and_preserves_summary(self):
        expired = RuntimeInstanceService(self.database, InstanceLeasePolicy(1, 0.1), self.clock)
        healthy = RuntimeInstanceService(self.database, InstanceLeasePolicy(60, 5), self.clock)
        expired.start()
        healthy.start()
        device = IdentityService(self.database).register_device(VerifiedIdentity(ISSUER, "alice"), uuid4(), "phone", "0.1.0")
        ids = []
        with self.database.transaction() as repository:
            for instance in (expired, expired, healthy, None):
                record = repository.create_assist_session(device.user_id, device.device_id)
                ids.append(record.id)
                if instance is not None:
                    repository.mark_assist_session_active(device.user_id, record.id,
                        instance_id=instance.instance_id, instance_now=instance.write_time())
            repository.mark_assist_session_stopping(device.user_id, ids[1],
                instance_id=expired.instance_id, instance_now=expired.write_time())
        with self.database.engine.begin() as connection:
            connection.execute(update(AssistSessionRecord).where(AssistSessionRecord.id == ids[0]).values(
                frames_received=4, frames_processed=3, frames_dropped=1))
            connection.execute(update(AssistSessionRecord).where(AssistSessionRecord.id == ids[3]).values(state="active"))
        self.clock.wall += 1100
        recovered = RuntimeInstanceService(self.database, InstanceLeasePolicy(), self.clock)
        recovered.start()
        self.assertEqual(recovered.recover(), 0)  # 重复恢复不改写终态和计数。
        with self.database.transaction() as repository:
            records = [repository.get_assist_session(device.user_id, item) for item in ids]
        self.assertEqual([(row.state, row.end_reason) for row in records], [
            ("interrupted", "process_restart"), ("interrupted", "process_restart"), ("active", None), ("active", None)])
        self.assertEqual((records[0].frames_received, records[0].frames_processed, records[0].frames_dropped), (4, 3, 1))
        healthy.ensure_available()
        with self.assertRaises(InstanceOwnershipError), self.database.transaction() as repository:
            repository.finish_assist_session(device.user_id, ids[2], "ended", "user_stop", 0, 0, 0,
                instance_id=recovered.instance_id, instance_now=recovered.write_time())

    def test_expired_instance_cannot_renew_write_or_keep_stream_and_new_session_works(self):
        pipeline = BlockingVision()
        manager = SessionManager(lambda: pipeline, SystemClock())
        old_app = self.app(InstanceLeasePolicy(1, 0.8), session_manager=manager)
        old = old_app.state.runtime_instance
        with TestClient(old_app) as client, ExitStack() as cleanup:
            cleanup.callback(pipeline.release.set)
            session_id = self.create_session(client)
            user_id = UUID(client.get("/api/v2/me", headers=self.headers).json()["user_id"])
            with client.websocket_connect(f"/api/v2/assist-sessions/{session_id}/stream", headers=self.headers) as ws:
                ready = ws.receive_json()
                ws.send_json({"type": "sensor.frame", "protocol_version": "2.0", "session_id": session_id,
                              "connection_id": ready["connection_id"], "seq": 1, "frame_id": str(uuid4()),
                              "captured_elapsed_ms": 1000.0, "width": 2, "height": 2, "image_jpeg_b64": JPEG_B64})
                self.assertEqual(ws.receive_json()["type"], "frame.accepted")
                self.assertTrue(pipeline.started.wait(2))
                self.clock.wall += 1100
                new_app = self.app(InstanceLeasePolicy())
                with TestClient(new_app) as restarted:
                    self.assertEqual(ws.receive_json()["error"]["code"], "SESSION_CLOSED")
                    with self.assertRaises(WebSocketDisconnect) as caught:
                        ws.receive_json()
                    self.assertEqual(caught.exception.code, 1001)
                    self.assertEqual(client.get("/api/v2/me", headers=self.headers).status_code, 409)
                    current = datetime.fromtimestamp(self.clock.wall / 1000, tz=timezone.utc)
                    # 直接检查仓储守卫，避免只验证服务层的内存标志。
                    for operation in (
                        lambda repo: repo.renew_runtime_instance(old.instance_id, 30, current),
                        lambda repo: repo.mark_assist_session_active(user_id, UUID(session_id), instance_id=old.instance_id, instance_now=current),
                        lambda repo: repo.mark_assist_session_stopping(user_id, UUID(session_id), instance_id=old.instance_id, instance_now=current),
                        lambda repo: repo.finish_assist_session(user_id, UUID(session_id), "ended", "user_stop", 99, 99, 0,
                            instance_id=old.instance_id, instance_now=current),
                    ):
                        with self.assertRaises(InstanceOwnershipError), self.database.transaction() as repository:
                            operation(repository)
                    view = restarted.get(f"/api/v2/assist-sessions/{session_id}", headers=self.headers).json()
                    self.assertEqual((view["state"], view["end_reason"], view["summary"]["frames_processed"]),
                                     ("interrupted", "process_restart", 0))
                    # 失去所有权后，等实际 worker 停止才释放旧进程配额。
                    self.assertIsNone(old_app.state.resource_budget.connections.claim(UUID(session_id), user_id))
                    pipeline.release.set()
                    deadline = time.monotonic() + 2
                    ticket = None
                    while time.monotonic() < deadline:
                        ticket = old_app.state.resource_budget.connections.claim(UUID(session_id), user_id)
                        if ticket is not None:
                            break
                        time.sleep(0.01)
                    self.assertIsNotNone(ticket)
                    old_app.state.resource_budget.connections.release(UUID(session_id), ticket)
                    # 旧推理真实返回也不得把已恢复的摘要写成正常结束或覆盖计数。
                    self.assertEqual(restarted.get(f"/api/v2/assist-sessions/{session_id}", headers=self.headers).json(), view)
                    fresh = self.create_session(restarted)
                    with restarted.websocket_connect(f"/api/v2/assist-sessions/{fresh}/stream", headers=self.headers) as new_ws:
                        ready = new_ws.receive_json()
                        new_ws.send_json({"type": "session.stop", "protocol_version": "2.0", "session_id": fresh,
                                          "connection_id": ready["connection_id"], "seq": 1, "reason": "user_stop"})
                        self.assertEqual(new_ws.receive_json()["state"], "ended")

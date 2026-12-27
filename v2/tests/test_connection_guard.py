"""连接建立后的撤销、身份失效与心跳租约，不依赖真实身份服务或模型。"""

import asyncio
from pathlib import Path
import tempfile
import threading
import time
import unittest
from uuid import UUID, uuid4
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError
from starlette.websockets import WebSocketDisconnect

from eyeguide.adapters.fake import SystemClock
from eyeguide.application.runtime_instance import InstanceLeasePolicy
from eyeguide.contracts.examples import JPEG_B64
from eyeguide.adapters.identity_models import AssistSessionRecord, UserRecord
from eyeguide.adapters.identity_store import IdentityDatabase
from eyeguide.domain.identity import IdentityError
from eyeguide.entrypoints.api.v2_app import create_app
from eyeguide.entrypoints.api.v2_sessions import DEFAULT_LIMITS
from eyeguide.runtime.connection_lease import ConnectionLease, ConnectionPolicy
from eyeguide.runtime.session_manager import SessionManager
from identity_support import TokenFixture, migrate
from test_session_stopping import BlockingVision


class ManualClock:
    def __init__(self):
        self.wall = time.time() * 1000
        self.elapsed = 0.0

    def wall_ms(self):
        return self.wall

    def monotonic(self):
        return self.elapsed


class ConnectionGuardTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.database = IdentityDatabase("sqlite:///" + (Path(directory.name) / "lease.db").as_posix())
        self.addCleanup(self.database.close)
        migrate(self.database)
        self.tokens = TokenFixture()
        jwks = self.tokens.mock_jwks()
        jwks.start()
        self.addCleanup(jwks.stop)
        self.headers = {"Authorization": "Bearer " + self.tokens.token()}

    def app(self, **overrides):
        options = {
            "session_limits": DEFAULT_LIMITS.model_copy(update={"heartbeat_interval_ms": 50, "idle_timeout_ms": 500}),
            "connection_policy": ConnectionPolicy(check_interval_seconds=0.025),
        }
        options.update(overrides)
        return create_app(self.database, self.tokens.verifier, **options)

    def closed(self, ws, code):
        with self.assertRaises(WebSocketDisconnect) as caught:
            ws.receive_json()
        self.assertEqual(caught.exception.code, code)

    def frame(self, session_id, connection_id, seq=1):
        return {
            "type": "sensor.frame", "protocol_version": "2.0", "session_id": session_id,
            "connection_id": connection_id, "seq": seq, "frame_id": str(uuid4()),
            "captured_elapsed_ms": 1000.0, "width": 2, "height": 2,
            "image_jpeg_b64": JPEG_B64,
        }

    def session(self, client):
        device_id = client.post("/api/v2/devices", headers=self.headers, json={
            "installation_id": str(uuid4()), "label": "phone", "app_version": "0.1.0",
        }).json()["device_id"]
        session_id = client.post("/api/v2/assist-sessions", headers={
            **self.headers, "Idempotency-Key": str(uuid4()),
        }, json={"device_id": device_id, "protocol_version": "2.0"}).json()["session_id"]
        return device_id, session_id

    def test_revocation_without_new_messages_stops_connection(self) -> None:
        with TestClient(self.app()) as client:
            device_id, session_id = self.session(client)
            with client.websocket_connect(f"/api/v2/assist-sessions/{session_id}/stream", headers=self.headers) as ws:
                ws.receive_json()
                response = client.post(f"/api/v2/devices/{device_id}/revoke", headers=self.headers)
                self.assertEqual(response.status_code, 200)
                deadline = time.monotonic() + 2
                while time.monotonic() < deadline:
                    record = client.get(f"/api/v2/assist-sessions/{session_id}", headers=self.headers).json()
                    if record["state"] == "interrupted":
                        break
                    time.sleep(0.01)
                self.assertEqual(record["state"], "interrupted")
                self.assertEqual(record["end_reason"], "device_revoked")

    def test_idle_connection_expires_without_client_messages(self) -> None:
        limits = DEFAULT_LIMITS.model_copy(update={"heartbeat_interval_ms": 20, "idle_timeout_ms": 120})
        with TestClient(self.app(session_limits=limits)) as client:
            _, session_id = self.session(client)
            with client.websocket_connect(f"/api/v2/assist-sessions/{session_id}/stream", headers=self.headers) as ws:
                ready = ws.receive_json()
                self.assertEqual(ready["limits"]["idle_timeout_ms"], 120)
                self.assertEqual(ws.receive_json()["error"]["code"], "SESSION_CLOSED")
                self.closed(ws, 1001)
            record = client.get(f"/api/v2/assist-sessions/{session_id}", headers=self.headers).json()
            self.assertEqual(record["state"], "interrupted")
            self.assertEqual(record["end_reason"], "connection_lost")

    def test_invalid_messages_do_not_extend_lease(self) -> None:
        limits = DEFAULT_LIMITS.model_copy(update={"heartbeat_interval_ms": 20, "idle_timeout_ms": 120})
        with TestClient(self.app(session_limits=limits)) as client:
            _, session_id = self.session(client)
            with client.websocket_connect(f"/api/v2/assist-sessions/{session_id}/stream", headers=self.headers) as ws:
                ws.receive_json()
                deadline = time.monotonic() + 2
                while time.monotonic() < deadline:
                    ws.send_json({"invalid": True})
                    code = ws.receive_json()["error"]["code"]
                    if code == "SESSION_CLOSED":
                        break
                    self.assertEqual(code, "BAD_MESSAGE")
                self.assertEqual(code, "SESSION_CLOSED")
                self.closed(ws, 1001)

    def test_valid_pings_renew_lease(self) -> None:
        limits = DEFAULT_LIMITS.model_copy(update={"heartbeat_interval_ms": 50, "idle_timeout_ms": 300})
        with TestClient(self.app(session_limits=limits)) as client:
            _, session_id = self.session(client)
            with client.websocket_connect(f"/api/v2/assist-sessions/{session_id}/stream", headers=self.headers) as ws:
                ready = ws.receive_json()
                for seq in range(1, 5):
                    ws.send_json({"type": "ping", "protocol_version": "2.0", "session_id": session_id,
                                  "connection_id": ready["connection_id"], "seq": seq, "nonce": str(uuid4())})
                    self.assertEqual(ws.receive_json()["type"], "pong")
                    time.sleep(0.12)
                self.assertEqual(ws.receive_json()["error"]["code"], "SESSION_CLOSED")
                self.closed(ws, 1001)

    def test_valid_frames_renew_lease(self) -> None:
        limits = DEFAULT_LIMITS.model_copy(update={"heartbeat_interval_ms": 50, "idle_timeout_ms": 300})
        with TestClient(self.app(session_limits=limits)) as client:
            _, session_id = self.session(client)
            with client.websocket_connect(f"/api/v2/assist-sessions/{session_id}/stream", headers=self.headers) as ws:
                ready = ws.receive_json()
                for seq in range(1, 4):
                    ws.send_json(self.frame(session_id, ready["connection_id"], seq))
                    self.assertEqual(ws.receive_json()["type"], "frame.accepted")
                    self.assertEqual(ws.receive_json()["type"], "frame.result")
                    time.sleep(0.12)
                ws.send_json({"type": "session.stop", "protocol_version": "2.0", "session_id": session_id,
                              "connection_id": ready["connection_id"], "seq": 4, "reason": "user_stop"})
                self.assertEqual(ws.receive_json()["state"], "ended")

    def test_expired_token_closes_idle_connection(self) -> None:
        clock = ManualClock()
        with TestClient(self.app(clock=clock, instance_policy=InstanceLeasePolicy(600, 60))) as client:
            _, session_id = self.session(client)
            with client.websocket_connect(f"/api/v2/assist-sessions/{session_id}/stream", headers=self.headers) as ws:
                ws.receive_json()
                identity = self.tokens.verifier.verify(self.headers["Authorization"][7:])
                clock.wall = (identity.expires_at + 1) * 1000
                self.assertEqual(ws.receive_json()["error"]["code"], "AUTH_EXPIRED")
                self.closed(ws, 1008)
            record = client.get(f"/api/v2/assist-sessions/{session_id}", headers=self.headers).json()
            self.assertEqual(record["end_reason"], "auth_expired")

    def test_disabled_account_closes_existing_connection(self) -> None:
        with TestClient(self.app()) as client:
            _, session_id = self.session(client)
            with client.websocket_connect(f"/api/v2/assist-sessions/{session_id}/stream", headers=self.headers) as ws:
                ws.receive_json()
                with self.database.engine.begin() as connection:
                    connection.execute(update(UserRecord).values(state="disabled"))
                self.assertEqual(ws.receive_json()["error"]["code"], "FORBIDDEN")
                self.closed(ws, 1008)
            with self.database.engine.connect() as connection:
                state = connection.scalar(select(AssistSessionRecord.state).where(AssistSessionRecord.id == UUID(session_id)))
            self.assertEqual(state, "interrupted")

    def test_unavailable_validation_fails_closed_without_private_errors(self) -> None:
        with TestClient(self.app()) as client:
            _, session_id = self.session(client)
            with client.websocket_connect(f"/api/v2/assist-sessions/{session_id}/stream", headers=self.headers) as ws:
                ws.receive_json()
                with patch("eyeguide.application.identity_service.IdentityService.check_connected_device",
                           side_effect=SQLAlchemyError("private database detail")):
                    error = ws.receive_json()
                    self.assertEqual(error["error"]["code"], "INTERNAL_ERROR")
                    self.assertTrue(error["error"]["retryable"])
                    self.assertNotIn("private database detail", str(error))
                    self.closed(ws, 1011)

    def test_revocation_is_checked_before_accepting_new_frame(self) -> None:
        policy = ConnectionPolicy(check_interval_seconds=60)
        with TestClient(self.app(session_limits=DEFAULT_LIMITS, connection_policy=policy)) as client:
            device_id, session_id = self.session(client)
            with client.websocket_connect(f"/api/v2/assist-sessions/{session_id}/stream", headers=self.headers) as ws:
                ready = ws.receive_json()
                client.post(f"/api/v2/devices/{device_id}/revoke", headers=self.headers)
                ws.send_json(self.frame(session_id, ready["connection_id"]))
                self.assertEqual(ws.receive_json()["error"]["code"], "DEVICE_REVOKED")
                self.closed(ws, 1008)
            record = client.get(f"/api/v2/assist-sessions/{session_id}", headers=self.headers).json()
            self.assertEqual(record["summary"]["frames_received"], 0)

    def test_revocation_during_inference_suppresses_result(self) -> None:
        pipeline = BlockingVision()
        manager = SessionManager(lambda: pipeline, SystemClock())
        policy = ConnectionPolicy(check_interval_seconds=60)
        with TestClient(self.app(session_limits=DEFAULT_LIMITS, session_manager=manager, connection_policy=policy)) as client:
            device_id, session_id = self.session(client)
            with client.websocket_connect(f"/api/v2/assist-sessions/{session_id}/stream", headers=self.headers) as ws:
                ready = ws.receive_json()
                try:
                    ws.send_json(self.frame(session_id, ready["connection_id"]))
                    self.assertEqual(ws.receive_json()["type"], "frame.accepted")
                    self.assertTrue(pipeline.started.wait(2))
                    client.post(f"/api/v2/devices/{device_id}/revoke", headers=self.headers)
                finally:
                    pipeline.release.set()
                # 周期检查间隔为 60 秒；这里证明结果发送前的复核独立生效。
                self.assertEqual(ws.receive_json()["error"]["code"], "DEVICE_REVOKED")
                self.closed(ws, 1008)
            record = client.get(f"/api/v2/assist-sessions/{session_id}", headers=self.headers).json()
            self.assertEqual(record["summary"]["frames_processed"], 1)

    def test_periodic_revocation_preserves_stopping_until_inference_finishes(self) -> None:
        pipeline = BlockingVision()
        manager = SessionManager(lambda: pipeline, SystemClock())
        with TestClient(self.app(session_manager=manager)) as client:
            device_id, session_id = self.session(client)
            with client.websocket_connect(f"/api/v2/assist-sessions/{session_id}/stream", headers=self.headers) as ws:
                ready = ws.receive_json()
                try:
                    ws.send_json(self.frame(session_id, ready["connection_id"]))
                    self.assertEqual(ws.receive_json()["type"], "frame.accepted")
                    self.assertTrue(pipeline.started.wait(2))
                    client.post(f"/api/v2/devices/{device_id}/revoke", headers=self.headers)
                    self.assertEqual(ws.receive_json()["error"]["code"], "DEVICE_REVOKED")
                    self.closed(ws, 1008)
                    record = client.get(f"/api/v2/assist-sessions/{session_id}", headers=self.headers).json()
                    self.assertEqual(record["state"], "stopping")
                    self.assertIsNone(record["summary"])
                    self.assertEqual(manager.active_count, 1)
                finally:
                    pipeline.release.set()
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline:
                record = client.get(f"/api/v2/assist-sessions/{session_id}", headers=self.headers).json()
                if record["state"] == "interrupted":
                    break
                time.sleep(0.01)
            self.assertEqual(record["end_reason"], "device_revoked")
            self.assertEqual(record["summary"]["frames_processed"], 1)


class ConnectionLeaseTests(unittest.IsolatedAsyncioTestCase):
    async def test_idle_uses_monotonic_clock_and_touch(self) -> None:
        clock = ManualClock()
        lease = ConnectionLease(clock, 1000, None, lambda: None, ConnectionPolicy())
        clock.wall += 100000
        clock.elapsed = 0.9
        await lease.check()
        lease.touch()
        clock.elapsed = 1.5
        await lease.check()
        clock.elapsed = 2.0
        with self.assertRaises(IdentityError) as caught:
            await lease.check()
        self.assertEqual(caught.exception.code, "SESSION_CLOSED")

    async def test_valid_messages_cannot_extend_token_expiry(self) -> None:
        clock = ManualClock()
        expires_at = clock.wall_ms() / 1000 + 10
        lease = ConnectionLease(clock, 1000, expires_at, lambda: None, ConnectionPolicy())
        lease.touch()
        clock.wall = expires_at * 1000
        with self.assertRaises(IdentityError) as caught:
            await lease.check()
        self.assertEqual(caught.exception.code, "AUTH_EXPIRED")

    async def test_validation_timeout_is_bounded_and_not_retried_on_same_connection(self) -> None:
        gate = threading.Event()
        calls = []

        def blocked():
            calls.append(1)
            gate.wait(2)

        lease = ConnectionLease(ManualClock(), 10000, None, blocked,
                                ConnectionPolicy(validation_timeout_seconds=0.01))
        try:
            for number in range(2):
                with self.assertRaises(IdentityError) as caught:
                    await lease.check()
                self.assertTrue(caught.exception.retryable)
            self.assertEqual(len(calls), 1)
        finally:
            gate.set()

    async def test_failure_is_sticky(self) -> None:
        calls = []

        def revoked():
            calls.append(1)
            raise IdentityError("DEVICE_REVOKED", "设备已撤销")

        lease = ConnectionLease(ManualClock(), 10000, None, revoked, ConnectionPolicy())
        for number in range(2):
            with self.assertRaises(IdentityError):
                await lease.check()
        self.assertEqual(len(calls), 1)

    async def test_validation_is_serialized_per_connection(self) -> None:
        counts = {"active": 0, "maximum": 0}
        lock = threading.Lock()

        def validate():
            with lock:
                counts["active"] += 1
                counts["maximum"] = max(counts["maximum"], counts["active"])
            time.sleep(0.01)
            with lock:
                counts["active"] -= 1

        lease = ConnectionLease(ManualClock(), 10000, None, validate, ConnectionPolicy())
        await asyncio.gather(*(lease.check() for number in range(4)))
        self.assertEqual(counts["maximum"], 1)

"""阻塞推理时的停止行为：不能提前释放、写终态或丢失最后计数。"""

import asyncio
import base64
from pathlib import Path
import tempfile
import threading
import time
import unittest
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from eyeguide.adapters.fake import SystemClock
from eyeguide.adapters.identity_store import IdentityDatabase
from eyeguide.domain.session import VisionResult
from eyeguide.entrypoints.api.v2_app import create_app
from eyeguide.runtime.session_manager import SessionManager
from eyeguide.runtime.session_finalizers import SessionFinalizers
from identity_support import TokenFixture, migrate


class BlockingVision:
    def __init__(self) -> None:
        self.started = threading.Event()
        self.release = threading.Event()
        self.calls = 0

    def analyze(self, image_bytes: bytes) -> VisionResult:
        self.calls += 1
        self.started.set()
        if not self.release.wait(5):
            raise TimeoutError("test did not release inference")
        return VisionResult("none", "test result")


class SessionStoppingTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.database = IdentityDatabase("sqlite:///" + (Path(directory.name) / "stopping.db").as_posix())
        self.addCleanup(self.database.close)
        migrate(self.database)
        self.tokens = TokenFixture()
        jwks = self.tokens.mock_jwks()
        jwks.start()
        self.addCleanup(jwks.stop)
        self.pipeline = BlockingVision()
        self.manager = SessionManager(lambda: self.pipeline, SystemClock())
        self.app = create_app(self.database, self.tokens.verifier, session_manager=self.manager)
        self.headers = {"Authorization": "Bearer " + self.tokens.token()}

    def create_session(self, client):
        device = client.post("/api/v2/devices", headers=self.headers, json={
            "installation_id": str(uuid4()), "label": "test-phone", "app_version": "0.1.0",
        }).json()
        return client.post("/api/v2/assist-sessions", headers={
            **self.headers, "Idempotency-Key": str(uuid4()),
        }, json={"device_id": device["device_id"], "protocol_version": "2.0"}).json()["session_id"]

    def send_frame(self, ws, session_id, connection_id, seq=1):
        ws.send_json({
            "type": "sensor.frame", "protocol_version": "2.0", "session_id": session_id,
            "connection_id": connection_id, "seq": seq, "frame_id": str(uuid4()),
            "captured_elapsed_ms": 1000.0, "width": 2, "height": 2,
            "image_jpeg_b64": base64.b64encode(b"blocking-frame").decode("ascii"),
        })
        self.assertEqual(ws.receive_json()["type"], "frame.accepted")
        self.assertTrue(self.pipeline.started.wait(2))

    def wait_finished(self, client, session_id):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            record = client.get(f"/api/v2/assist-sessions/{session_id}", headers=self.headers).json()
            if record["state"] in ("ended", "interrupted"):
                return record
            time.sleep(0.01)
        self.fail("session did not finish after inference returned")

    def test_http_stop_remains_stopping_until_inference_really_finishes(self) -> None:
        with TestClient(self.app) as client:
            session_id = self.create_session(client)
            with client.websocket_connect(f"/api/v2/assist-sessions/{session_id}/stream", headers=self.headers) as ws:
                ready = ws.receive_json()
                try:
                    self.send_frame(ws, session_id, ready["connection_id"])
                    self.send_frame(ws, session_id, ready["connection_id"], seq=2)
                    stopped = client.post(f"/api/v2/assist-sessions/{session_id}/stop", headers=self.headers,
                                          json={"reason": "user_stop"})
                    self.assertEqual(stopped.status_code, 200)
                    self.assertEqual(stopped.json()["state"], "stopping")
                    self.assertIsNone(stopped.json()["ended_at"])
                    self.assertIsNone(stopped.json()["summary"])
                    self.assertEqual(self.manager.active_count, 1)
                    retry = client.post(f"/api/v2/assist-sessions/{session_id}/stop", headers=self.headers,
                                        json={"reason": "app_background"})
                    self.assertEqual(retry.json()["state"], "stopping")
                    with self.assertRaises(WebSocketDisconnect):
                        with client.websocket_connect(f"/api/v2/assist-sessions/{session_id}/stream", headers=self.headers):
                            pass
                finally:
                    self.pipeline.release.set()
                final = self.wait_finished(client, session_id)
                self.assertEqual(final["state"], "ended")
                self.assertEqual(final["end_reason"], "user_stop")
                self.assertEqual(final["summary"]["frames_processed"], 1)
                self.assertEqual(final["summary"]["frames_received"], 2)
                self.assertEqual(final["summary"]["frames_dropped"], 1)
                self.assertEqual(self.pipeline.calls, 1)
                self.assertEqual(self.manager.active_count, 0)

    def test_websocket_stop_persists_stopping_and_final_counters(self) -> None:
        with TestClient(self.app) as client:
            session_id = self.create_session(client)
            with client.websocket_connect(f"/api/v2/assist-sessions/{session_id}/stream", headers=self.headers) as ws:
                ready = ws.receive_json()
                try:
                    self.send_frame(ws, session_id, ready["connection_id"])
                    ws.send_json({
                        "type": "session.stop", "protocol_version": "2.0", "session_id": session_id,
                        "connection_id": ready["connection_id"], "seq": 2, "reason": "screen_locked",
                    })
                    self.assertEqual(ws.receive_json()["state"], "stopping")
                    # 关闭消息作为屏障，保证服务端已处理断开，而不是依赖任意睡眠。
                    with self.assertRaises(WebSocketDisconnect):
                        ws.receive_json()
                    record = client.get(f"/api/v2/assist-sessions/{session_id}", headers=self.headers).json()
                    self.assertEqual(record["state"], "stopping")
                    self.assertIsNone(record["summary"])
                finally:
                    self.pipeline.release.set()
            final = self.wait_finished(client, session_id)
            self.assertEqual(final["end_reason"], "screen_locked")
            self.assertEqual(final["summary"]["frames_processed"], 1)

    def test_disconnect_waits_for_real_completion_before_final_summary(self) -> None:
        with TestClient(self.app) as client:
            session_id = self.create_session(client)
            with client.websocket_connect(f"/api/v2/assist-sessions/{session_id}/stream", headers=self.headers) as ws:
                ready = ws.receive_json()
                try:
                    self.send_frame(ws, session_id, ready["connection_id"])
                    ws.close()
                    deadline = time.monotonic() + 2
                    while time.monotonic() < deadline:
                        record = client.get(f"/api/v2/assist-sessions/{session_id}", headers=self.headers).json()
                        if record["state"] == "stopping":
                            break
                        time.sleep(0.01)
                    self.assertEqual(record["state"], "stopping")
                    self.assertEqual(self.manager.active_count, 1)
                    self.assertIsNone(record["ended_at"])
                finally:
                    self.pipeline.release.set()
            final = self.wait_finished(client, session_id)
            self.assertEqual(final["state"], "interrupted")
            self.assertEqual(final["end_reason"], "connection_lost")
            self.assertEqual(final["summary"]["frames_processed"], 1)

    def test_app_shutdown_drains_pending_summary_before_returning(self) -> None:
        release = threading.Timer(0.25, self.pipeline.release.set)
        try:
            with TestClient(self.app) as client:
                session_id = self.create_session(client)
                with client.websocket_connect(f"/api/v2/assist-sessions/{session_id}/stream", headers=self.headers) as ws:
                    ready = ws.receive_json()
                    self.send_frame(ws, session_id, ready["connection_id"])
                    ws.close()
                    deadline = time.monotonic() + 2
                    while time.monotonic() < deadline:
                        record = client.get(f"/api/v2/assist-sessions/{session_id}", headers=self.headers).json()
                        if record["state"] == "stopping":
                            break
                        time.sleep(0.01)
                    self.assertEqual(record["state"], "stopping")
                    self.assertEqual(self.app.state.session_finalizers.pending_count, 1)
                    release.start()
            with self.database.transaction() as repository:
                user = repository.get_or_create_user(self.tokens.verifier.verify(self.headers["Authorization"][7:]))
                final = repository.get_assist_session(user.user_id, UUID(session_id))
            self.assertEqual(final.state, "interrupted")
            self.assertEqual(final.frames_processed, 1)
            self.assertEqual(self.app.state.session_finalizers.pending_count, 0)
        finally:
            self.pipeline.release.set()
            if release.ident is not None:
                release.join(timeout=1)

    def test_null_message_is_not_treated_as_a_stop_signal(self) -> None:
        with TestClient(self.app) as client:
            session_id = self.create_session(client)
            with client.websocket_connect(f"/api/v2/assist-sessions/{session_id}/stream", headers=self.headers) as ws:
                ready = ws.receive_json()
                ws.send_json(None)
                self.assertEqual(ws.receive_json()["error"]["code"], "BAD_MESSAGE")
                self.assertEqual(self.manager.active_count, 1)
                ws.send_json({"type": "session.stop", "protocol_version": "2.0", "session_id": session_id,
                              "connection_id": ready["connection_id"], "seq": 1, "reason": "user_stop"})
                self.assertEqual(ws.receive_json()["state"], "ended")


class SessionFinalizersTests(unittest.IsolatedAsyncioTestCase):
    async def test_shutdown_timeout_does_not_cancel_underlying_completion(self) -> None:
        finalizers = SessionFinalizers()
        gate = asyncio.Event()
        task = asyncio.create_task(gate.wait())
        finalizers.track(task)
        try:
            with self.assertRaises(RuntimeError):
                await finalizers.drain(timeout=0.01)
            self.assertFalse(task.cancelled())
            self.assertEqual(finalizers.pending_count, 1)
        finally:
            gate.set()
            await task
        await finalizers.drain()
        self.assertEqual(finalizers.pending_count, 0)

    async def test_failed_completion_is_observed_without_logging_private_details(self) -> None:
        finalizers = SessionFinalizers()

        async def fail():
            raise RuntimeError("private database detail")

        with self.assertLogs("eyeguide.runtime.session_finalizers", level="ERROR") as captured:
            task = asyncio.create_task(fail())
            finalizers.track(task)
            await asyncio.gather(task, return_exceptions=True)
        self.assertEqual(finalizers.failures, 1)
        self.assertNotIn("private database detail", " ".join(captured.output))

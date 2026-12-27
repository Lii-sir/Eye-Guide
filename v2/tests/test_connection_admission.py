"""单活连接、序号及上传配额的业务回归，不使用真实模型。"""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi import WebSocket
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from eyeguide.adapters.fake import FakeVisionPipeline, SystemClock
from eyeguide.adapters.identity_store import IdentityDatabase
from eyeguide.contracts.examples import JPEG_B64
from eyeguide.domain.identity import IdentityError
from eyeguide.entrypoints.api.v2_app import create_app
from eyeguide.entrypoints.api.v2_sessions import DEFAULT_LIMITS, _decode_jpeg_b64
from eyeguide.runtime.connection_admission import ConnectionSlots, MessageAdmission
from eyeguide.runtime.connection_lease import ConnectionPolicy
from eyeguide.runtime.session_manager import SessionManager
from identity_support import TokenFixture, migrate
from test_connection_guard import ManualClock
from test_session_stopping import BlockingVision


class ConnectionAdmissionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.database = IdentityDatabase("sqlite:///" + (Path(directory.name) / "admission.db").as_posix())
        self.addCleanup(self.database.close)
        migrate(self.database)
        self.tokens = TokenFixture()
        jwks = self.tokens.mock_jwks()
        jwks.start()
        self.addCleanup(jwks.stop)
        self.headers = {"Authorization": "Bearer " + self.tokens.token()}

    def session(self, client):
        device_id = client.post("/api/v2/devices", headers=self.headers, json={
            "installation_id": str(uuid4()), "label": "phone", "app_version": "0.1.0",
        }).json()["device_id"]
        return client.post("/api/v2/assist-sessions", headers={
            **self.headers, "Idempotency-Key": str(uuid4()),
        }, json={"device_id": device_id, "protocol_version": "2.0"}).json()["session_id"]

    def message(self, ready, seq, kind="ping", **values):
        return {"type": kind, "protocol_version": "2.0", "session_id": ready["session_id"],
                "connection_id": ready["connection_id"], "seq": seq, **values}

    def frame(self, ready, seq):
        return self.message(ready, seq, "sensor.frame", frame_id=str(uuid4()), captured_elapsed_ms=1000,
                            width=2, height=2, image_jpeg_b64=JPEG_B64)

    def stop(self, ws, ready, seq):
        ws.send_json(self.message(ready, seq, "session.stop", reason="user_stop"))
        return ws.receive_json()

    def test_duplicate_sequence_is_rejected_without_reexecuting_message(self):
        with TestClient(create_app(self.database, self.tokens.verifier)) as client:
            session_id = self.session(client)
            with client.websocket_connect(f"/api/v2/assist-sessions/{session_id}/stream", headers=self.headers) as ws:
                ready = ws.receive_json()
                ping = self.message(ready, 1, nonce=str(uuid4()))
                ws.send_json(ping)
                self.assertEqual(ws.receive_json()["type"], "pong")
                ws.send_json(ping)
                error = ws.receive_json()
                self.assertEqual(error["type"], "error")
                self.assertEqual(error["error"]["code"], "BAD_MESSAGE")
                ws.send_json(self.message(ready, 5, nonce=str(uuid4())))
                self.assertEqual(ws.receive_json()["type"], "pong")
                ws.send_json(self.message(ready, 4, "session.stop", reason="user_stop"))
                self.assertEqual(ws.receive_json()["error"]["code"], "BAD_MESSAGE")
                record = client.get(f"/api/v2/assist-sessions/{session_id}", headers=self.headers).json()
                self.assertEqual(record["state"], "active")
                self.assertEqual(self.stop(ws, ready, 6)["state"], "ended")

    def test_rate_rejection_precedes_decode_and_recovery_uses_new_sequence(self):
        clock = ManualClock()
        limits = DEFAULT_LIMITS.model_copy(update={"upload_fps_limit": 1.0})
        app = create_app(self.database, self.tokens.verifier, clock=clock, session_limits=limits)
        with TestClient(app) as client:
            session_id = self.session(client)
            with client.websocket_connect(f"/api/v2/assist-sessions/{session_id}/stream", headers=self.headers) as ws:
                ready = ws.receive_json()
                with patch("eyeguide.entrypoints.api.v2_sessions._decode_jpeg_b64", wraps=_decode_jpeg_b64) as decoder:
                    ws.send_json(self.frame(ready, 1))
                    self.assertEqual(ws.receive_json()["type"], "frame.accepted")
                    self.assertEqual(ws.receive_json()["type"], "frame.result")
                    ws.send_json(self.frame(ready, 2))
                    busy = ws.receive_json()
                    self.assertEqual(busy["error"]["code"], "BUSY")
                    self.assertTrue(busy["error"]["retryable"])
                    self.assertEqual(decoder.call_count, 1)
                    clock.elapsed = 1.0
                    ws.send_json(self.frame(ready, 2))
                    self.assertEqual(ws.receive_json()["error"]["code"], "BAD_MESSAGE")
                    ws.send_json(self.message(ready, 3, nonce=str(uuid4())))
                    self.assertEqual(ws.receive_json()["type"], "pong")
                    ws.send_json(self.frame(ready, 4))
                    self.assertEqual(ws.receive_json()["type"], "frame.accepted")
                    self.assertEqual(ws.receive_json()["type"], "frame.result")
                    self.assertEqual(decoder.call_count, 2)
                self.assertEqual(self.stop(ws, ready, 5)["state"], "ended")
            summary = client.get(f"/api/v2/assist-sessions/{session_id}", headers=self.headers).json()["summary"]
            self.assertEqual(summary["frames_received"], 2)
            self.assertEqual(summary["frames_processed"], 2)

    def test_rate_rejections_do_not_renew_idle_lease(self):
        clock = ManualClock()
        limits = DEFAULT_LIMITS.model_copy(update={"upload_fps_limit": 1.0, "heartbeat_interval_ms": 20, "idle_timeout_ms": 100})
        with TestClient(create_app(self.database, self.tokens.verifier, clock=clock, session_limits=limits)) as client:
            session_id = self.session(client)
            with client.websocket_connect(f"/api/v2/assist-sessions/{session_id}/stream", headers=self.headers) as ws:
                ready = ws.receive_json()
                ws.send_json(self.frame(ready, 1))
                ws.receive_json()
                ws.receive_json()
                clock.elapsed = 0.05
                ws.send_json(self.frame(ready, 2))
                self.assertEqual(ws.receive_json()["error"]["code"], "BUSY")
                clock.elapsed = 0.11
                ws.send_json(self.message(ready, 3, nonce=str(uuid4())))
                self.assertEqual(ws.receive_json()["error"]["code"], "SESSION_CLOSED")
                with self.assertRaises(WebSocketDisconnect):
                    ws.receive_json()

    def test_upload_quota_is_independent_for_different_sessions(self):
        clock = ManualClock()
        limits = DEFAULT_LIMITS.model_copy(update={"upload_fps_limit": 1.0})
        with TestClient(create_app(self.database, self.tokens.verifier, clock=clock, session_limits=limits)) as client:
            first_id, second_id = self.session(client), self.session(client)
            with client.websocket_connect(f"/api/v2/assist-sessions/{first_id}/stream", headers=self.headers) as first:
                with client.websocket_connect(f"/api/v2/assist-sessions/{second_id}/stream", headers=self.headers) as second:
                    first_ready, second_ready = first.receive_json(), second.receive_json()
                    for socket, ready in ((first, first_ready), (second, second_ready)):
                        socket.send_json(self.frame(ready, 1))
                        self.assertEqual(socket.receive_json()["type"], "frame.accepted")
                        self.assertEqual(socket.receive_json()["type"], "frame.result")
                    first.send_json(self.frame(first_ready, 2))
                    self.assertEqual(first.receive_json()["error"]["code"], "BUSY")
                    self.assertEqual(self.stop(first, first_ready, 3)["state"], "ended")
                    self.assertEqual(self.stop(second, second_ready, 2)["state"], "ended")

    def test_pending_frame_drop_reports_original_sequence(self):
        pipeline = BlockingVision()
        manager = SessionManager(lambda: pipeline, SystemClock())
        with TestClient(create_app(self.database, self.tokens.verifier, session_manager=manager)) as client:
            session_id = self.session(client)
            with client.websocket_connect(f"/api/v2/assist-sessions/{session_id}/stream", headers=self.headers) as ws:
                ready = ws.receive_json()
                try:
                    ws.send_json(self.frame(ready, 1))
                    self.assertEqual(ws.receive_json()["type"], "frame.accepted")
                    self.assertTrue(pipeline.started.wait(2))
                    pending = self.frame(ready, 2)
                    ws.send_json(pending)
                    ws.receive_json()
                    ws.send_json(self.frame(ready, 4))
                    ws.receive_json()
                    dropped = ws.receive_json()
                    self.assertEqual(dropped["type"], "frame.dropped")
                    self.assertEqual(dropped["seq"], 2)
                    self.assertEqual(dropped["frame_id"], pending["frame_id"])
                    self.assertEqual(self.stop(ws, ready, 5)["state"], "stopping")
                finally:
                    pipeline.release.set()

    def test_parallel_handshake_cannot_pass_while_owner_is_waiting_to_accept(self):
        manager = SessionManager(FakeVisionPipeline, SystemClock())
        app = create_app(self.database, self.tokens.verifier, session_manager=manager)
        entered, release = threading.Event(), threading.Event()
        original_accept = WebSocket.accept
        accept_calls = []

        async def gated_accept(socket, *args, **kwargs):
            accept_calls.append(1)
            if len(accept_calls) == 1:
                entered.set()
                if not await asyncio.to_thread(release.wait, 3):
                    raise TimeoutError("test handshake not released")
            return await original_accept(socket, *args, **kwargs)

        with TestClient(app) as client:
            session_id = self.session(client)
            path = f"/api/v2/assist-sessions/{session_id}/stream"

            def owner():
                with client.websocket_connect(path, headers=self.headers) as ws:
                    ready = ws.receive_json()
                    return self.stop(ws, ready, 1)

            with patch.object(WebSocket, "accept", gated_accept), ThreadPoolExecutor(max_workers=1) as executor:
                future = executor.submit(owner)
                try:
                    self.assertTrue(entered.wait(2))
                    with self.assertRaises(WebSocketDisconnect) as denied:
                        with client.websocket_connect(path, headers=self.headers):
                            pass
                    self.assertEqual(denied.exception.code, 1008)
                finally:
                    release.set()
                self.assertEqual(future.result(timeout=3)["state"], "ended")
            self.assertEqual(len(accept_calls), 1)

    def test_independent_apps_cannot_activate_same_session_twice(self):
        first_manager = SessionManager(FakeVisionPipeline, SystemClock())
        second_manager = SessionManager(FakeVisionPipeline, SystemClock())
        with TestClient(create_app(self.database, self.tokens.verifier, first_manager)) as first:
            with TestClient(create_app(self.database, self.tokens.verifier, second_manager)) as second:
                session_id = self.session(first)
                path = f"/api/v2/assist-sessions/{session_id}/stream"
                with first.websocket_connect(path, headers=self.headers) as ws:
                    ready = ws.receive_json()
                    with second.websocket_connect(path, headers=self.headers) as loser:
                        with self.assertRaises(WebSocketDisconnect) as denied:
                            loser.receive_json()
                    self.assertEqual(denied.exception.code, 1008)
                    self.assertEqual(first_manager.active_count, 1)
                    self.assertEqual(second_manager.active_count, 0)
                    ws.send_json(self.message(ready, 1, nonce=str(uuid4())))
                    self.assertEqual(ws.receive_json()["type"], "pong")
                    self.assertEqual(self.stop(ws, ready, 2)["state"], "ended")

    def test_failed_accept_releases_reservation(self):
        with TestClient(create_app(self.database, self.tokens.verifier)) as client:
            session_id = self.session(client)
            path = f"/api/v2/assist-sessions/{session_id}/stream"
            with patch.object(WebSocket, "accept", side_effect=RuntimeError("test handshake failure")):
                with self.assertRaises(RuntimeError):
                    with client.websocket_connect(path, headers=self.headers):
                        pass
            with client.websocket_connect(path, headers=self.headers) as ws:
                ready = ws.receive_json()
                self.assertEqual(self.stop(ws, ready, 1)["state"], "ended")

    def test_accept_timeout_releases_reservation(self):
        policy = ConnectionPolicy(send_timeout_seconds=0.1)

        async def stalled_accept(socket, *args, **kwargs):
            await asyncio.Event().wait()

        with TestClient(create_app(self.database, self.tokens.verifier, connection_policy=policy)) as client:
            session_id = self.session(client)
            path = f"/api/v2/assist-sessions/{session_id}/stream"
            with patch.object(WebSocket, "accept", stalled_accept):
                with self.assertRaises(asyncio.TimeoutError):
                    with client.websocket_connect(path, headers=self.headers):
                        pass
            with client.websocket_connect(path, headers=self.headers) as ws:
                self.assertEqual(self.stop(ws, ws.receive_json(), 1)["state"], "ended")

    def test_failed_runtime_factory_ends_session_without_leaking_reservation(self):
        calls = []

        def factory():
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("private initialization error")
            return FakeVisionPipeline()

        manager = SessionManager(factory, SystemClock())
        with TestClient(create_app(self.database, self.tokens.verifier, manager)) as client:
            session_id = self.session(client)
            with self.assertLogs("eyeguide.entrypoints.api.v2_sessions", level="ERROR") as logs:
                with client.websocket_connect(f"/api/v2/assist-sessions/{session_id}/stream", headers=self.headers) as ws:
                    with self.assertRaises(WebSocketDisconnect) as closed:
                        ws.receive_json()
            self.assertEqual(closed.exception.code, 1011)
            self.assertNotIn("private initialization error", " ".join(logs.output))
            record = client.get(f"/api/v2/assist-sessions/{session_id}", headers=self.headers).json()
            self.assertEqual(record["state"], "interrupted")
            next_session = self.session(client)
            with client.websocket_connect(f"/api/v2/assist-sessions/{next_session}/stream", headers=self.headers) as ws:
                self.assertEqual(self.stop(ws, ws.receive_json(), 1)["state"], "ended")


class AdmissionPolicyTests(unittest.TestCase):
    def test_claim_is_atomic_and_stale_release_cannot_release_new_claim(self):
        slots, session_id = ConnectionSlots(), uuid4()
        owner_id = uuid4()
        with ThreadPoolExecutor(max_workers=4) as executor:
            claims = list(executor.map(lambda number: slots.claim(session_id, owner_id), range(4)))
        owners = [claim for claim in claims if claim is not None]
        self.assertEqual(len(owners), 1)
        old = owners[0]
        slots.release(session_id, old)
        new = slots.claim(session_id, owner_id)
        slots.release(session_id, old)
        self.assertIsNone(slots.claim(session_id, owner_id))
        slots.release(session_id, new)
        self.assertIsNotNone(slots.claim(session_id, owner_id))

    def test_positive_sequences_allow_gaps_but_not_duplicates_or_reversal(self):
        admission = MessageAdmission(ManualClock(), 5)
        with self.assertRaises(IdentityError):
            admission.accept_sequence(0)
        admission.accept_sequence(2)
        admission.accept_sequence(5)
        for seq in (5, 3, 0):
            with self.assertRaises(IdentityError):
                admission.accept_sequence(seq)
        admission.accept_sequence(6)

    def test_rate_uses_monotonic_time_and_has_bounded_burst(self):
        clock = ManualClock()
        admission = MessageAdmission(clock, 2)
        self.assertTrue(admission.allow_upload())
        self.assertTrue(admission.allow_upload())
        self.assertFalse(admission.allow_upload())
        clock.wall += 100000
        self.assertFalse(admission.allow_upload())
        clock.elapsed = 0.5
        self.assertTrue(admission.allow_upload())
        self.assertFalse(admission.allow_upload())

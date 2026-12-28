"""有界诊断、计数口径、停止收尾及已有身份边界的必要验证。"""

import asyncio
from contextlib import ExitStack
import json
from pathlib import Path
import tempfile
import threading
import unittest
from uuid import uuid4

from fastapi.testclient import TestClient

from eyeguide.adapters.fake import FakeVisionPipeline, SystemClock
from eyeguide.adapters.identity_store import IdentityDatabase
from eyeguide.contracts.examples import JPEG_B64
from eyeguide.domain.session import FrameJob, VisionResult
from eyeguide.entrypoints.api.v2_app import create_app
from eyeguide.runtime.diagnostics import RuntimeDiagnostics
from eyeguide.runtime.session_manager import SessionManager
from identity_support import TokenFixture, migrate


class DiagnosticsTests(unittest.TestCase):
    def test_bounded_snapshot_and_sanitized_error_correlation(self):
        diagnostics = RuntimeDiagnostics()
        with self.assertLogs("eyeguide.runtime.diagnostics", level="WARNING") as logs:
            for _ in range(100):
                diagnostics.error("private-token-image-gps", "private-input", request_id="private-token",
                                  session_id="private-user")
        snapshot = diagnostics.snapshot()
        self.assertEqual(len(snapshot["recent_failures"]), 32)
        self.assertEqual(snapshot["errors_by_reason"], {"OTHER": 100})
        self.assertNotIn("private", json.dumps(snapshot) + "".join(logs.output))
        for value in (10, 100, 501, 6000):
            diagnostics.observe("inference_ms", value)
        row = diagnostics.snapshot()["latencies"]["inference_ms"]
        self.assertEqual(row["count"], 4)
        self.assertEqual(sum(row["bucket_counts"].values()), 4)
        self.assertEqual(row["max_ms"], 6000)

    def test_fake_flow_bad_frame_identity_boundary_and_final_snapshot(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as cleanup:
            root = Path(directory)
            database = IdentityDatabase("sqlite:///" + (root / "data.db").as_posix())
            cleanup.callback(database.close)
            migrate(database)
            tokens = TokenFixture()
            path = root / "diagnostics.json"
            app = create_app(database, tokens.verifier, SessionManager(FakeVisionPipeline, SystemClock()),
                             diagnostics_path=path)
            headers = {"Authorization": "Bearer " + tokens.token()}
            with tokens.mock_jwks(), TestClient(app) as client:
                self.assertEqual(client.get("/healthz").json(), {"alive": True})
                self.assertTrue(client.get("/readyz").json()["ready"])
                self.assertEqual(client.get("/api/v2/me").status_code, 401)
                device = client.post("/api/v2/devices", headers=headers, json={"installation_id": str(uuid4()),
                    "label": "private-label", "app_version": "0.2.0"}).json()["device_id"]
                session = client.post("/api/v2/assist-sessions", headers={**headers, "Idempotency-Key": str(uuid4())},
                    json={"device_id": device, "protocol_version": "2.0"}).json()["session_id"]
                foreign = {"Authorization": "Bearer " + tokens.token(subject="other-user")}
                self.assertEqual(client.get(f"/api/v2/assist-sessions/{session}", headers=foreign).status_code, 404)
                self.assertEqual(client.get("/api/v2/diagnostics", headers=headers).status_code, 404)
                with client.websocket_connect(f"/api/v2/assist-sessions/{session}/stream", headers=headers) as ws:
                    ready = ws.receive_json()
                    envelope = {"protocol_version": "2.0", "session_id": session, "connection_id": ready["connection_id"]}
                    ws.send_json({**envelope, "type": "sensor.frame", "seq": 1, "frame_id": str(uuid4()),
                        "captured_elapsed_ms": 1, "width": 3, "height": 2, "image_jpeg_b64": JPEG_B64})
                    self.assertEqual(ws.receive_json()["error"]["code"], "BAD_FRAME")
                    ws.send_json({**envelope, "type": "sensor.frame", "seq": 2, "frame_id": str(uuid4()),
                        "captured_elapsed_ms": 1, "width": 2, "height": 2, "image_jpeg_b64": JPEG_B64})
                    self.assertEqual(ws.receive_json()["type"], "frame.accepted")
                    self.assertEqual(ws.receive_json()["type"], "frame.result")
                    ws.send_json({**envelope, "type": "session.stop", "seq": 3, "reason": "user_stop"})
                    self.assertEqual(ws.receive_json()["state"], "ended")
            final = json.loads(path.read_text(encoding="utf-8"))
            self.assertFalse(final["service"]["ready"])
            self.assertEqual(final["sessions"]["active_or_stopping"], 0)
            self.assertEqual(final["resources"]["connection_claims"], 0)
            self.assertEqual(final["resources"]["open_streams"], 0)
            for name in ("frames_accepted", "frames_processed", "results_sent", "connections_opened", "connections_closed"):
                self.assertEqual(final["counters"][name], 1)
            self.assertEqual(final["errors_by_reason"]["BAD_FRAME"], 1)
            self.assertEqual(final["errors_by_reason"]["AUTH_REQUIRED"], 1)
            self.assertEqual(final["latencies"]["server_result_age_ms"]["count"], 1)
            self.assertNotIn("private-label", path.read_text(encoding="utf-8"))


class RuntimeCountTests(unittest.IsolatedAsyncioTestCase):
    async def test_failed_result_send_discards_pending_frame_and_reports_failure(self):
        entered, release = asyncio.Event(), asyncio.Event()
        clock = SystemClock()
        manager = SessionManager(FakeVisionPipeline, clock)
        manager.diagnostics = RuntimeDiagnostics()

        async def send(message):
            entered.set()
            await release.wait()
            raise OSError("private transport details")

        runtime = manager.create(str(uuid4()), send)
        try:
            await runtime.offer(FrameJob(str(uuid4()), 1, 1, b"test", 1)); runtime.wake()
            await asyncio.wait_for(entered.wait(), 2)
            await runtime.offer(FrameJob(str(uuid4()), 2, 1, b"test", 1))
            release.set()
            await runtime.wait_stopped()
            summary = manager.diagnostics.snapshot()
            self.assertEqual(runtime.pending_count, 0)
            self.assertEqual(manager.active_count, 0)
            self.assertEqual(summary["counters"]["frames_dropped_stop_pending"], 1)
            self.assertEqual(summary["counters"]["results_sent"], 0)
            self.assertEqual(summary["errors_by_reason"]["SEND_FAILED"], 1)
        finally:
            release.set()
            await runtime.stop(2)

    async def test_expiry_replacement_and_stop_suppression_have_distinct_counts(self):
        started, release = threading.Event(), threading.Event()

        class GateVision:
            def analyze(self, data):
                started.set()
                if not release.wait(3):
                    raise RuntimeError("gate not released")
                return VisionResult("unknown", "controlled")

        clock = SystemClock()
        manager = SessionManager(GateVision, clock)
        manager.diagnostics = RuntimeDiagnostics()
        messages = []

        async def send(message):
            messages.append(message)

        async def wait_for(predicate):
            deadline = asyncio.get_running_loop().time() + 2
            while not predicate():
                self.assertLess(asyncio.get_running_loop().time(), deadline)
                await asyncio.sleep(.005)

        runtime = manager.create(str(uuid4()), send, result_ttl_ms=500)
        def job(seq, age=0):
            return FrameJob(str(uuid4()), seq, 1, b"controlled", clock.wall_ms(), clock.monotonic()*1000-age)
        try:
            await runtime.offer(job(1, 1000)); runtime.wake()
            await wait_for(started.is_set)
            release.set()
            await wait_for(lambda: len(messages) == 1)
            started.clear(); release.clear()
            await runtime.offer(job(2)); runtime.wake()
            await wait_for(started.is_set)
            await runtime.offer(job(3)); await runtime.offer(job(4))
            self.assertFalse(await runtime.stop(.01))
            release.set()
            await runtime.wait_stopped()
            counts = manager.diagnostics.snapshot()["counters"]
            self.assertEqual(counts["frames_accepted"], 4)
            self.assertEqual(counts["frames_processed"], 2)
            self.assertGreaterEqual(counts["frames_expired"], 1)
            self.assertEqual(counts["frames_dropped_replaced"], 1)
            self.assertEqual(counts["frames_dropped_stop_pending"], 1)
            self.assertEqual(counts["results_suppressed_stop"], 1)
            self.assertEqual(counts["results_sent"], 1)
        finally:
            release.set()
            await runtime.stop(2)

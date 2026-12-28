"""用真正的 spawn 进程验证调度/故障边界；受控模型不是实际 YOLO 或 GPU 结论。"""

import asyncio
from dataclasses import dataclass
import multiprocessing
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from uuid import uuid4

from fastapi.testclient import TestClient
from starlette.testclient import WebSocketDenialResponse

from eyeguide.adapters.fake import SystemClock
from eyeguide.adapters.identity_store import IdentityDatabase
from eyeguide.entrypoints.api.vision_config import VisionConfig
from eyeguide.contracts.examples import JPEG_B64
from eyeguide.domain.risk_policy import HazardPostProcessor
from eyeguide.domain.session import DetectedObject, FrameJob, SpeechCandidate, VisionResult
from eyeguide.entrypoints.api.v2_app import create_app
from eyeguide.runtime.inference_worker import ProcessVisionWorker, WorkerPolicy
from eyeguide.runtime.diagnostics import RuntimeDiagnostics
from eyeguide.runtime.session_manager import SessionManager
from identity_support import TokenFixture, migrate


@dataclass
class ControlledFactory:
    directory: str
    fail_start: bool = False

    def __call__(self):
        if self.fail_start:
            raise RuntimeError("private startup detail")
        path = Path(self.directory)
        with (path / "loads").open("a") as stream:
            stream.write(str(os.getpid()) + "\n")
        return ControlledPipeline(path)


class ControlledPipeline:
    def __init__(self, directory):
        self.directory = directory

    def capabilities_snapshot(self):
        return {"obstacles": True, "depth": False, "blind_road": False}

    def model_versions_snapshot(self):
        return {"backend": "real", "obstacles": "controlled:1"}

    def analyze(self, image_bytes):
        if image_bytes == b"hang":
            time.sleep(30)
        if image_bytes == b"crash":
            os._exit(17)
        if image_bytes == b"hold":
            (self.directory / "started").touch()
            deadline = time.monotonic() + 8
            while not (self.directory / "release").exists():
                if time.monotonic() > deadline:
                    raise TimeoutError("controlled gate not released")
                time.sleep(.01)
        if image_bytes == b"slow":
            time.sleep(.04)
        label = image_bytes.decode("ascii") if image_bytes.isascii() else "controlled-object"
        return VisionResult("medium", "controlled", capabilities=self.capabilities_snapshot(),
                            model_versions=self.model_versions_snapshot(),
                            detections=(DetectedObject(label, .9, (.3, .2, .7, .9), "center"),),
                            speech=SpeechCandidate("CONTROLLED", "模拟提醒", "normal", "controlled"))


@dataclass
class WarmFactory(ControlledFactory):
    fail_warmup: bool = False

    def __call__(self):
        pipeline = super().__call__()
        return WarmPipeline(pipeline.directory, self.fail_warmup)


class WarmPipeline(ControlledPipeline):
    def __init__(self, directory, fail):
        super().__init__(directory)
        self.fail = fail

    def warmup(self):
        (self.directory / "warming").touch()
        if self.fail:
            raise RuntimeError("private warmup failure")
        deadline = time.monotonic() + 5
        while not (self.directory / "warm-release").exists():
            if time.monotonic() > deadline:
                raise TimeoutError()
            time.sleep(.01)
        return {"controlled_ms": 1}


class ProcessWorkerTests(unittest.IsolatedAsyncioTestCase):
    async def test_warmup_gates_capabilities_and_does_not_reload_model(self):
        worker = ProcessVisionWorker(WarmFactory(str(self.directory)), WorkerPolicy(start_timeout=8))
        try:
            task = asyncio.create_task(worker.start())
            await self.wait_for(lambda: (self.directory / "warming").exists())
            await self.wait_for(lambda: worker.detail == "warming")
            self.assertFalse(worker.is_ready)
            self.assertFalse(any(worker.capabilities_snapshot().values()))
            (self.directory / "warm-release").touch()
            await task
            self.assertTrue(worker.is_ready)
            self.assertEqual(worker.startup_timings["shapes"], {"controlled_ms": 1})
            self.assertEqual(len((self.directory / "loads").read_text().splitlines()), 1)
            worker._process.kill()
            worker._process.join(1)
            self.assertFalse(worker.is_ready)
            worker.request_recovery()
            await self.wait_for(lambda: worker.is_ready)
            self.assertEqual(worker.restarts, 1)
        finally:
            await worker.close()

    async def test_warmup_failure_never_advertises_ready(self):
        worker = ProcessVisionWorker(WarmFactory(str(self.directory), fail_warmup=True), WorkerPolicy(start_timeout=8))
        try:
            await worker.start()
            self.assertEqual(worker.detail, "startup_failed")
            self.assertFalse(worker.is_ready)
            self.assertIsNone(worker.pid)
        finally:
            await worker.close()
        timed_out = ProcessVisionWorker(WarmFactory(str(self.directory)), WorkerPolicy(start_timeout=1.5))
        try:
            await timed_out.start()
            self.assertEqual(timed_out.detail, "startup_timeout")
            self.assertFalse(timed_out.is_ready)
            self.assertIsNone(timed_out.pid)
        finally:
            await timed_out.close()

    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.worker = ProcessVisionWorker(ControlledFactory(directory.name), WorkerPolicy(
            start_timeout=8, inference_timeout=.3, restart_delay=.03))
        self.worker.diagnostics = RuntimeDiagnostics()
        self.addAsyncCleanup(self.worker.close)

    def job(self, name, payload, seq=1, *, received=None):
        return FrameJob(name, seq, 1000, payload, time.time() * 1000, received)

    async def wait_for(self, predicate):
        deadline = asyncio.get_running_loop().time() + 4
        while not predicate():
            if asyncio.get_running_loop().time() > deadline:
                self.fail("controlled condition did not complete")
            await asyncio.sleep(.01)

    async def infer(self, payload):
        async with self.worker.turn("test-session", "test-user"):
            return await self.worker.infer("test-session", self.job("frame", payload))

    async def test_shared_model_is_loaded_once_and_users_take_latest_frames_in_turn(self):
        # 留足受控 gate 时间，测试公平性而非单次超时。
        self.worker.policy = WorkerPolicy(start_timeout=8, inference_timeout=5)
        await self.worker.start()
        manager = SessionManager(None, SystemClock(), inference_worker=self.worker)
        messages = []

        async def send(message):
            messages.append(message)

        def format_result(output):
            return output.job.frame_id, output.job.seq, output.result.detections[0].label

        first = manager.create("session-a", send, user_id="user-a", format_result=format_result)
        second = manager.create("session-b", send, user_id="user-b", format_result=format_result)
        self.addAsyncCleanup(first.stop, 2)
        self.addAsyncCleanup(second.stop, 2)
        await first.offer(self.job("a1", b"hold")); first.wake()
        await self.wait_for(lambda: (self.directory / "started").exists())
        await second.offer(self.job("b1", b"old-1")); second.wake()
        await asyncio.sleep(.02)
        self.assertEqual(second.pending_count, 1)  # 排执行资格时未拿走图像。
        self.assertEqual((await second.offer(self.job("b2", b"old-2", 2))).frame_id, "b1")
        self.assertEqual((await second.offer(self.job("b3", b"new-b", 3))).frame_id, "b2")
        await first.offer(self.job("a2", b"old-a", 2)); first.wake()
        await first.offer(self.job("a3", b"new-a", 3))
        (self.directory / "release").touch()
        await self.wait_for(lambda: len(messages) == 3)
        self.assertEqual(messages, [("a1", 1, "hold"), ("b3", 3, "new-b"), ("a3", 3, "new-a")])
        self.assertEqual(second.dropped_pending_frames, 2)
        self.assertEqual(len((self.directory / "loads").read_text().splitlines()), 1)

    async def test_timeout_exit_recovery_and_restart_budget_are_bounded(self):
        await self.worker.start()
        pid = self.worker.pid
        unavailable = await asyncio.wait_for(self.infer(b"hang"), 4)
        self.assertEqual(self.worker.diagnostics.snapshot()["errors_by_reason"]["INFERENCE_TIMEOUT"], 1)
        self.assertEqual((unavailable.status, unavailable.hazard_level, unavailable.speech), ("unavailable", "unknown", None))
        self.assertNotIn(pid, [p.pid for p in multiprocessing.active_children()])
        self.worker.request_recovery()
        await self.wait_for(lambda: self.worker.is_ready)
        self.assertEqual((await self.infer(b"ok")).status, "ok")
        self.assertEqual(self.worker.restarts, 1)
        self.assertEqual((await self.infer(b"crash")).status, "unavailable")
        await asyncio.sleep(.04)
        self.assertEqual((await self.infer(b"recovered")).status, "ok")
        self.assertEqual(self.worker.restarts, 2)
        self.assertEqual((await self.infer(b"crash")).status, "unavailable")
        await asyncio.sleep(.04)
        self.assertEqual((await self.infer(b"no-more-restarts")).status, "unavailable")
        self.assertIsNone(self.worker.pid)
        self.assertEqual(len((self.directory / "loads").read_text().splitlines()), 3)
        self.assertEqual(self.worker.diagnostics.snapshot()["errors_by_reason"]["WORKER_RESTART_EXHAUSTED"], 1)
        broken = ProcessVisionWorker(ControlledFactory(str(self.directory), fail_start=True), WorkerPolicy(start_timeout=8))
        try:
            await broken.start()
            self.assertEqual(broken.detail, "startup_failed")
            self.assertIsNone(broken.pid)
        finally:
            await broken.close()

    async def test_stopping_waiters_and_running_work_suppresses_late_or_expired_speech(self):
        self.worker.policy = WorkerPolicy(start_timeout=8, inference_timeout=5)
        await self.worker.start()
        clock = SystemClock()
        manager = SessionManager(None, clock, inference_worker=self.worker,
                                 post_processor_factory=lambda: HazardPostProcessor(clock))
        messages = []

        async def send(message):
            messages.append(message)

        format_result = lambda output: output.result
        first = manager.create("first", send, user_id="a", format_result=format_result)
        second = manager.create("second", send, user_id="b", format_result=format_result)
        self.addAsyncCleanup(first.stop, 2)
        self.addAsyncCleanup(second.stop, 2)
        await first.offer(self.job("active", b"hold")); first.wake()
        await self.wait_for(lambda: (self.directory / "started").exists())
        await second.offer(self.job("waiting", b"never-execute")); second.wake()
        await asyncio.sleep(.02)
        self.assertTrue(await second.stop(timeout=1))
        self.assertFalse(await first.stop(timeout=.01))
        self.assertIsNotNone(self.worker.pid)
        (self.directory / "release").touch()
        self.assertTrue(await first.stop(timeout=2))
        self.assertEqual(messages, [])
        third = manager.create("expiry", send, user_id="c", result_ttl_ms=1, format_result=format_result)
        self.addAsyncCleanup(third.stop, 2)
        await third.offer(self.job("expired", b"slow", received=clock.monotonic() * 1000)); third.wake()
        await self.wait_for(lambda: bool(messages))
        self.assertEqual((messages[0].status, messages[0].hazard_level, messages[0].speech), ("expired", "unknown", None))

        async def waiting_turn():
            async with self.worker.turn("cancelled", "cancelled-user"):
                self.fail("cancelled waiter must not execute")

        async with self.worker.turn("holder", "holder-user"):
            waiter = asyncio.create_task(waiting_turn())
            await asyncio.sleep(0)
            waiter.cancel()  # 授权前取消但 finally 尚未运行，不能卡住下一位用户。
        await asyncio.gather(waiter, return_exceptions=True)
        async with self.worker.turn("next", "next-user"):
            self.assertEqual((await self.worker.infer("next", self.job("next", b"ok"))).status, "ok")


class WorkerApiTests(unittest.TestCase):
    def test_idle_worker_exit_notifies_stream_without_waiting_for_a_frame(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = IdentityDatabase("sqlite:///"+(root/"api.db").as_posix())
            tokens = TokenFixture(); migrate(database)
            worker = ProcessVisionWorker(ControlledFactory(directory), WorkerPolicy(start_timeout=8, restart_delay=.1, max_restarts=1))
            manager = SessionManager(None, SystemClock(), inference_worker=worker)
            try:
                with tokens.mock_jwks(), TestClient(create_app(database, tokens.verifier, session_manager=manager)) as client:
                    headers = {"Authorization": "Bearer "+tokens.token()}
                    device = client.post("/api/v2/devices", headers=headers, json={"installation_id": str(uuid4()),
                        "label": "controlled", "app_version": "test"}).json()["device_id"]
                    session = client.post("/api/v2/assist-sessions", headers={**headers, "Idempotency-Key": str(uuid4())},
                        json={"device_id": device, "protocol_version": "2.0"}).json()["session_id"]
                    with client.websocket_connect(f"/api/v2/assist-sessions/{session}/stream", headers=headers) as ws:
                        ready = ws.receive_json()
                        self.assertEqual(ready["type"], "session.ready")
                        worker._process.terminate()  # 仅终止本测试直接创建的工作器句柄。
                        worker._process.join(2)
                        timer = threading.Timer(3, lambda: ws.send_json({"type": "ping", "protocol_version": "2.0",
                            "session_id": session, "connection_id": ready["connection_id"], "seq": 1, "nonce": str(uuid4())}))
                        timer.start()
                        try:
                            message = ws.receive_json()
                            self.assertEqual(message["type"], "error")
                            self.assertEqual(message["error"]["code"], "MODEL_UNAVAILABLE")
                        finally:
                            timer.cancel(); timer.join()
                    deadline = time.monotonic()+8
                    while time.monotonic() < deadline and client.get("/readyz").status_code != 200:
                        time.sleep(.05)
                    self.assertEqual(client.get("/readyz").status_code, 200)
                    self.assertEqual(worker.restarts, 1)
                    worker._process.terminate(); worker._process.join(2)
                    deadline = time.monotonic()+3
                    while time.monotonic() < deadline and worker.detail != "restart_exhausted":
                        time.sleep(.02)
                    self.assertEqual(worker.detail, "restart_exhausted")
                    self.assertIsNone(worker.pid)
            finally:
                database.close()

    def test_missing_real_weights_are_reported_unavailable_over_existing_protocol(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = IdentityDatabase("sqlite:///" + (root / "api.db").as_posix())
            tokens = TokenFixture()
            migrate(database)
            try:
                with tokens.mock_jwks(), TestClient(create_app(database, tokens.verifier,
                        vision_config=VisionConfig(backend="yolo", weights=str(root / "missing.pt")))) as client:
                    self.assertEqual(client.app.state.inference_worker.detail, "models_unavailable")
                    self.assertIsNone(client.app.state.inference_worker.pid)
                    self.assertEqual(client.get("/readyz").status_code, 503)
                    headers = {"Authorization": "Bearer " + tokens.token()}
                    device = client.post("/api/v2/devices", headers=headers, json={
                        "installation_id": str(uuid4()), "label": "phone", "app_version": "0.2.0"}).json()["device_id"]
                    session = client.post("/api/v2/assist-sessions", headers={**headers, "Idempotency-Key": str(uuid4())},
                        json={"device_id": device, "protocol_version": "2.0"}).json()["session_id"]
                    with self.assertRaises(WebSocketDenialResponse) as denied:
                        with client.websocket_connect(f"/api/v2/assist-sessions/{session}/stream", headers=headers):
                            pass
                    self.assertEqual(denied.exception.status_code, 503)
                    self.assertEqual(denied.exception.json()["error"]["code"], "MODEL_UNAVAILABLE")
            finally:
                database.close()

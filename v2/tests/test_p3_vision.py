"""P3 感知管道端口测试、固定序列回放测试与 2.0 WebSocket 端到端契约验证。"""

from __future__ import annotations

from eyeguide.contracts.examples import JPEG_B64

from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

from fastapi.testclient import TestClient

from eyeguide.adapters.fake import SystemClock
from eyeguide.adapters.identity_store import IdentityDatabase
from eyeguide.adapters.vision_pipeline import (
    CompositeVisionPipeline,
    ModelInfo,
    YoloObstacleDetector,
)
from eyeguide.contracts.models import ServerMessage
from eyeguide.domain.risk_policy import HazardPostProcessor
from eyeguide.domain.session import BlindRoadAssessment, DetectedObject, FrameJob
from eyeguide.entrypoints.api.v2_app import create_app
from eyeguide.runtime.session_manager import SessionManager
from identity_support import TokenFixture, migrate


class _ManualClock:
    def __init__(self, start: float = 100.0) -> None:
        self._now = start

    def advance(self, seconds: float) -> None:
        self._now += seconds

    def wall_ms(self) -> float:
        return self._now * 1000.0

    def monotonic(self) -> float:
        return self._now


class _StubObstacleDetector:
    def __init__(self, responses: list[list[DetectedObject]], *, available: bool = True, fail: bool = False) -> None:
        self._responses = list(responses)
        self._fail = fail
        self._info = ModelInfo(name="stub-yolo", version="1.0", available=available)

    @property
    def model_info(self) -> ModelInfo:
        return self._info

    def detect(self, image_bytes: bytes) -> list[DetectedObject]:
        if self._fail:
            raise RuntimeError("detector crashed")
        if len(self._responses) > 1:
            return self._responses.pop(0)
        return self._responses[0] if self._responses else []


class _StubBlindRoadSegmenter:
    def __init__(self, responses: list[BlindRoadAssessment], *, available: bool = True, fail: bool = False) -> None:
        self._responses = list(responses)
        self._fail = fail
        self._info = ModelInfo(name="stub-seg", version="1.0", available=available)

    @property
    def model_info(self) -> ModelInfo:
        return self._info

    def segment(self, image_bytes: bytes) -> BlindRoadAssessment:
        if self._fail:
            raise RuntimeError("segmenter crashed")
        if len(self._responses) > 1:
            return self._responses.pop(0)
        return self._responses[0]


class P3VisionTests(unittest.TestCase):
    def test_unavailable_models_never_report_safe(self) -> None:
        clock = _ManualClock()
        pipeline = CompositeVisionPipeline(
            obstacle_detector=_StubObstacleDetector([], available=False),
            blind_road_segmenter=_StubBlindRoadSegmenter([], available=False),
        )
        post = HazardPostProcessor(clock)
        job = FrameJob("f1", 1, 1000.0, b"img", 1000.0)

        raw = pipeline.analyze(b"img")
        final = post.process(job, raw)
        self.assertEqual(final.status, "unavailable")
        self.assertEqual(final.hazard_level, "unknown")
        self.assertIsNone(final.speech)

        known_classes_only = CompositeVisionPipeline(obstacle_detector=_StubObstacleDetector([[]]))
        empty = post.process(job, known_classes_only.analyze(b"img"))
        self.assertEqual(empty.hazard_level, "unknown")
        self.assertIsNone(empty.speech)

    def test_yolo_missing_weights_degrades_gracefully(self) -> None:
        detector = YoloObstacleDetector("non_existent_weights.pt", version="test")
        self.assertFalse(detector.model_info.available)
        self.assertEqual(detector.model_info.detail, "weights_not_found")

    def test_fixed_sequence_replay_cooldown_and_escalation(self) -> None:
        clock = _ManualClock(start=10.0)
        far_person = DetectedObject("person", 0.9, (0.4, 0.3, 0.5, 0.5), "center", distance_meters=5.0)
        close_person = DetectedObject("person", 0.95, (0.3, 0.2, 0.7, 0.9), "center", distance_meters=1.2)

        pipeline = CompositeVisionPipeline(
            obstacle_detector=_StubObstacleDetector([
                [far_person],
                [far_person],
                [close_person],
                [],
            ]),
            blind_road_segmenter=_StubBlindRoadSegmenter([
                BlindRoadAssessment(status="not_detected", direction="unknown", blocked=None),
                BlindRoadAssessment(status="not_detected", direction="unknown", blocked=None),
                BlindRoadAssessment(status="not_detected", direction="unknown", blocked=None),
                BlindRoadAssessment(status="detected", direction="center", blocked=True),
            ]),
        )
        post = HazardPostProcessor(clock, cooldown_seconds=3.0)

        # 帧 1：远距离行人 -> low，首次播报 normal
        r1 = post.process(FrameJob("f1", 1, 100.0, b"1", 100.0), pipeline.analyze(b"1"))
        self.assertEqual(r1.hazard_level, "low")
        self.assertIsNotNone(r1.speech)
        self.assertEqual(r1.speech.priority, "normal")

        # 帧 2：1 秒后同风险等级 -> 冷却去重，不播报
        clock.advance(1.0)
        r2 = post.process(FrameJob("f2", 2, 1100.0, b"2", 1100.0), pipeline.analyze(b"2"))
        self.assertEqual(r2.hazard_level, "low")
        self.assertIsNone(r2.speech)

        # 帧 3：1.5 秒后距离逼近 -> 升级为 high，打破冷却并触发 urgent
        clock.advance(0.5)
        r3 = post.process(FrameJob("f3", 3, 1600.0, b"3", 1600.0), pipeline.analyze(b"3"))
        self.assertEqual(r3.hazard_level, "high")
        self.assertIsNotNone(r3.speech)
        self.assertEqual(r3.speech.priority, "urgent")

        # 帧 4：无障碍物但盲道被占用 -> medium，触发盲道提醒
        clock.advance(0.5)
        r4 = post.process(FrameJob("f4", 4, 2100.0, b"4", 2100.0), pipeline.analyze(b"4"))
        self.assertEqual(r4.hazard_level, "medium")
        self.assertIsNotNone(r4.speech)
        self.assertEqual(r4.speech.code, "BLIND_ROAD_BLOCKED")

    def test_v2_websocket_emits_structured_detections_and_speech(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "p3.db"
            database = IdentityDatabase(f"sqlite:///{db_path.as_posix()}")
            migrate(database)
            tokens = TokenFixture()
            shared_pipeline = CompositeVisionPipeline(
                obstacle_detector=_StubObstacleDetector([
                    [DetectedObject("car", 0.92, (0.3, 0.3, 0.7, 0.85), "center", distance_meters=1.3)]
                ]),
                blind_road_segmenter=_StubBlindRoadSegmenter(
                    [BlindRoadAssessment(status="detected", direction="center", blocked=True)]
                ),
            )
            clock = SystemClock()
            manager = SessionManager(
                pipeline_factory=lambda: shared_pipeline,
                clock=clock,
                post_processor_factory=lambda: HazardPostProcessor(clock, cooldown_seconds=3.0),
            )

            try:
                with tokens.mock_jwks():
                    app = create_app(database=database, verifier=tokens.verifier, session_manager=manager)
                    with TestClient(app) as client:
                        headers = {"Authorization": f"Bearer {tokens.token(subject='p3-user')}"}
                        dev = client.post(
                            "/api/v2/devices",
                            headers=headers,
                            json={"installation_id": str(uuid4()), "label": "Phone", "app_version": "0.2.0"},
                        ).json()
                        sess = client.post(
                            "/api/v2/sessions",
                            headers=headers,
                            json={"device_id": dev["device_id"], "protocol_version": "2.0"},
                        ).json()

                        with client.websocket_connect(
                            f"/api/v2/sessions/{sess['session_id']}/stream",
                            headers=headers,
                        ) as ws:
                            ready = ServerMessage.model_validate(ws.receive_json()).root
                            self.assertEqual(ready.type, "session.ready")
                            self.assertEqual(ready.capabilities.backend, "real")
                            self.assertTrue(ready.capabilities.obstacles)
                            frame_id = str(uuid4())
                            ws.send_json({
                                "type": "sensor.frame",
                                "protocol_version": "2.0",
                                "session_id": sess["session_id"],
                                "connection_id": str(ready.connection_id),
                                "seq": 1,
                                "frame_id": frame_id,
                                "captured_elapsed_ms": 5000.0,
                                "width": 2,
                                "height": 2,
                                "image_jpeg_b64": JPEG_B64,
                            })
                            acc = ServerMessage.model_validate(ws.receive_json()).root
                            self.assertEqual(acc.type, "frame.accepted")

                            res = ServerMessage.model_validate(ws.receive_json()).root
                            self.assertEqual(res.type, "frame.result")
                            self.assertEqual(res.status, "ok")
                            self.assertEqual(res.hazard_level, "high")
                            self.assertEqual(len(res.detections), 1)
                            self.assertEqual(res.detections[0].label, "car")
                            self.assertEqual(res.blind_road.status, "detected")
                            self.assertTrue(res.blind_road.blocked)
                            self.assertIsNotNone(res.speech)
                            self.assertEqual(res.speech.priority, "urgent")
            finally:
                database.close()


if __name__ == "__main__":
    unittest.main()

"""深度语义、异常边界与兼容检查；不依赖实际 AI 包或扩大模型测试规模。"""

import copy
import unittest
from uuid import uuid4

from jsonschema import Draft202012Validator
from pydantic import ValidationError

from eyeguide.adapters.depth_anything import DepthConfig, LocalDepthAnythingEstimator
from eyeguide.adapters.depth_geometry import depth_range_status, depth_size_override, foot_region
from eyeguide.adapters.fake import SystemClock
from eyeguide.adapters.vision_pipeline import CompositeVisionPipeline, ModelInfo
from eyeguide.contracts.models import DepthObservation, FrameResult, ServerMessage
from eyeguide.domain.risk_policy import HazardPostProcessor
from eyeguide.domain.session import DepthAssessment, DetectedObject, FrameJob, FrameOutput, RelativeDepthMap, RelativeDepthRegion
from eyeguide.entrypoints.api.vision_config import VisionConfig
from eyeguide.entrypoints.frame_presenter import frame_result_message


class StubDepth:
    model_info = ModelInfo("controlled-depth", "1", True)

    def estimate(self, image_bytes, detections):
        return DepthAssessment("ok", 100, 200,
            tuple(RelativeDepthRegion(i, .25) for i in range(len(detections))))


class DepthTests(unittest.TestCase):
    def test_opt_in_input_budget_keeps_patch_grid_and_full_frame_coordinates(self):
        self.assertIsNone(depth_size_override(810, 1080, 0))
        self.assertIsNone(depth_size_override(640, 640, 518))
        self.assertEqual(depth_size_override(810, 1080, 518), {"width": 392, "height": 518})
        self.assertEqual(depth_size_override(1080, 810, 518), {"width": 518, "height": 392})
        for invalid in (-1, 279, 519, 1050, True):
            with self.subTest(edge=invalid), self.assertRaises(ValueError):
                DepthConfig("local", max_input_edge=invalid)

    def output(self, *, depth=True, status="ok"):
        pipeline = CompositeVisionPipeline(depth_estimator=StubDepth())
        raw = pipeline.analyze(b"controlled")
        detection = DetectedObject("person", .9, (.25, .1, .75, .9), "center")
        raw = type(raw)(hazard_level="unknown", hazard_summary="controlled", status=status,
                        detections=(detection,), depth=DepthAssessment("ok", 100, 200,
                        (RelativeDepthRegion(0, .25),), RelativeDepthMap(b"private", 100, 200)) if depth else None)
        job = FrameJob(str(uuid4()), 1, 100, b"jpeg", 100)
        return FrameOutput(job, raw, 1, 101)

    def test_finite_flat_and_invalid_depth_ranges_and_bbox_alignment(self):
        self.assertEqual(depth_range_status(1, 3, True), "ok")
        self.assertEqual(depth_range_status(1, 1, True), "unknown")
        self.assertEqual(depth_range_status(0, 0, False), "unavailable")
        self.assertEqual(depth_range_status(-1, 2, True), "unavailable")
        self.assertEqual(depth_range_status(float("nan"), 2, True), "unavailable")
        self.assertEqual(foot_region((.25, .1, .75, .9), 100, 200), (25, 116, 75, 180))
        self.assertIsNone(foot_region((.4, .4, .4, .9), 100, 200))

    def test_missing_assets_or_disabled_modes_do_not_fall_back_to_fake(self):
        config = DepthConfig("missing-local-model")
        self.assertFalse(LocalDepthAnythingEstimator(config).model_info.available)
        with self.assertRaises(ValueError):
            DepthConfig("", "cpu")
        with self.assertRaises(ValueError):
            VisionConfig(backend="depth")
        with self.assertRaises(ValueError):
            VisionConfig(backend="fake", depth=config)

    def test_relative_wire_semantics_never_claim_metric_or_leak_map(self):
        message = frame_result_message(self.output(), uuid4(), uuid4()).model_dump(mode="json")
        ServerMessage.model_validate(message)
        self.assertIsNone(message["detections"][0]["distance_meters"])
        self.assertEqual(message["depth"]["representation"], "relative")
        self.assertTrue(message["depth"]["nearer_is_lower"])
        self.assertFalse(message["depth"]["metric_validated"])
        self.assertNotIn("map", message["depth"])
        invalid = copy.deepcopy(message)
        invalid["depth"]["metric_validated"] = True
        with self.assertRaises(ValidationError):
            FrameResult.model_validate(invalid)
        self.assertFalse(Draft202012Validator(ServerMessage.model_json_schema()).is_valid(invalid))

    def test_expired_or_unknown_observation_cannot_expose_valid_regions(self):
        message = frame_result_message(self.output(status="expired"), uuid4(), uuid4()).model_dump(mode="json")
        self.assertEqual(message["depth"]["status"], "unknown")
        self.assertEqual(message["depth"]["regions"], [])
        invalid = copy.deepcopy(message)
        invalid["depth"]["status"] = "ok"
        with self.assertRaises(ValidationError):
            FrameResult.model_validate(invalid)
        self.assertFalse(Draft202012Validator(ServerMessage.model_json_schema()).is_valid(invalid))
        with self.assertRaises(ValidationError):
            DepthObservation(status="unknown", regions=[{"detection_index": 0, "relative_depth": .2}])

    def test_depth_alone_gives_no_speech_and_disabled_depth_keeps_old_json(self):
        raw = CompositeVisionPipeline(depth_estimator=StubDepth()).analyze(b"controlled")
        job = FrameJob(str(uuid4()), 1, 100, b"jpeg", 100)
        result = HazardPostProcessor(SystemClock()).process(job, raw)
        self.assertEqual((result.status, result.hazard_level, result.speech), ("ok", "unknown", None))
        self.assertEqual(result.depth.status, "ok")
        old = frame_result_message(self.output(depth=False), uuid4(), uuid4()).model_dump(mode="json")
        self.assertNotIn("depth", old)

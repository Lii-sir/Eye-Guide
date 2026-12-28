"""受控同步点验证真实重叠/同帧/降级；不以sleep微基准声称硬件速度。"""

import threading
import unittest
from unittest.mock import patch

from eyeguide.adapters.vision_pipeline import CompositeVisionPipeline, ModelInfo
from eyeguide.adapters.depth_anything import DepthConfig
from eyeguide.adapters.paddle_blind_road import BlindRoadConfig
from eyeguide.domain.session import BlindRoadAssessment, DepthAssessment
from eyeguide.entrypoints.api.vision_config import parallel_auxiliary_from_environment


class AuxiliaryTests(unittest.TestCase):
    def test_depth_and_blind_share_current_frame_and_join_before_return(self):
        depth_started, blind_done = threading.Event(), threading.Event()
        observed = []
        class Depth:
            model_info = ModelInfo("controlled-depth", "1", True)
            supports_background_inference = True
            def estimate(self, image, detections):
                depth_started.set()
                if not blind_done.wait(2): raise RuntimeError("branches did not overlap")
                observed.append(("depth", image))
                return DepthAssessment("ok", 10, 10)
        class Blind:
            model_info = ModelInfo("controlled-blind", "1", True)
            def segment(self, image):
                if not depth_started.wait(2): raise RuntimeError("depth not started")
                observed.append(("blind", image)); blind_done.set()
                return BlindRoadAssessment(status="not_detected", width=10, height=10)
        pipeline = CompositeVisionPipeline(depth_estimator=Depth(), blind_road_segmenter=Blind(),
                                           max_concurrency=1, parallel_auxiliary=True)
        try:
            for image in (b"first-frame", b"second-frame"):
                depth_started.clear(); blind_done.clear()
                result = pipeline.analyze(image)
                self.assertTrue(all(result.capabilities[key] for key in ("depth", "blind_road")))
                self.assertEqual(observed[-2:], [("blind", image), ("depth", image)])
                self.assertEqual(result.timings["auxiliary_parallel"], 1)
        finally: pipeline.close()
        with self.assertRaises(RuntimeError): pipeline.analyze(b"after-close")

    def test_failure_is_unknown_and_auto_only_selects_supported_devices(self):
        class BrokenDepth:
            model_info = ModelInfo("controlled-depth", "1", True)
            supports_background_inference = True
            def estimate(self, image, detections): raise RuntimeError("controlled failure")
        class Blind:
            model_info = ModelInfo("controlled-blind", "1", True)
            def segment(self, image): return BlindRoadAssessment(status="not_detected")
        pipeline = CompositeVisionPipeline(depth_estimator=BrokenDepth(), blind_road_segmenter=Blind(),
                                           max_concurrency=1, parallel_auxiliary=True)
        try:
            result = pipeline.analyze(b"controlled")
            self.assertFalse(result.capabilities["depth"])
            self.assertEqual(result.hazard_level, "unknown")
            self.assertIsNone(result.speech)
            self.assertEqual(result.depth.status, "unavailable")
        finally: pipeline.close()
        blind = BlindRoadConfig("weights", "config", "source")
        with patch.dict("os.environ", {"EYEGUIDE_PARALLEL_AUXILIARY": "auto"}):
            self.assertTrue(parallel_auxiliary_from_environment(blind, DepthConfig("model", "cuda:0")))
            self.assertFalse(parallel_auxiliary_from_environment(blind, DepthConfig("model", "cpu")))
        with patch.dict("os.environ", {"EYEGUIDE_PARALLEL_AUXILIARY": "true"}):
            with self.assertRaises(ValueError): parallel_auxiliary_from_environment(blind, DepthConfig("model", "cpu"))

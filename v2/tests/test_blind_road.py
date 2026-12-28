"""少量盲道边界验证；基础环境无需 Paddle 或 NumPy。"""

from io import BytesIO
import unittest
from uuid import uuid4

from PIL import Image

from eyeguide.adapters.blind_road_geometry import observe_mask, restore_roi_mask
from eyeguide.adapters.fake import SystemClock
from eyeguide.adapters.paddle_blind_road import BlindRoadConfig, PaddleBlindRoadSegmenter, without_pretrained
from eyeguide.domain.risk_policy import HazardPostProcessor
from eyeguide.domain.session import BlindRoadAssessment, DetectedObject, FrameJob, FrameOutput, VisionResult
from eyeguide.entrypoints.api.vision_config import VisionConfig
from eyeguide.entrypoints.frame_presenter import frame_result_message


class BlindRoadTests(unittest.TestCase):
    def observation(self, mask, **overrides):
        options = dict(roi_top=2, foreground_confidence=.95, background_confidence=.9,
                       raw_foreground=True, min_confidence=.8, min_area_ratio=.015, include_mask=True)
        options.update(overrides)
        return observe_mask(mask, **options)

    def test_roi_mask_restores_frame_coordinates_without_filling_unobserved_region(self):
        with Image.new("L", (2, 2), 0) as reduced:
            reduced.putpixel((1, 1), 255)
            mask = restore_roi_mask(reduced, 4, 6, 2)
        with mask:
            expected = [255 if x >= 2 and y >= 4 else 0 for y in range(6) for x in range(4)]
            self.assertEqual(list(mask.tobytes()), expected)
            observation = self.observation(mask)
        self.assertEqual((observation.status, observation.direction, observation.blocked), ("detected", "unknown", None))
        self.assertEqual((observation.mask.width, observation.mask.height, observation.mask.roi_top), (4, 6, 2))
        with Image.open(BytesIO(observation.mask.png)) as restored:
            self.assertEqual(list(restored.tobytes()), expected)

    def test_negative_small_or_uncertain_masks_never_invent_direction_or_occupancy(self):
        with Image.new("L", (10, 10), 0) as mask:
            absent = self.observation(mask, raw_foreground=False, foreground_confidence=0, background_confidence=.99)
            uncertain = self.observation(mask, foreground_confidence=0, background_confidence=.55)
            mask.putpixel((5, 9), 255)
            tiny = self.observation(mask)
        self.assertEqual([absent.status, uncertain.status, tiny.status], ["not_detected", "unavailable", "unavailable"])
        self.assertTrue(all(item.direction == "unknown" and item.blocked is None for item in (absent, uncertain, tiny)))

    def test_missing_assets_and_incomplete_config_do_not_load_or_fall_back(self):
        config = BlindRoadConfig("missing.pdparams", "missing.yml", "missing-paddleseg")
        self.assertFalse(PaddleBlindRoadSegmenter(config).model_info.available)
        with self.assertRaises(ValueError):
            BlindRoadConfig("", "config", "root")
        with self.assertRaises(ValueError):
            VisionConfig(backend="blind-road")
        with self.assertRaises(ValueError):
            VisionConfig(backend="fake", blind_road=config)
        raw = {"backbone": {"pretrained": "https://example.invalid/weights"}, "pretrained": "old"}
        sanitized = without_pretrained(raw)
        self.assertIsNone(sanitized["backbone"]["pretrained"])
        self.assertEqual(raw["pretrained"], "old")

    def test_preview_stays_out_of_wire_contract_and_obstacle_alert_has_priority(self):
        with Image.new("L", (8, 8), 255) as mask:
            blind = self.observation(mask)
        clock = SystemClock()
        raw = VisionResult("unknown", "test", blind_road=blind,
                           detections=(DetectedObject("car", .9, (.3, .2, .7, .95), "center"),))
        job = FrameJob(str(uuid4()), 1, 100, b"jpeg", 100)
        result = HazardPostProcessor(clock).process(job, raw)
        self.assertEqual(result.hazard_level, "high")
        self.assertEqual(result.speech.code, "OBSTACLE_ALERT")
        message = frame_result_message(FrameOutput(job, result, 1, 101), uuid4(), uuid4()).model_dump(mode="json")
        self.assertEqual(set(message["blind_road"]), {"status", "direction", "blocked"})
        self.assertEqual(message["blind_road"], {"status": "detected", "direction": "unknown", "blocked": None})

"""融合规则必要验证：同帧、降级、冲突、相对排序和旧合约兼容。"""

from dataclasses import replace
import unittest
from uuid import uuid4

from PIL import Image

from eyeguide.adapters.blind_road_geometry import observe_mask
from eyeguide.adapters.fake import SystemClock
from eyeguide.contracts.models import ServerMessage
from eyeguide.domain.risk_fusion import FusionConfig
from eyeguide.domain.risk_policy import HazardPostProcessor
from eyeguide.domain.session import BlindRoadAssessment, BlindRoadRegion, DepthAssessment, DetectedObject, FrameJob, FrameOutput, RelativeDepthRegion, VisionResult
from eyeguide.entrypoints.frame_presenter import frame_result_message


class FusionTests(unittest.TestCase):
    def raw(self):
        return VisionResult("unknown", "controlled", capabilities={"obstacles": True, "blind_road": True, "depth": True},
            detections=(DetectedObject("person", .9, (.3, .2, .7, .95), "center"),),
            blind_road=BlindRoadAssessment("detected", "unknown", None, None, 100, 100, (BlindRoadRegion(0, .5, .1),)),
            depth=DepthAssessment("ok", 100, 100, (RelativeDepthRegion(0, .2),)), frame_size=(100, 100))

    def process(self, raw):
        job = FrameJob(str(uuid4()), 1, 100, b"jpeg", 100)
        result = HazardPostProcessor(SystemClock(), fusion=FusionConfig(True)).process(job, raw)
        ServerMessage.model_validate(frame_result_message(FrameOutput(job, result, 1, 101), uuid4(), uuid4()).model_dump(mode="json"))
        return result

    def test_observed_overlap_is_only_a_candidate_and_never_metric(self):
        result = self.process(self.raw())
        self.assertEqual(result.risk.status, "observed")
        self.assertIn("image_overlap_candidate", result.risk.reasons)
        self.assertEqual(result.speech.code, "BLIND_ROAD_OVERLAP")
        self.assertNotIn("被占用", result.speech.text)
        self.assertNotIn("米", result.speech.text)
        self.assertIsNone(result.blind_road.blocked)

    def test_missing_or_uncertain_source_and_no_target_remain_unknown(self):
        raw = self.raw()
        cases = [replace(raw, capabilities={**raw.capabilities, "depth": False}),
                 replace(raw, blind_road=replace(raw.blind_road, status="unavailable")),
                 replace(raw, detections=(), blind_road=replace(raw.blind_road, regions=()),
                         depth=replace(raw.depth, regions=()))]
        for case in cases:
            result = self.process(case)
            self.assertEqual((result.risk.status, result.hazard_level, result.speech), ("unknown", "unknown", None))

    def test_geometry_and_index_conflicts_clear_unsafe_evidence(self):
        raw = self.raw()
        for case in (replace(raw, depth=replace(raw.depth, width=99)),
                     replace(raw, depth=replace(raw.depth, regions=(RelativeDepthRegion(1, .2),))),
                     replace(raw, blind_road=replace(raw.blind_road, status="not_detected"))):
            result = self.process(case)
            self.assertEqual((result.risk.status, result.hazard_level, result.speech), ("conflict", "unknown", None))
            self.assertEqual(result.detections, ())

    def test_expired_frame_and_relative_rank_never_become_distance_thresholds(self):
        raw = self.raw()
        expired = self.process(replace(raw, status="expired"))
        self.assertEqual((expired.risk.status, expired.speech), ("expired", None))
        # 图内相对数值大小本身不升降风险；选同一目标时两端值均保留同一个框风险。
        low = self.process(replace(raw, depth=replace(raw.depth, regions=(RelativeDepthRegion(0, 0.0),))))
        high = self.process(replace(raw, depth=replace(raw.depth, regions=(RelativeDepthRegion(0, 1.0),))))
        self.assertEqual(low.hazard_level, high.hazard_level)

    def test_mask_overlap_uses_same_bbox_foot_coordinates(self):
        obj = self.raw().detections[0]
        with Image.new("L", (100, 100), 0) as mask:
            for y in range(65, 95):
                for x in range(30, 70):
                    mask.putpixel((x, y), 255)
            observation = observe_mask(mask, roi_top=42, foreground_confidence=.95, background_confidence=.1,
                raw_foreground=True, min_confidence=.8, min_area_ratio=.015, include_mask=False, detections=[obj])
        self.assertEqual(observation.regions[0].box_overlap, 1)
        self.assertEqual(observation.regions[0].road_overlap, 1)

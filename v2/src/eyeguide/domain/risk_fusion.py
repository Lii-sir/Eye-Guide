"""同帧证据融合规则；重叠只表示图像候选，相对深度只参与同级目标排序。"""

from dataclasses import dataclass, replace
import math
import os

from eyeguide.domain.session import BlindRoadAssessment, DepthAssessment, RiskAssessment, RiskEvidence, SpeechCandidate


@dataclass(frozen=True)
class FusionConfig:
    enabled: bool = False
    min_confidence: float = .45
    min_box_overlap: float = .12
    min_road_overlap: float = .02

    def __post_init__(self):
        if not all(math.isfinite(v) and 0 < v <= 1 for v in (
                self.min_confidence, self.min_box_overlap, self.min_road_overlap)):
            raise ValueError("融合置信度和重叠阈值必须在 0—1 内")

    @classmethod
    def from_environment(cls):
        enabled = os.environ.get("EYEGUIDE_FUSION_ENABLED", "false").lower()
        if enabled not in ("true", "false"):
            raise ValueError("EYEGUIDE_FUSION_ENABLED 必须为 true 或 false")
        return cls(enabled == "true", float(os.environ.get("EYEGUIDE_FUSION_MIN_CONFIDENCE", ".45")),
                   float(os.environ.get("EYEGUIDE_FUSION_MIN_BOX_OVERLAP", ".12")),
                   float(os.environ.get("EYEGUIDE_FUSION_MIN_ROAD_OVERLAP", ".02")))


RANK = {"unknown": 0, "low": 1, "medium": 2, "high": 3}
LABELS = {"person": "行人", "bus": "公交车", "car": "汽车", "bicycle": "自行车", "motorcycle": "摩托车"}
POSITIONS = {"left": "左侧", "center": "正前方", "right": "右侧", "unknown": "前方"}
SUMMARIES = {
    "no_obstacle": "未检出已知目标，风险未知，不代表可以通行",
    "low_detection_confidence": "目标检测可信度不足，风险未知",
    "geometry_mismatch": "同帧证据尺寸不一致，未生成场景提示",
    "region_index_mismatch": "同帧证据索引不一致，未生成场景提示",
    "blind_road_unknown": "盲道观测不确定，融合风险未知",
    "depth_unknown": "相对深度不确定，融合风险未知",
}


def fuse_evidence(raw, config, assess):
    def unknown(status, *reasons):
        conflict = status in ("conflict", "expired", "unavailable")
        depth = DepthAssessment("unknown" if status in ("conflict", "expired") else "unavailable") if conflict and raw.depth else raw.depth
        summary = ("结果已过期，未生成场景提示" if status == "expired" else
                   "感知不可用，未生成场景提示" if status == "unavailable" else
                   SUMMARIES.get(reasons[0], "融合证据不足或冲突，风险未知"))
        return replace(raw, hazard_level="unknown", hazard_summary=summary, speech=None,
            detections=() if conflict else raw.detections,
            blind_road=BlindRoadAssessment() if conflict else raw.blind_road,
            depth=depth, risk=RiskAssessment(status, tuple(reasons), summary=summary))

    if raw.status != "ok":
        return unknown("expired" if raw.status == "expired" else "unavailable", "frame_" + raw.status)
    missing = ["missing_" + name for name in ("obstacles", "blind_road", "depth") if not raw.capabilities.get(name)]
    if missing:
        return unknown("unknown", *missing)
    blind, depth = raw.blind_road, raw.depth
    if blind.status not in ("detected", "not_detected"):
        return unknown("unknown", "blind_road_unknown")
    if depth is None or depth.status != "ok":
        return unknown("unknown", "depth_unknown")
    if raw.frame_size is None or (blind.width, blind.height) != raw.frame_size or (depth.width, depth.height) != raw.frame_size:
        return unknown("conflict", "geometry_mismatch")
    detections = raw.detections[:100]
    road = {region.detection_index: region for region in blind.regions}
    relative = {region.detection_index: region.relative_depth for region in depth.regions}
    indices = set(range(len(detections)))
    if (set(road) != indices or set(relative) != indices or len(road) != len(blind.regions)
            or len(relative) != len(depth.regions)):
        return unknown("conflict", "region_index_mismatch")
    evidence = []
    candidates = []
    for index, obj in enumerate(detections):
        left, top, right, bottom = obj.bbox
        overlap, value = road[index], relative[index]
        numbers = (*obj.bbox, obj.confidence, overlap.box_overlap, overlap.road_overlap)
        if (not all(math.isfinite(v) and 0 <= v <= 1 for v in numbers) or left >= right or top >= bottom
                or obj.direction not in POSITIONS):
            return unknown("conflict", "invalid_geometry_or_confidence")
        if value is None:
            return unknown("unknown", "depth_region_unknown")
        if not math.isfinite(value) or not 0 <= value <= 1:
            return unknown("conflict", "invalid_relative_depth")
        if blind.status == "not_detected" and (overlap.box_overlap > 0 or overlap.road_overlap > 0):
            return unknown("conflict", "blind_mask_conflict")
        if obj.confidence < config.min_confidence:
            continue
        # 从图像框复用原规则，不用相对值套米制阈值。
        visual = assess(replace(obj, distance_meters=None))
        overlapping = (blind.status == "detected" and overlap.box_overlap >= config.min_box_overlap
                       and overlap.road_overlap >= config.min_road_overlap)
        level = "medium" if overlapping and RANK[visual] < RANK["medium"] else visual
        evidence.append(RiskEvidence(index, obj.confidence, visual, overlap.box_overlap, overlap.road_overlap, value))
        candidates.append((RANK[level], overlapping, -value, obj.confidence, index, level))
    if not candidates:
        return unknown("unknown", "no_obstacle" if not detections else "low_detection_confidence",
                       "blind_visible" if blind.status == "detected" else "blind_not_detected")
    _, overlapping, _, _, index, level = max(candidates)
    obj = detections[index]
    reasons = ("obstacle_detected", "bbox_priority", "relative_order_only",
               "blind_visible" if blind.status == "detected" else "blind_not_detected")
    if overlapping:
        reasons += ("image_overlap_candidate",)
        code, text = "BLIND_ROAD_OVERLAP", "注意，画面中目标与盲道可见区域重叠"
    else:
        code = "OBSTACLE_ALERT"
        text = f"{'紧急注意' if level == 'high' else '注意'}，画面{POSITIONS[obj.direction]}有{LABELS.get(obj.label, obj.label)}目标"
    speech = SpeechCandidate(code, text, "urgent" if level == "high" else "normal",
                             f"fusion:{obj.label}:{obj.direction}:{code}")
    return replace(raw, hazard_level=level, hazard_summary=text, speech=speech,
                   blind_road=replace(blind, direction="unknown", blocked=None),
                   risk=RiskAssessment("observed", reasons, tuple(evidence), index, text))

"""P3 每会话独立的有状态风险评估与冷却去重后处理器（纯规则，无模型/框架依赖）。"""

from __future__ import annotations

from eyeguide.domain.session import (
    BlindRoadAssessment,
    DepthAssessment,
    DetectedObject,
    FrameJob,
    SpeechCandidate,
    VisionResult,
)
from eyeguide.ports.clock import Clock
from dataclasses import replace
from eyeguide.domain.risk_fusion import FusionConfig, fuse_evidence


_HAZARD_RANK = {
    "unknown": 0,
    "none": 1,
    "low": 2,
    "medium": 3,
    "high": 4,
}

_DIRECTION_CN = {
    "left": "左侧",
    "center": "正前方",
    "right": "右侧",
    "unknown": "前方",
}


def direction_from_bbox(bbox: tuple[float, float, float, float]) -> str:
    """根据归一化框水平中心划分 left / center / right。"""
    center_x = (bbox[0] + bbox[2]) / 2.0
    if center_x < 0.35:
        return "left"
    if center_x > 0.65:
        return "right"
    return "center"


def assess_object_hazard(obj: DetectedObject) -> str:
    """评估单个障碍物的风险等级：有可信距离时优先用距离，无距离时仅用位置与画面占比。"""
    in_center = obj.direction == "center"
    if obj.distance_meters is not None:
        if obj.distance_meters <= 1.5:
            return "high"
        if obj.distance_meters <= 3.5:
            return "medium" if in_center else "low"
        return "low"

    left, top, right, bottom = obj.bbox
    area = max(0.0, right - left) * max(0.0, bottom - top)
    height = max(0.0, bottom - top)
    if in_center and (height >= 0.45 or area >= 0.18 or bottom >= 0.88):
        return "high"
    if in_center and (height >= 0.22 or area >= 0.06):
        return "medium"
    if height >= 0.35 or area >= 0.12:
        return "medium"
    return "low"


class HazardPostProcessor:
    """每会话独占的有状态后处理器：计算风险等级、生成候选语音并执行冷却去重。"""

    def __init__(self, clock: Clock, cooldown_seconds: float = 3.0, *, fusion: FusionConfig | None = None) -> None:
        self._clock = clock
        self._cooldown_seconds = cooldown_seconds
        self._last_emitted: dict[str, tuple[float, str]] = {}
        self._fusion = fusion

    def process(self, job: FrameJob, raw_result: VisionResult) -> VisionResult:
        if self._fusion is not None and self._fusion.enabled:
            result = fuse_evidence(raw_result, self._fusion, assess_object_hazard)
            if result.speech is not None:
                result = replace(result, speech=self._apply_cooldown(result.speech, result.hazard_level))
            return result
        # 识别不可用或已过期时，不得伪装成安全，也不得生成语音提醒。
        if raw_result.status != "ok":
            return VisionResult(
                hazard_level="unknown",
                hazard_summary="实时感知暂不可用",
                status=raw_result.status,
                capabilities=raw_result.capabilities,
                model_versions=raw_result.model_versions,
                source=raw_result.source,
                detections=(),
                blind_road=BlindRoadAssessment(status="unavailable", direction="unknown", blocked=None),
                speech=None,
                depth=(DepthAssessment("unavailable" if raw_result.status == "unavailable" else "unknown",
                        raw_result.depth.width, raw_result.depth.height) if raw_result.depth is not None else None),
                frame_size=raw_result.frame_size,
            )

        # 未检出已知目标不能证明道路可通行，缺失或未知区域保持 unknown。
        best_level = "unknown"
        primary_obj: DetectedObject | None = None
        for obj in raw_result.detections:
            level = assess_object_hazard(obj)
            if _HAZARD_RANK[level] > _HAZARD_RANK[best_level]:
                best_level = level
                primary_obj = obj

        blind_road = raw_result.blind_road
        blind_road_blocked = blind_road.status == "detected" and blind_road.blocked is True
        if blind_road_blocked and _HAZARD_RANK["medium"] > _HAZARD_RANK[best_level]:
            best_level = "medium"

        candidate = self._build_speech_candidate(best_level, primary_obj, blind_road_blocked)
        speech = self._apply_cooldown(candidate, best_level) if candidate is not None else None

        summary = self._build_summary(best_level, primary_obj, blind_road_blocked)
        return VisionResult(
            hazard_level=best_level,
            hazard_summary=summary,
            status="ok",
            capabilities=raw_result.capabilities,
            model_versions=raw_result.model_versions,
            source=raw_result.source,
            detections=raw_result.detections,
            blind_road=blind_road,
            speech=speech,
            depth=raw_result.depth,
            frame_size=raw_result.frame_size,
        )

    @staticmethod
    def _build_speech_candidate(
        hazard_level: str,
        primary_obj: DetectedObject | None,
        blind_road_blocked: bool,
    ) -> SpeechCandidate | None:
        if hazard_level in ("none", "unknown"):
            return None
        priority = "urgent" if hazard_level == "high" else "normal"
        if primary_obj is not None:
            dir_text = _DIRECTION_CN.get(primary_obj.direction, "前方")
            dist_text = (
                f"，约{primary_obj.distance_meters:.1f}米"
                if primary_obj.distance_meters is not None
                else ""
            )
            prefix = "紧急注意" if hazard_level == "high" else "注意"
            return SpeechCandidate(
                code="OBSTACLE_ALERT",
                text=f"{prefix}，{dir_text}有{primary_obj.label}{dist_text}",
                priority=priority,
                dedup_key=f"obstacle:{primary_obj.label}:{primary_obj.direction}",
            )
        if blind_road_blocked:
            return SpeechCandidate(
                code="BLIND_ROAD_BLOCKED",
                text="注意，前方盲道被占用",
                priority="normal",
                dedup_key="blind_road:blocked",
            )
        return None

    def _apply_cooldown(self, candidate: SpeechCandidate, hazard_level: str) -> SpeechCandidate | None:
        now = self._clock.monotonic()
        prev = self._last_emitted.get(candidate.dedup_key)
        if prev is not None:
            prev_ts, prev_level = prev
            within_cooldown = (now - prev_ts) < self._cooldown_seconds
            upgraded = _HAZARD_RANK[hazard_level] > _HAZARD_RANK[prev_level]
            if within_cooldown and not upgraded:
                return None
        self._last_emitted[candidate.dedup_key] = (now, hazard_level)
        return candidate

    @staticmethod
    def _build_summary(
        hazard_level: str,
        primary_obj: DetectedObject | None,
        blind_road_blocked: bool,
    ) -> str:
        if primary_obj is not None:
            dir_text = _DIRECTION_CN.get(primary_obj.direction, "前方")
            return f"{dir_text}检测到 {primary_obj.label}（风险：{hazard_level}）"
        if blind_road_blocked:
            return "盲道被占用"
        return "未检出已知目标，通行状态未知"

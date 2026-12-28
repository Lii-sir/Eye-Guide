"""本地 Fake 运行时使用的最小数据对象；与 P0 网络 DTO 分开维护。"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class SessionState(str, Enum):
    """当前任务的三种状态；STOPPING 表示底层工作可能尚未结束。"""

    ACTIVE = "active"
    STOPPING = "stopping"
    STOPPED = "stopped"


@dataclass(frozen=True, slots=True)
class FrameJob:
    """绑定帧标识、请求序号和图像字节，时间字段沿用旧原型的墙钟毫秒。"""

    frame_id: str
    seq: int
    client_ts_ms: float
    image_bytes: bytes
    received_ts_ms: float
    received_elapsed_ms: float | None = None


@dataclass(frozen=True, slots=True)
class DetectedObject:
    """正向图像中的归一化检测框（左、上、右、下），distance_meters 仅在有可信测距时填写。"""

    label: str
    confidence: float
    bbox: tuple[float, float, float, float]
    direction: str
    distance_meters: float | None = None


@dataclass(frozen=True, slots=True)
class SegmentationMask:
    """仅供离线诊断的正向帧坐标掩码，不扩展实时网络合约。"""

    png: bytes
    width: int
    height: int
    roi_top: int
    area_ratio: float
    foreground_confidence: float


@dataclass(frozen=True, slots=True)
class BlindRoadRegion:
    detection_index: int
    box_overlap: float
    road_overlap: float


@dataclass(frozen=True, slots=True)
class BlindRoadAssessment:
    """盲道分割状态：未检测到或不可用时方向必须为 unknown、占用为 None。"""

    status: str = "unavailable"
    direction: str = "unknown"
    blocked: bool | None = None
    mask: SegmentationMask | None = None
    width: int | None = None
    height: int | None = None
    regions: tuple[BlindRoadRegion, ...] = ()


@dataclass(frozen=True, slots=True)
class RelativeDepthRegion:
    detection_index: int
    relative_depth: float | None


@dataclass(frozen=True, slots=True)
class RelativeDepthMap:
    """离线诊断使用的小端 float32 图内归一化值；不是米。"""

    values: bytes
    width: int
    height: int
    input_width: int | None = None
    input_height: int | None = None


@dataclass(frozen=True, slots=True)
class DepthAssessment:
    status: str = "unavailable"
    width: int | None = None
    height: int | None = None
    regions: tuple[RelativeDepthRegion, ...] = ()
    map: RelativeDepthMap | None = None


@dataclass(frozen=True, slots=True)
class SpeechCandidate:
    """服务端生成的候选语音提醒；客户端播报前仍需做本地 TTL 与静音检查。"""

    code: str
    text: str
    priority: str
    dedup_key: str


@dataclass(frozen=True, slots=True)
class RiskEvidence:
    detection_index: int
    confidence: float
    visual_level: str
    box_overlap: float | None = None
    road_overlap: float | None = None
    relative_depth: float | None = None


@dataclass(frozen=True, slots=True)
class RiskAssessment:
    status: str
    reasons: tuple[str, ...]
    evidence: tuple[RiskEvidence, ...] = ()
    primary_detection_index: int | None = None
    summary: str = ""


@dataclass(frozen=True, slots=True)
class VisionResult:
    """单帧推理与后处理的领域输出；预留能力状态、模型版本与来源字段以便端云演进。"""

    hazard_level: str
    hazard_summary: str
    status: str = "ok"
    capabilities: dict[str, bool] = field(default_factory=dict)
    model_versions: dict[str, str] = field(default_factory=dict)
    source: str = "cloud"
    detections: tuple[DetectedObject, ...] = ()
    blind_road: BlindRoadAssessment = field(default_factory=BlindRoadAssessment)
    speech: SpeechCandidate | None = None
    depth: DepthAssessment | None = None
    frame_size: tuple[int, int] | None = None
    risk: RiskAssessment | None = None
    timings: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class FrameOutput:
    """运行时产出的一帧完成结果，与具体网络协议格式解耦。"""

    job: FrameJob
    result: VisionResult
    infer_delay_ms: float
    sent_ts_ms: float


def is_stale(client_ts_ms: float, server_ts_ms: float, stale_after_ms: float = 500.0) -> bool:
    """旧原型的过期规则；不作为 P0 公网链路的时钟同步或性能保证。"""
    return max(0.0, server_ts_ms - client_ts_ms) > stale_after_ms

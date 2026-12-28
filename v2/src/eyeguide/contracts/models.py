"""2.0 协议模型与业务约束；用户/设备接口已接入新入口，其余契约分步实现。"""

from __future__ import annotations

from typing import Annotated, Literal, Union
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, RootModel, model_serializer, model_validator


ProtocolVersion = Literal["2.0"]
# 限制在常见 JSON 消费端可精确表示的整数范围，避免序号在跨端传输中失真。
SequenceNumber = Annotated[int, Field(ge=0, le=9_007_199_254_740_991, strict=True)]
ElapsedMilliseconds = Annotated[float, Field(ge=0)]
Direction = Literal["left", "center", "right", "unknown"]
ClientStopReason = Literal["user_stop", "app_background", "screen_locked", "client_error"]
SessionState = Literal["created", "active", "stopping", "ended", "interrupted"]
EndReason = Literal[
    "user_stop", "app_background", "screen_locked", "client_error", "connection_lost",
    "auth_expired", "device_revoked", "server_shutdown", "process_restart", "start_timeout",
]


class ContractModel(BaseModel):
    # 拒绝未约定字段和 NaN/Infinity；字段校验本身不等于已经实现身份与归属验证。
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_strip_whitespace=True)


class UserView(ContractModel):
    user_id: UUID
    state: Literal["active", "disabled"]


class RegisterDevice(ContractModel):
    # 安装 ID 是客户端生成的普通标识，不是设备硬件编号或访问凭证。
    installation_id: UUID
    label: str = Field(min_length=1, max_length=64)
    app_version: str = Field(min_length=1, max_length=32)
    platform: Literal["android"] = "android"


class DeviceView(ContractModel):
    # user_id 只出现在服务端响应，不能由注册请求自行指定归属。
    device_id: UUID
    user_id: UUID
    state: Literal["active", "revoked"]


class SettingsValues(ContractModel):
    speech_enabled: bool
    speech_rate: float = Field(ge=0.5, le=2.0)
    reminder_detail: Literal["normal", "detailed"]


class SettingsUpdate(ContractModel):
    # 提交客户端上次读取的版本；实际数据库比较与冲突处理在 P1 实现。
    expected_revision: int = Field(ge=0, strict=True)
    values: SettingsValues


class SettingsView(ContractModel):
    schema_version: Literal[1] = 1
    revision: int = Field(ge=0, strict=True)
    values: SettingsValues


class CreateSession(ContractModel):
    # 创建请求不接收 user_id；后续处理器必须从已验证身份确定 owner。
    device_id: UUID
    protocol_version: ProtocolVersion


class SessionSummary(ContractModel):
    frames_received: int = Field(ge=0, strict=True)
    frames_processed: int = Field(ge=0, strict=True)
    frames_dropped: int = Field(ge=0, strict=True)


class SessionView(ContractModel):
    session_id: UUID
    device_id: UUID
    state: SessionState
    started_at: AwareDatetime
    ended_at: AwareDatetime | None = None
    end_reason: EndReason | None = None
    summary: SessionSummary | None = None

    @model_validator(mode="after")
    def validate_terminal_state(self) -> SessionView:
        """终态必须提供结束时间与原因，运行中不能提前填入结束信息。"""
        terminal = self.state in ("ended", "interrupted")
        if terminal and (self.ended_at is None or self.end_reason is None):
            raise ValueError("terminal sessions require ended_at and end_reason")
        if not terminal and (self.ended_at is not None or self.end_reason is not None):
            raise ValueError("running sessions cannot have terminal fields")
        if self.ended_at is not None and self.ended_at < self.started_at:
            raise ValueError("ended_at precedes started_at")
        return self


class SessionPage(ContractModel):
    items: list[SessionView] = Field(max_length=100)
    next_cursor: str | None = Field(default=None, max_length=256)


class StopSession(ContractModel):
    reason: ClientStopReason


ErrorCode = Literal[
    "AUTH_REQUIRED", "AUTH_EXPIRED", "FORBIDDEN", "DEVICE_REVOKED", "NOT_FOUND",
    "SESSION_CLOSED", "CONNECTION_CONFLICT", "UNSUPPORTED_VERSION", "BAD_MESSAGE",
    "BAD_FRAME", "FRAME_TOO_LARGE", "BUSY", "REVISION_CONFLICT", "IDEMPOTENCY_CONFLICT", "MODEL_UNAVAILABLE",
    "INTERNAL_ERROR", "MAP_UNAVAILABLE", "LOCATION_UNAVAILABLE", "ROUTE_EXPIRED",
]


class ApiError(ContractModel):
    code: ErrorCode
    message: str = Field(min_length=1, max_length=256)
    retryable: bool
    request_id: UUID


class ErrorResponse(ContractModel):
    error: ApiError


class MessageEnvelope(ContractModel):
    # 标识用于匹配当前流；服务端仍须验证它们与握手路径及所属用户一致。
    protocol_version: ProtocolVersion
    session_id: UUID
    connection_id: UUID
    seq: SequenceNumber


class FrameMessage(MessageEnvelope):
    type: Literal["sensor.frame"]
    frame_id: UUID
    # Android 本机单调时钟的采集毫秒数，服务端原样回传，不与服务器墙钟相减。
    captured_elapsed_ms: ElapsedMilliseconds
    width: int = Field(gt=0, le=8192, strict=True)
    height: int = Field(gt=0, le=8192, strict=True)
    image_jpeg_b64: str = Field(min_length=4, max_length=4_000_000)


class PingMessage(MessageEnvelope):
    type: Literal["ping"]
    nonce: UUID


class StopMessage(MessageEnvelope):
    type: Literal["session.stop"]
    reason: ClientStopReason


class SessionLimits(ContractModel):
    # 限制由服务端下发；字段取值边界不是已经测出的性能或部署容量保证。
    max_frame_bytes: int = Field(gt=0, le=3_000_000, strict=True)
    max_width: int = Field(gt=0, le=8192, strict=True)
    max_height: int = Field(gt=0, le=8192, strict=True)
    max_pixels: int = Field(gt=0, strict=True)
    upload_fps_limit: float = Field(gt=0, le=60)
    result_ttl_ms: float = Field(gt=0, le=60_000)
    heartbeat_interval_ms: float = Field(gt=0, le=60_000)
    idle_timeout_ms: float = Field(gt=0, le=300_000)

    @model_validator(mode="after")
    def validate_heartbeat(self) -> SessionLimits:
        """租约至少覆盖一次心跳间隔，避免正常客户端尚未发心跳就被判超时。"""
        if self.idle_timeout_ms <= self.heartbeat_interval_ms:
            raise ValueError("idle timeout must exceed heartbeat interval")
        return self


class Capabilities(ContractModel):
    backend: Literal["fake", "real"]
    obstacles: bool
    depth: bool
    blind_road: bool


class ReadyMessage(MessageEnvelope):
    type: Literal["session.ready"]
    seq: Literal[0] = 0
    limits: SessionLimits
    capabilities: Capabilities


class FrameAccepted(MessageEnvelope):
    # accepted 仅确认接收；等待帧仍可能被新帧覆盖，不保证一定产生 result。
    type: Literal["frame.accepted"]
    frame_id: UUID
    replaced_frame_id: UUID | None = None


class FrameDropped(MessageEnvelope):
    type: Literal["frame.dropped"]
    frame_id: UUID
    reason: Literal["replaced_by_newer_frame", "expired_in_queue", "session_stopped"]
    replacement_frame_id: UUID | None = None

    @model_validator(mode="after")
    def validate_replacement(self) -> FrameDropped:
        """只有被新帧覆盖时才携带替代帧 ID，其他丢弃原因不得冒用此字段。"""
        if (self.reason == "replaced_by_newer_frame") != (self.replacement_frame_id is not None):
            raise ValueError("replacement id must match the drop reason")
        return self


NormalizedCoordinate = Annotated[float, Field(ge=0, le=1)]


class Detection(ContractModel):
    # bbox 为正向图像中的归一化坐标，顺序是左、上、右、下，不是屏幕像素。
    label: str = Field(min_length=1, max_length=64)
    confidence: float = Field(ge=0, le=1)
    bbox: tuple[NormalizedCoordinate, NormalizedCoordinate, NormalizedCoordinate, NormalizedCoordinate]
    distance_meters: float | None = Field(default=None, gt=0)
    direction: Direction

    @model_validator(mode="after")
    def validate_bbox(self) -> Detection:
        left, top, right, bottom = self.bbox
        if left >= right or top >= bottom:
            raise ValueError("bbox must have positive area")
        return self


class BlindRoad(ContractModel):
    # 同时写入导出的 Schema，使非 Python 客户端也能校验“未知不等于未占用”。
    model_config = ConfigDict(json_schema_extra={
        "if": {"properties": {"status": {"enum": ["not_detected", "unavailable"]}}},
        "then": {"properties": {"direction": {"const": "unknown"}, "blocked": {"type": "null"}}},
    })

    status: Literal["detected", "not_detected", "unavailable"]
    direction: Direction
    blocked: bool | None

    @model_validator(mode="after")
    def validate_unavailable(self) -> BlindRoad:
        if self.status != "detected" and (self.direction != "unknown" or self.blocked is not None):
            raise ValueError("a missing blind road has no direction or occupancy estimate")
        return self


class SpeechDirective(ContractModel):
    # 只是候选提醒；手机播放前还要检查当前会话、结果年龄、静音和去重状态。
    code: str = Field(min_length=1, max_length=64)
    text: str = Field(min_length=1, max_length=256)
    priority: Literal["normal", "urgent"]
    dedup_key: str = Field(min_length=1, max_length=128)


class RelativeDepthRegion(ContractModel):
    detection_index: int = Field(ge=0, le=99)
    relative_depth: float | None = Field(default=None, ge=0, le=1)


class DepthObservation(ContractModel):
    """仅在同一帧内比较；近为小值，不是米，也不能跨帧当作同一刻度。"""

    model_config = ConfigDict(json_schema_extra={
        "if": {"properties": {"status": {"const": "ok"}}},
        "then": {"required": ["width", "height"], "properties": {"width": {"type": "integer"}, "height": {"type": "integer"}}},
        "else": {"properties": {"regions": {"maxItems": 0}}},
    })

    status: Literal["ok", "unknown", "unavailable"]
    representation: Literal["relative"] = "relative"
    normalization: Literal["per_frame_minmax"] = "per_frame_minmax"
    nearer_is_lower: Literal[True] = True
    metric_validated: Literal[False] = False
    width: int | None = Field(default=None, gt=0, le=1920)
    height: int | None = Field(default=None, gt=0, le=1080)
    regions: list[RelativeDepthRegion] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def validate_relative(self):
        if self.status == "ok" and (self.width is None or self.height is None):
            raise ValueError("valid depth needs frame dimensions")
        if self.status != "ok" and self.regions:
            raise ValueError("unknown depth cannot report region values")
        if len({region.detection_index for region in self.regions}) != len(self.regions):
            raise ValueError("depth region indices must be unique")
        return self


class RiskEvidence(ContractModel):
    detection_index: int = Field(ge=0, le=99)
    confidence: float = Field(ge=0, le=1)
    visual_level: Literal["low", "medium", "high", "unknown"]
    box_overlap: float | None = Field(default=None, ge=0, le=1)
    road_overlap: float | None = Field(default=None, ge=0, le=1)
    relative_depth: float | None = Field(default=None, ge=0, le=1)


class RiskAssessment(ContractModel):
    """观测风险而非通行许可；未知、冲突和过期不能携带场景提示。"""

    model_config = ConfigDict(json_schema_extra={
        "if": {"properties": {"status": {"const": "observed"}}},
        "then": {"properties": {"primary_detection_index": {"type": "integer"}, "evidence": {"minItems": 1}}},
        "else": {"properties": {"primary_detection_index": {"type": "null"}, "evidence": {"maxItems": 0}}},
    })
    status: Literal["observed", "unknown", "unavailable", "conflict", "expired"]
    summary: str = Field(min_length=1, max_length=256)
    reasons: list[Annotated[str, Field(min_length=1, max_length=64)]] = Field(min_length=1, max_length=16)
    evidence: list[RiskEvidence] = Field(default_factory=list, max_length=100)
    primary_detection_index: int | None = Field(default=None, ge=0, le=99)

    @model_validator(mode="after")
    def validate_evidence(self):
        indices = {item.detection_index for item in self.evidence}
        if len(indices) != len(self.evidence):
            raise ValueError("risk evidence indices must be unique")
        if self.status == "observed" and self.primary_detection_index not in indices:
            raise ValueError("observed risk needs a primary evidence item")
        if self.status != "observed" and (self.evidence or self.primary_detection_index is not None):
            raise ValueError("unknown risk cannot select a target")
        return self


class FrameResult(MessageEnvelope):
    # 关键规则既写入 JSON Schema，也由下面的 Python 校验器保证，便于两端一致验证。
    model_config = ConfigDict(json_schema_extra={
        "allOf": [
            {
                "if": {"properties": {"status": {"enum": ["expired", "unavailable"]}}},
                "then": {"properties": {"speech": {"type": "null"}}},
            },
            {
                "if": {"properties": {"status": {"const": "unavailable"}}},
                "then": {"properties": {"hazard_level": {"const": "unknown"}}},
            },
            {
                "if": {"properties": {"status": {"enum": ["expired", "unavailable"]}}},
                "then": {"properties": {"depth": {"anyOf": [
                    {"type": "null"},
                    {"type": "object", "properties": {"status": {"enum": ["unknown", "unavailable"]}}},
                ]}, "risk": {"anyOf": [
                    {"type": "null"},
                    {"type": "object", "properties": {"status": {"enum": ["unknown", "unavailable", "conflict", "expired"]}}},
                ]}}},
            },
            {
                "if": {"required": ["risk"], "properties": {"risk": {"type": "object", "required": ["status"],
                       "properties": {"status": {"enum": ["unknown", "unavailable", "conflict", "expired"]}}}}},
                "then": {"properties": {"hazard_level": {"const": "unknown"}, "speech": {"type": "null"}}},
            },
            {
                "if": {"required": ["risk"], "properties": {"risk": {"type": "object", "required": ["status"],
                       "properties": {"status": {"const": "observed"}}}}},
                "then": {"required": ["depth"], "properties": {
                    "depth": {"type": "object", "properties": {"status": {"const": "ok"}}},
                    "blind_road": {"properties": {"status": {"enum": ["detected", "not_detected"]}, "blocked": {"type": "null"}}},
                    "hazard_level": {"enum": ["low", "medium", "high"]},
                }},
            },
        ],
    })

    type: Literal["frame.result"]
    frame_id: UUID
    captured_elapsed_ms: ElapsedMilliseconds
    status: Literal["ok", "expired", "unavailable"]
    server_processing_ms: ElapsedMilliseconds
    hazard_level: Literal["unknown", "none", "low", "medium", "high"]
    detections: list[Detection] = Field(max_length=100)
    blind_road: BlindRoad
    speech: SpeechDirective | None = None
    depth: DepthObservation | None = None
    risk: RiskAssessment | None = None

    @model_serializer(mode="wrap")
    def serialize_optional_depth(self, handler):
        data = handler(self)
        # 未启用深度时保持既有 YOLO/盲道 JSON，不添加新的空字段。
        if self.depth is None:
            data.pop("depth", None)
        if self.risk is None:
            data.pop("risk", None)
        return data

    @model_validator(mode="after")
    def validate_speech(self) -> FrameResult:
        """阻止无效结果请求播报，并防止把分析不可用写成已评估的风险结论。"""
        if self.status != "ok" and self.speech is not None:
            raise ValueError("invalid or expired results cannot request speech")
        if self.status == "unavailable" and self.hazard_level != "unknown":
            raise ValueError("unavailable analysis cannot claim a hazard assessment")
        if self.depth is not None:
            if self.status != "ok" and self.depth.status == "ok":
                raise ValueError("expired or unavailable frame cannot report valid depth")
            if any(region.detection_index >= len(self.detections) for region in self.depth.regions):
                raise ValueError("relative depth must refer to a detection in this frame")
        if self.risk is not None:
            if self.risk.status != "observed" and (self.hazard_level != "unknown" or self.speech is not None):
                raise ValueError("unknown risk cannot claim a scene assessment or speech")
            if self.status != "ok" and self.risk.status == "observed":
                raise ValueError("invalid frame cannot carry observed risk")
            if self.risk.status == "observed" and (self.depth is None or self.depth.status != "ok"
                    or self.blind_road.status == "unavailable" or self.blind_road.blocked is not None
                    or self.hazard_level not in ("low", "medium", "high")):
                raise ValueError("observed fusion needs consistent observations without occupancy claims")
            if any(item.detection_index >= len(self.detections) for item in self.risk.evidence):
                raise ValueError("risk evidence must refer to this frame")
        return self


class PongMessage(MessageEnvelope):
    type: Literal["pong"]
    nonce: UUID
    server_time: AwareDatetime


class StoppedMessage(MessageEnvelope):
    type: Literal["session.stopped"]
    state: Literal["stopping", "ended"]


class ErrorMessage(MessageEnvelope):
    type: Literal["error"]
    error: ApiError


class ClientMessage(RootModel[Annotated[
    Union[FrameMessage, PingMessage, StopMessage], Field(discriminator="type")
]]):
    # 根据 type 选择消息模型；这是解析规则，不是 WebSocket 业务分发器。
    pass


class ServerMessage(RootModel[Annotated[
    Union[ReadyMessage, FrameAccepted, FrameDropped, FrameResult, PongMessage, StoppedMessage, ErrorMessage],
    Field(discriminator="type"),
]]):
    pass

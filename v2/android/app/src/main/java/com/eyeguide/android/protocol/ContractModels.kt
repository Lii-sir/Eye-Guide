package com.eyeguide.android.protocol

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/**
 * 严格对齐后端 v2/src/eyeguide/contracts/models.py 的 2.0 协议 DTO。
 */
@Serializable
data class RegisterDeviceRequest(
    @SerialName("installation_id") val installationId: String,
    val label: String,
    @SerialName("app_version") val appVersion: String,
    val platform: String = "android",
)

@Serializable
data class DeviceView(
    @SerialName("device_id") val deviceId: String,
    @SerialName("user_id") val userId: String,
    val state: String,
)

@Serializable
data class CreateSessionRequest(
    @SerialName("device_id") val deviceId: String,
    @SerialName("protocol_version") val protocolVersion: String = "2.0",
)

@Serializable
data class StopSessionRequest(
    val reason: String,
)

@Serializable
data class SessionSummary(
    @SerialName("frames_received") val framesReceived: Int,
    @SerialName("frames_processed") val framesProcessed: Int,
    @SerialName("frames_dropped") val framesDropped: Int,
)

@Serializable
data class SessionView(
    @SerialName("session_id") val sessionId: String,
    @SerialName("device_id") val deviceId: String,
    val state: String,
    @SerialName("started_at") val startedAt: String,
    @SerialName("ended_at") val endedAt: String? = null,
    @SerialName("end_reason") val endReason: String? = null,
    val summary: SessionSummary? = null,
)

@Serializable
data class SettingsValues(
    @SerialName("speech_enabled") val speechEnabled: Boolean = true,
    @SerialName("speech_rate") val speechRate: Float = 1.0f,
    @SerialName("reminder_detail") val reminderDetail: String = "normal",
)

@Serializable
data class SettingsView(
    @SerialName("schema_version") val schemaVersion: Int = 1,
    val revision: Int = 0,
    val values: SettingsValues = SettingsValues(),
)

@Serializable
data class SettingsUpdateRequest(
    @SerialName("expected_revision") val expectedRevision: Int,
    val values: SettingsValues,
)

@Serializable
data class ApiError(
    val code: String,
    val message: String,
    val retryable: Boolean,
    @SerialName("request_id") val requestId: String,
)

@Serializable
data class ErrorResponse(
    val error: ApiError,
)

@Serializable
data class SessionLimits(
    @SerialName("max_frame_bytes") val maxFrameBytes: Int,
    @SerialName("max_width") val maxWidth: Int,
    @SerialName("max_height") val maxHeight: Int,
    @SerialName("max_pixels") val maxPixels: Int,
    @SerialName("upload_fps_limit") val uploadFpsLimit: Double,
    @SerialName("result_ttl_ms") val resultTtlMs: Double,
    @SerialName("heartbeat_interval_ms") val heartbeatIntervalMs: Double,
    @SerialName("idle_timeout_ms") val idleTimeoutMs: Double,
)

@Serializable
data class Capabilities(
    val backend: String,
    val obstacles: Boolean,
    val depth: Boolean,
    @SerialName("blind_road") val blindRoad: Boolean,
)

@Serializable
data class Detection(
    val label: String,
    val confidence: Double,
    val bbox: List<Double>,
    @SerialName("distance_meters") val distanceMeters: Double? = null,
    val direction: String,
)

@Serializable
data class BlindRoad(
    val status: String,
    val direction: String,
    val blocked: Boolean? = null,
)

@Serializable
data class SpeechDirective(
    val code: String,
    val text: String,
    val priority: String,
    @SerialName("dedup_key") val dedupKey: String,
)

// --- 客户端上行 WebSocket 消息 ---

@Serializable
data class FrameMessage(
    val type: String = "sensor.frame",
    @SerialName("protocol_version") val protocolVersion: String = "2.0",
    @SerialName("session_id") val sessionId: String,
    @SerialName("connection_id") val connectionId: String,
    val seq: Long,
    @SerialName("frame_id") val frameId: String,
    @SerialName("captured_elapsed_ms") val capturedElapsedMs: Double,
    val width: Int,
    val height: Int,
    @SerialName("image_jpeg_b64") val imageJpegB64: String,
)

@Serializable
data class PingMessage(
    val type: String = "ping",
    @SerialName("protocol_version") val protocolVersion: String = "2.0",
    @SerialName("session_id") val sessionId: String,
    @SerialName("connection_id") val connectionId: String,
    val seq: Long,
    val nonce: String,
)

@Serializable
data class StopMessage(
    val type: String = "session.stop",
    @SerialName("protocol_version") val protocolVersion: String = "2.0",
    @SerialName("session_id") val sessionId: String,
    @SerialName("connection_id") val connectionId: String,
    val seq: Long,
    val reason: String,
)

// --- 服务端下行 WebSocket 消息 ---

@Serializable
data class ReadyMessage(
    val type: String,
    @SerialName("protocol_version") val protocolVersion: String,
    @SerialName("session_id") val sessionId: String,
    @SerialName("connection_id") val connectionId: String,
    val seq: Long,
    val limits: SessionLimits,
    val capabilities: Capabilities,
)

@Serializable
data class FrameResultMessage(
    val type: String,
    @SerialName("protocol_version") val protocolVersion: String,
    @SerialName("session_id") val sessionId: String,
    @SerialName("connection_id") val connectionId: String,
    val seq: Long,
    @SerialName("frame_id") val frameId: String,
    @SerialName("captured_elapsed_ms") val capturedElapsedMs: Double,
    val status: String,
    @SerialName("server_processing_ms") val serverProcessingMs: Double,
    @SerialName("hazard_level") val hazardLevel: String,
    val detections: List<Detection> = emptyList(),
    @SerialName("blind_road") val blindRoad: BlindRoad,
    val speech: SpeechDirective? = null,
    val depth: DepthObservation? = null,
    val risk: RiskAssessment? = null,
)

@Serializable
data class RiskEvidence(
    @SerialName("detection_index") val detectionIndex: Int,
    val confidence: Double,
    @SerialName("visual_level") val visualLevel: String,
    @SerialName("box_overlap") val boxOverlap: Double? = null,
    @SerialName("road_overlap") val roadOverlap: Double? = null,
    @SerialName("relative_depth") val relativeDepth: Double? = null,
)

@Serializable
data class RiskAssessment(
    val status: String,
    val summary: String,
    val reasons: List<String>,
    val evidence: List<RiskEvidence> = emptyList(),
    @SerialName("primary_detection_index") val primaryDetectionIndex: Int? = null,
)

// 相对值仅供同帧比较，不替代 distance_meters，不参与现有语音/风险阈值。
@Serializable
data class RelativeDepthRegion(
    @SerialName("detection_index") val detectionIndex: Int,
    @SerialName("relative_depth") val relativeDepth: Double? = null,
)

@Serializable
data class DepthObservation(
    val status: String,
    val representation: String = "relative",
    val normalization: String = "per_frame_minmax",
    @SerialName("nearer_is_lower") val nearerIsLower: Boolean = true,
    @SerialName("metric_validated") val metricValidated: Boolean = false,
    val width: Int? = null,
    val height: Int? = null,
    val regions: List<RelativeDepthRegion> = emptyList(),
)

@Serializable
data class ErrorMessage(
    val type: String,
    @SerialName("protocol_version") val protocolVersion: String,
    @SerialName("session_id") val sessionId: String,
    @SerialName("connection_id") val connectionId: String,
    val seq: Long,
    val error: ApiError,
)

@Serializable
data class PongMessage(
    val type: String,
    @SerialName("protocol_version") val protocolVersion: String,
    @SerialName("session_id") val sessionId: String,
    @SerialName("connection_id") val connectionId: String,
    val seq: Long,
    val nonce: String,
    @SerialName("server_time") val serverTime: String,
)

@Serializable
data class StoppedMessage(
    val type: String,
    @SerialName("protocol_version") val protocolVersion: String,
    @SerialName("session_id") val sessionId: String,
    @SerialName("connection_id") val connectionId: String,
    val seq: Long,
    val state: String,
)

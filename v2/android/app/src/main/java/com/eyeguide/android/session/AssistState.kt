package com.eyeguide.android.session

import com.eyeguide.android.protocol.BlindRoad
import com.eyeguide.android.protocol.Capabilities
import com.eyeguide.android.protocol.Detection
import com.eyeguide.android.protocol.SessionLimits

/**
 * 正交状态维度（参考 docs/architecture-analysis-2026-10-31.md）：
 * 将辅助生命周期、云端连接状态、能力状态和静音偏好拆开，避免状态爆炸。
 */
enum class AssistLifecycle {
    SIGNED_OUT,
    READY,
    STARTING,
    RUNNING,
    STOPPED,
    ERROR,
}

enum class CloudConnectionState {
    OFFLINE,
    CONNECTING,
    ONLINE,
    RECONNECTING,
}

data class AssistUiState(
    val lifecycle: AssistLifecycle = AssistLifecycle.SIGNED_OUT,
    val cloudConnection: CloudConnectionState = CloudConnectionState.OFFLINE,
    val capabilities: Capabilities? = null,
    val limits: SessionLimits? = null,
    val isMuted: Boolean = false,
    val speechRate: Float = 1.0f,
    val activeSessionId: String? = null,
    val activeConnectionId: String? = null,
    val lastHazardLevel: String = "unknown",
    val riskSummary: String? = null,
    val lastDetections: List<Detection> = emptyList(),
    val lastBlindRoad: BlindRoad? = null,
    val lastProcessingMs: Double? = null,
    val lastStatusText: String = "未登录",
    val lastErrorMessage: String? = null,
    val framesSent: Long = 0L,
    val framesReceivedResults: Long = 0L,
    val framesExpiredDropped: Long = 0L,
) {
    /** 仅在准备中或运行中（含有限重连窗口）保持屏幕常亮。 */
    val shouldKeepScreenOn: Boolean
        get() = lifecycle == AssistLifecycle.STARTING || lifecycle == AssistLifecycle.RUNNING

    /** 仅在运行中且云端在线拿到 ready 后允许上传画面。 */
    val shouldCaptureAndUpload: Boolean
        get() = lifecycle == AssistLifecycle.RUNNING && cloudConnection == CloudConnectionState.ONLINE
}

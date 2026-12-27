package com.eyeguide.android.session

import android.os.Build
import android.os.SystemClock
import androidx.lifecycle.LifecycleOwner
import com.eyeguide.android.BuildConfig
import com.eyeguide.android.capture.CameraFrameCapturer
import com.eyeguide.android.network.EyeGuideApiClient
import com.eyeguide.android.network.StreamCallbacks
import com.eyeguide.android.protocol.ErrorMessage
import com.eyeguide.android.protocol.FrameMessage
import com.eyeguide.android.protocol.FrameResultMessage
import com.eyeguide.android.protocol.PingMessage
import com.eyeguide.android.protocol.ReadyMessage
import com.eyeguide.android.protocol.RegisterDeviceRequest
import com.eyeguide.android.protocol.StopMessage
import com.eyeguide.android.speech.AlertDecider
import com.eyeguide.android.speech.AndroidTtsSpeaker
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import okhttp3.WebSocket
import java.util.UUID
import java.util.concurrent.atomic.AtomicLong

/**
 * 核心会话控制器：协调设备注册、2.0 会话建连、心跳、采集、提醒决策与后台/锁屏停止。
 */
class AssistSessionController(
    private val apiClient: EyeGuideApiClient,
    private val capturer: CameraFrameCapturer,
    private val speaker: AndroidTtsSpeaker,
    private val installationIdProvider: () -> String,
    private val alertDecider: AlertDecider = AlertDecider(),
) {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private val _state = MutableStateFlow(AssistUiState())
    val state: StateFlow<AssistUiState> = _state.asStateFlow()

    private val operationSeq = AtomicLong(0L)
    private val messageSeq = AtomicLong(0L)
    // 心跳与摄像头位于不同线程：序号分配和入发送队列必须保持同一个顺序。
    private val messageSendLock = Any()

    private var registeredDeviceId: String? = null
    private var pendingCreationKey: String? = null
    private var activeWebSocket: WebSocket? = null
    private var heartbeatJob: Job? = null
    private var reconnectJob: Job? = null
    private var currentLifecycleOwner: LifecycleOwner? = null

    fun markSignedIn() {
        _state.update {
            it.copy(
                lifecycle = AssistLifecycle.READY,
                lastStatusText = "已就绪，点击开始辅助",
                lastErrorMessage = null,
            )
        }
    }

    fun toggleMute() {
        val nextMuted = !_state.value.isMuted
        if (nextMuted) {
            speaker.stop()
        }
        _state.update { it.copy(isMuted = nextMuted) }
    }

    fun startAssist(lifecycleOwner: LifecycleOwner) {
        val current = _state.value.lifecycle
        if (current == AssistLifecycle.STARTING || current == AssistLifecycle.RUNNING) return

        currentLifecycleOwner = lifecycleOwner
        val token = operationSeq.incrementAndGet()
        pendingCreationKey = UUID.randomUUID().toString()
        reconnectJob?.cancel()
        _state.update {
            it.copy(
                lifecycle = AssistLifecycle.STARTING,
                cloudConnection = CloudConnectionState.CONNECTING,
                lastStatusText = "正在连接辅助服务…",
                lastErrorMessage = null,
            )
        }
        scope.launch {
            connectFlow(token, lifecycleOwner, attempt = 0)
        }
    }

    fun stopAssist(reason: String = "user_stop") {
        // 递增操作代次，确保任何尚未完成的建连/重连回调被立即丢弃。
        operationSeq.incrementAndGet()
        pendingCreationKey = null
        reconnectJob?.cancel()
        heartbeatJob?.cancel()
        capturer.stop()
        speaker.stop()
        alertDecider.resetSession(null, null)

        val ws = activeWebSocket
        activeWebSocket = null
        val sessionId = _state.value.activeSessionId
        val connectionId = _state.value.activeConnectionId

        if (ws != null && sessionId != null && connectionId != null) {
            runCatching {
                synchronized(messageSendLock) {
                    apiClient.sendStop(
                        ws,
                        StopMessage(
                            sessionId = sessionId,
                            connectionId = connectionId,
                            seq = messageSeq.incrementAndGet(),
                            reason = reason,
                        ),
                    )
                }
            }
            ws.close(1000, reason)
        }
        if (sessionId != null) {
            scope.launch(Dispatchers.IO) {
                runCatching { apiClient.stopSession(sessionId, reason) }
            }
        }

        _state.update {
            it.copy(
                lifecycle = AssistLifecycle.STOPPED,
                cloudConnection = CloudConnectionState.OFFLINE,
                activeSessionId = null,
                activeConnectionId = null,
                lastStatusText = when (reason) {
                    "app_background" -> "已切到后台，辅助已停止"
                    "screen_locked" -> "屏幕已锁定，辅助已停止"
                    else -> "辅助已停止，可重新开始"
                },
            )
        }
    }

    private suspend fun connectFlow(token: Long, lifecycleOwner: LifecycleOwner, attempt: Int) {
        try {
            val deviceId = registeredDeviceId ?: apiClient.registerDevice(
                RegisterDeviceRequest(
                    installationId = installationIdProvider(),
                    label = "${Build.MANUFACTURER} ${Build.MODEL}".take(64),
                    appVersion = BuildConfig.VERSION_NAME,
                )
            ).deviceId.also { registeredDeviceId = it }

            if (operationSeq.get() != token) return

            runCatching { apiClient.getSettings() }.onSuccess { settings ->
                speaker.setRate(settings.values.speechRate)
                _state.update {
                    it.copy(
                        isMuted = !settings.values.speechEnabled,
                        speechRate = settings.values.speechRate,
                    )
                }
            }

            if (operationSeq.get() != token) return
            // 创建响应丢失时保留键重试；已建立会话后的重新建连才使用新键。
            val creationKey = pendingCreationKey ?: UUID.randomUUID().toString().also { pendingCreationKey = it }
            val session = apiClient.createSession(deviceId, creationKey)
            if (operationSeq.get() != token) {
                runCatching { apiClient.stopSession(session.sessionId, "user_stop") }
                return
            }

            pendingCreationKey = null
            synchronized(messageSendLock) { messageSeq.set(0L) }
            activeWebSocket = apiClient.openSessionStream(
                sessionId = session.sessionId,
                callbacks = object : StreamCallbacks {
                    override fun onReady(message: ReadyMessage) {
                        if (operationSeq.get() != token) return
                        alertDecider.resetSession(message.sessionId, message.connectionId)
                        _state.update {
                            it.copy(
                                lifecycle = AssistLifecycle.RUNNING,
                                cloudConnection = CloudConnectionState.ONLINE,
                                capabilities = message.capabilities,
                                limits = message.limits,
                                activeSessionId = message.sessionId,
                                activeConnectionId = message.connectionId,
                                lastStatusText = "辅助运行中（后端：${message.capabilities.backend}）",
                                lastErrorMessage = null,
                            )
                        }
                        startHeartbeat(token, message)
                        startCapture(token, lifecycleOwner, message)
                    }

                    override fun onFrameResult(message: FrameResultMessage) {
                        if (operationSeq.get() != token) return
                        val current = _state.value
                        val ttlMs = current.limits?.resultTtlMs ?: 500.0
                        val decision = alertDecider.evaluate(
                            result = message,
                            nowElapsedMs = SystemClock.elapsedRealtime(),
                            resultTtlMs = ttlMs,
                            isMuted = current.isMuted,
                        )
                        _state.update {
                            it.copy(
                                lastHazardLevel = message.hazardLevel,
                                framesReceivedResults = it.framesReceivedResults + 1,
                                framesExpiredDropped = it.framesExpiredDropped +
                                    if (decision.dropReason == "expired_ttl") 1 else 0,
                            )
                        }
                        if (decision.shouldSpeak && decision.text != null) {
                            speaker.speak(decision.text, decision.interruptCurrent)
                        }
                    }

                    override fun onServerError(message: ErrorMessage) {
                        if (operationSeq.get() != token) return
                        _state.update {
                            it.copy(lastErrorMessage = "${message.error.code}: ${message.error.message}")
                        }
                    }

                    override fun onClosed(reason: String) {
                        if (operationSeq.get() != token) return
                        scheduleReconnect(token, lifecycleOwner, attempt, reason)
                    }

                    override fun onFailure(throwable: Throwable) {
                        if (operationSeq.get() != token) return
                        scheduleReconnect(token, lifecycleOwner, attempt, throwable.message ?: "连接中断")
                    }
                },
            )
        } catch (err: Throwable) {
            if (operationSeq.get() != token) return
            scheduleReconnect(token, lifecycleOwner, attempt, err.message ?: "无法连接服务")
        }
    }

    private fun startHeartbeat(token: Long, ready: ReadyMessage) {
        heartbeatJob?.cancel()
        val intervalMs = ready.limits.heartbeatIntervalMs.toLong().coerceAtLeast(1_000L)
        heartbeatJob = scope.launch(Dispatchers.IO) {
            while (isActive && operationSeq.get() == token) {
                delay(intervalMs)
                val ws = activeWebSocket ?: break
                synchronized(messageSendLock) {
                    if (operationSeq.get() == token) {
                        apiClient.sendPing(
                            ws,
                            PingMessage(
                                sessionId = ready.sessionId,
                                connectionId = ready.connectionId,
                                seq = messageSeq.incrementAndGet(),
                                nonce = UUID.randomUUID().toString(),
                            ),
                        )
                    }
                }
            }
        }
    }

    private fun startCapture(token: Long, lifecycleOwner: LifecycleOwner, ready: ReadyMessage) {
        capturer.start(
            lifecycleOwner = lifecycleOwner,
            uploadFpsLimit = ready.limits.uploadFpsLimit,
            onFrame = { frame ->
                if (operationSeq.get() != token) return@start
                val ws = activeWebSocket ?: return@start
                val sent = synchronized(messageSendLock) {
                    if (operationSeq.get() != token) return@start
                    apiClient.sendFrame(
                        ws,
                        FrameMessage(
                            sessionId = ready.sessionId,
                            connectionId = ready.connectionId,
                            seq = messageSeq.incrementAndGet(),
                            frameId = UUID.randomUUID().toString(),
                            capturedElapsedMs = frame.capturedElapsedMs,
                            width = frame.width,
                            height = frame.height,
                            imageJpegB64 = frame.jpegBase64,
                        ),
                    )
                }
                if (sent) {
                    _state.update { it.copy(framesSent = it.framesSent + 1) }
                }
            },
            onError = { err ->
                if (operationSeq.get() != token) return@start
                stopAssist("client_error")
                _state.update {
                    it.copy(
                        lifecycle = AssistLifecycle.ERROR,
                        lastStatusText = "摄像头初始化失败",
                        lastErrorMessage = err.message,
                    )
                }
            },
        )
    }

    private fun scheduleReconnect(
        token: Long,
        lifecycleOwner: LifecycleOwner,
        attempt: Int,
        reason: String,
    ) {
        heartbeatJob?.cancel()
        capturer.stop()
        activeWebSocket = null
        alertDecider.resetSession(null, null)

        val maxAttempts = 3
        if (attempt >= maxAttempts) {
            _state.update {
                it.copy(
                    lifecycle = AssistLifecycle.ERROR,
                    cloudConnection = CloudConnectionState.OFFLINE,
                    activeSessionId = null,
                    activeConnectionId = null,
                    lastStatusText = "连接中断，请检查网络后重试",
                    lastErrorMessage = reason,
                )
            }
            speaker.speak("实时分析不可用，连接已断开", interrupt = true)
            return
        }

        val backoffMs = (1_000L shl attempt).coerceAtMost(8_000L)
        _state.update {
            it.copy(
                cloudConnection = CloudConnectionState.RECONNECTING,
                activeSessionId = null,
                activeConnectionId = null,
                lastStatusText = "网络波动，正在重连（第 ${attempt + 1}/$maxAttempts 次）…",
                lastErrorMessage = reason,
            )
        }
        reconnectJob?.cancel()
        reconnectJob = scope.launch {
            delay(backoffMs)
            if (operationSeq.get() == token) {
                connectFlow(token, lifecycleOwner, attempt + 1)
            }
        }
    }

    fun release() {
        stopAssist("user_stop")
        capturer.release()
        speaker.release()
        scope.cancel()
    }
}

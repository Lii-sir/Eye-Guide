package com.eyeguide.android.session

import android.os.Build
import android.os.SystemClock
import androidx.lifecycle.LifecycleOwner
import androidx.lifecycle.Lifecycle
import com.eyeguide.android.BuildConfig
import com.eyeguide.android.capture.FrameCapturer
import com.eyeguide.android.network.ApiFailure
import com.eyeguide.android.network.AssistApi
import com.eyeguide.android.network.StreamCallbacks
import com.eyeguide.android.protocol.*
import com.eyeguide.android.speech.AlertDecider
import com.eyeguide.android.speech.AssistSpeaker
import com.eyeguide.android.speech.FrameSpeechContext
import com.eyeguide.android.speech.SpeechDiagnostics
import com.eyeguide.android.speech.SpeechSample
import com.eyeguide.android.speech.SpeechEvent
import com.eyeguide.android.speech.SpeechSource
import com.eyeguide.android.speech.SpeechDrop
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import okhttp3.WebSocket
import java.util.UUID

/**
 * UI 操作在主线程调用，网络和摄像头回调也统一回到该线程。
 * 每次连接失败即推进代次；旧回调不能参与下一条连接的状态、采集或播报。
 */
class AssistSessionController(
    private val apiClient: AssistApi,
    private val capturer: FrameCapturer,
    private val speaker: AssistSpeaker,
    private val installationIdProvider: () -> String,
    private val alertDecider: AlertDecider = AlertDecider(),
    dispatcher: CoroutineDispatcher = Dispatchers.Main.immediate,
    private val nowElapsedMs: () -> Long = { SystemClock.elapsedRealtime() },
    private val speechDiagnostics: SpeechDiagnostics? = null,
) {
    private val scope = CoroutineScope(SupervisorJob() + dispatcher)
    private val _state = MutableStateFlow(AssistUiState())
    val state: StateFlow<AssistUiState> = _state.asStateFlow()
    @Volatile private var generation = 0L
    @Volatile private var wantsAssist = false
    @Volatile private var released = false
    private val sentFrameTimes = linkedMapOf<String, Double>() // 主线程独占，最多16个待回传帧。
    private var messageSeq = 0L
    private var lastResultSeq = 0L
    private var reconnectAttempts = 0
    private var registeredDeviceId: String? = null
    private var pendingCreationKey: String? = null
    private var activeWebSocket: WebSocket? = null
    private var connectJob: Job? = null
    private var readyJob: Job? = null
    private var heartbeatJob: Job? = null
    private var reconnectJob: Job? = null
    private var heartbeat: HeartbeatTracker? = null

    private fun isCurrent(token: Long) = wantsAssist && !released && generation == token

    private fun matchesStream(token: Long, sessionId: String, connectionId: String): Boolean {
        val current = _state.value
        return isCurrent(token) && current.shouldCaptureAndUpload &&
            current.activeSessionId == sessionId && current.activeConnectionId == connectionId
    }

    fun markSignedIn() {
        if (wantsAssist || released) return
        registeredDeviceId = null // 配置/账户可能已更换，不能复用另一个账户的设备 ID。
        _state.update { it.copy(lifecycle = AssistLifecycle.READY,
            lastStatusText = "已就绪，点击开始辅助", lastErrorMessage = null) }
    }

    fun markSignedOut() {
        if (released) return
        stopAssist("client_error")
        registeredDeviceId = null
        _state.update { it.copy(lifecycle = AssistLifecycle.SIGNED_OUT, lastStatusText = "请先登录身份服务",
            lastErrorMessage = null) }
    }

    fun accessTokenRenewed(owner: LifecycleOwner) {
        if (!wantsAssist || released) return
        if (!owner.lifecycle.currentState.isAtLeast(Lifecycle.State.STARTED)) { stopAssist("app_background"); return }
        // WSS握手绑定旧令牌：停掉旧采集后再创建新会话，不在旧连接上伪装已更新授权。
        reconnectAttempts = 0
        reconnect(generation, owner, "登录授权已更新，正在重新建立辅助会话", credentialRenewal = true)
    }

    fun toggleMute() {
        val muted = !(speaker.isMuted() ?: _state.value.isMuted)
        speaker.setMuted(muted)
        _state.update { it.copy(isMuted = muted) }
    }

    fun cameraPermissionDenied() {
        if (wantsAssist || released) return
        _state.update { it.copy(lifecycle = AssistLifecycle.ERROR,
            lastStatusText = "未获得相机权限，辅助尚未开始",
            lastErrorMessage = "请允许相机权限后重试；若不再弹出授权窗口，请在系统设置中允许相机访问") }
    }

    fun startAssist(lifecycleOwner: LifecycleOwner) {
        if (wantsAssist || released || _state.value.lifecycle == AssistLifecycle.SIGNED_OUT) return
        if (!lifecycleOwner.lifecycle.currentState.isAtLeast(Lifecycle.State.STARTED)) return
        wantsAssist = true
        reconnectAttempts = 0
        pendingCreationKey = UUID.randomUUID().toString()
        val token = ++generation
        _state.update { it.copy(lifecycle = AssistLifecycle.STARTING,
            cloudConnection = CloudConnectionState.CONNECTING, lastHazardLevel = "unknown",
            lastDetections = emptyList(), lastBlindRoad = null, lastProcessingMs = null,
            framesSent = 0, framesReceivedResults = 0, framesExpiredDropped = 0,
            lastStatusText = "正在连接辅助服务…", lastErrorMessage = null) }
        connectJob = scope.launch { connectFlow(token, lifecycleOwner) }
    }

    /** 尽力收尾最多等待 5 秒；release 取消 UI scope 也不会丢弃已知会话的停止请求。 */
    private fun cleanupSession(sessionId: String, reason: String, socket: WebSocket? = null) {
        scope.launch(start = CoroutineStart.UNDISPATCHED) {
            withContext(NonCancellable) {
                try {
                    withTimeoutOrNull(5_000L) {
                        try { apiClient.stopSession(sessionId, reason) }
                        catch (error: CancellationException) { throw error }
                        catch (_: Exception) { /* 失败由服务端断连/租约超时兜底，不恢复旧流。 */ }
                    }
                } finally { socket?.cancel() }
            }
        }
    }

    private fun clearAttempt(reason: String) {
        ++generation
        connectJob?.cancel(); connectJob = null
        reconnectJob?.cancel(); reconnectJob = null
        readyJob?.cancel(); readyJob = null
        heartbeatJob?.cancel(); heartbeatJob = null
        heartbeat = null
        sentFrameTimes.clear()
        capturer.stop()
        speaker.stop()
        alertDecider.resetSession(null, null)
        val previous = _state.value
        val ws = activeWebSocket
        activeWebSocket = null
        if (ws != null && previous.activeSessionId != null && previous.activeConnectionId != null) {
            runCatching { apiClient.sendStop(ws, StopMessage(sessionId = previous.activeSessionId,
                connectionId = previous.activeConnectionId, seq = ++messageSeq, reason = reason)) }
        }
        // 本地工作和旧结果已立即失效；先让停止请求到达，再释放旧连接。
        // 直接cancel会丢弃刚入队的session.stop，使正常停止被误记成connection_lost。
        val sessionId = previous.activeSessionId
        if (sessionId != null) cleanupSession(sessionId, reason, ws) else ws?.cancel()
        _state.update { it.copy(cloudConnection = CloudConnectionState.OFFLINE,
            activeSessionId = null, activeConnectionId = null, capabilities = null, limits = null,
            lastHazardLevel = "unknown", riskSummary = null,
            lastDetections = emptyList(), lastBlindRoad = null, lastProcessingMs = null) }
    }

    fun stopAssist(reason: String = "user_stop") {
        wantsAssist = false
        pendingCreationKey = null
        clearAttempt(reason)
        _state.update { it.copy(lifecycle = AssistLifecycle.STOPPED, lastErrorMessage = null,
            lastStatusText = when (reason) {
                "app_background" -> "已切到后台，辅助已停止"
                "screen_locked" -> "屏幕已锁定，辅助已停止"
                else -> "辅助已停止，可重新开始"
            }) }
    }

    private suspend fun connectFlow(token: Long, owner: LifecycleOwner) {
        try {
            val deviceId = registeredDeviceId ?: apiClient.registerDevice(RegisterDeviceRequest(
                installationId = installationIdProvider(),
                label = "${Build.MANUFACTURER} ${Build.MODEL}".take(64),
                appVersion = BuildConfig.VERSION_NAME,
            )).deviceId.also { if (isCurrent(token)) registeredDeviceId = it }
            if (!isCurrent(token)) return
            // 偏好获取失败可继续，但取消或身份撤销不能被当作可忽略的设置错误。
            val settings = try { apiClient.getSettings() }
            catch (error: CancellationException) { throw error }
            catch (error: ApiFailure) { if (!error.retryable) throw error else null }
            catch (_: Exception) { null }
            if (!isCurrent(token)) return
            settings?.let { value ->
                speaker.applyPreferences(value.values.speechRate, value.values.speechEnabled)
                _state.update { it.copy(isMuted = speaker.isMuted() ?: !value.values.speechEnabled, speechRate = value.values.speechRate) }
            }
            // 创建响应丢失保留键；拿到响应后若已停止，必须获取会话 ID 并清理。
            val key = pendingCreationKey ?: UUID.randomUUID().toString().also { pendingCreationKey = it }
            val session = withContext(NonCancellable) { apiClient.createSession(deviceId, key) }
            if (!isCurrent(token)) {
                cleanupSession(session.sessionId, "user_stop")
                return
            }
            pendingCreationKey = null
            if (session.state != "created") {
                cleanupSession(session.sessionId, "client_error")
                reconnect(token, owner, "先前会话已失效，正在创建新会话")
                return
            }
            messageSeq = 0L
            _state.update { it.copy(activeSessionId = session.sessionId) }
            activeWebSocket = apiClient.openSessionStream(session.sessionId, callbacks(token, owner, session.sessionId))
            readyJob = scope.launch {
                delay(15_000L)
                if (isCurrent(token) && _state.value.activeConnectionId == null)
                    reconnect(token, owner, "等待服务就绪超时")
            }
        } catch (error: CancellationException) {
            throw error
        } catch (error: Exception) {
            if (isCurrent(token)) connectionFailure(token, owner, error)
        }
    }

    private fun callbacks(token: Long, owner: LifecycleOwner, expectedSession: String) = object : StreamCallbacks {
        override fun onReady(message: ReadyMessage) { scope.launch {
            if (!isCurrent(token)) return@launch
            if (message.capabilities.backend == "real" && !message.capabilities.obstacles &&
                !message.capabilities.blindRoad && !message.capabilities.depth) {
                fail(token, "感知模型未就绪，辅助不可用，请检查服务状态")
                return@launch
            }
            if (message.protocolVersion != "2.0" || message.sessionId != expectedSession || message.seq != 0L ||
                message.connectionId.isBlank() || _state.value.activeConnectionId != null || !validLimits(message.limits)) {
                fail(token, "服务会话参数不符合协议，请检查服务版本")
                return@launch
            }
            readyJob?.cancel(); readyJob = null
            lastResultSeq = 0L
            alertDecider.resetSession(message.sessionId, message.connectionId)
            heartbeat = HeartbeatTracker(message.sessionId, message.connectionId,
                message.limits.idleTimeoutMs.toLong(), nowElapsedMs())
            _state.update { it.copy(lifecycle = AssistLifecycle.RUNNING, cloudConnection = CloudConnectionState.ONLINE,
                activeConnectionId = message.connectionId, capabilities = message.capabilities, limits = message.limits,
                lastStatusText = "辅助运行中（后端：${message.capabilities.backend}）", lastErrorMessage = null) }
            startHeartbeat(token, owner, message)
            startCapture(token, owner, message)
        } }

        override fun onPong(message: PongMessage) { scope.launch {
            if (!matchesStream(token, message.sessionId, message.connectionId)) return@launch
            val tracker = heartbeat ?: return@launch
            if (tracker.remainingMs(nowElapsedMs()) == 0L) reconnect(token, owner, "心跳应答超时，实时分析暂不可用")
            else tracker.confirm(message, nowElapsedMs())
        } }

        override fun onFrameResult(message: FrameResultMessage) {
          val receivedAt = nowElapsedMs() // JSON解码后的网络回调入口，不包含后续主线程排队。
          scope.launch {
            if (!matchesStream(token, message.sessionId, message.connectionId) ||
                message.protocolVersion != "2.0" || message.seq <= lastResultSeq) return@launch
            if (heartbeat?.remainingMs(nowElapsedMs()) == 0L) {
                reconnect(token, owner, "心跳应答超时，实时分析暂不可用")
                return@launch
            }
            val capturedAt = sentFrameTimes.remove(message.frameId)
            val source = if (_state.value.capabilities?.backend == "real") SpeechSource.MODEL else SpeechSource.SIMULATED_OR_UNKNOWN_BACKEND
            val mismatch = when {
                capturedAt == null -> SpeechDrop.UNKNOWN_FRAME
                capturedAt != message.capturedElapsedMs -> SpeechDrop.TIMESTAMP_MISMATCH
                !capturedAt.isFinite() || capturedAt < 0 || receivedAt < capturedAt -> SpeechDrop.INVALID_TIMELINE
                else -> null
            }
            if (mismatch != null) {
                speechDiagnostics?.record(SpeechSample(SpeechEvent.SUPPRESSED, source, receivedAt, reason = mismatch))
                return@launch
            }
            lastResultSeq = message.seq
            val current = _state.value
            val decidedAt = nowElapsedMs()
            val ttl = current.limits?.resultTtlMs ?: 500.0
            val decision = alertDecider.evaluate(message, decidedAt, ttl, speaker.isMuted() ?: current.isMuted)
            if (message.status == "ok" && decidedAt >= receivedAt && decidedAt-message.capturedElapsedMs <= ttl)
                speechDiagnostics?.record(SpeechSample(SpeechEvent.RESULT, source, receivedAt,
                    captureToResultMs = receivedAt-message.capturedElapsedMs))
            val staleOrInvalid = decision.dropReason == "expired_ttl" || message.status != "ok"
            _state.update { it.copy(framesReceivedResults = it.framesReceivedResults + 1,
                riskSummary = if (message.status == "expired" || decision.dropReason == "expired_ttl")
                    "结果已过期，当前提醒不可用" else if (message.status == "unavailable") "感知不可用" else message.risk?.summary,
                lastDetections = if (staleOrInvalid) emptyList() else message.detections,
                lastBlindRoad = if (staleOrInvalid) null else message.blindRoad,
                lastProcessingMs = if (staleOrInvalid) null else message.serverProcessingMs,
                framesExpiredDropped = it.framesExpiredDropped + if (decision.dropReason == "expired_ttl" || message.status == "expired") 1 else 0,
                lastHazardLevel = if (staleOrInvalid) "unknown" else message.hazardLevel) }
            if (decision.shouldSpeak) decision.text?.let {
                val directive = message.speech!!
                speaker.speakFrame(it, decision.interruptCurrent, FrameSpeechContext(message.capturedElapsedMs,
                    receivedAt, message.capturedElapsedMs+ttl,
                    isCurrent = { matchesStream(token, message.sessionId, message.connectionId) },
                    onRejected = { scope.launch {
                        if (matchesStream(token, message.sessionId, message.connectionId))
                            alertDecider.forgetUnspoken(directive.dedupKey, directive.priority, decidedAt)
                    } }, source = source))
            }
        } }

        override fun onServerError(message: ErrorMessage) { scope.launch {
            if (!isCurrent(token) || message.protocolVersion != "2.0" || message.sessionId != expectedSession ||
                (_state.value.activeConnectionId != null && message.connectionId != _state.value.activeConnectionId)) return@launch
            when (message.error.code) {
                "AUTH_REQUIRED", "AUTH_EXPIRED", "FORBIDDEN", "DEVICE_REVOKED" ->
                    fail(token, "登录或设备授权已失效，请检查配置后重试")
                "SESSION_CLOSED", "CONNECTION_CONFLICT", "INTERNAL_ERROR" -> reconnect(token, owner, "服务会话已中断，正在重新连接")
                "MODEL_UNAVAILABLE" -> if (message.error.retryable)
                    reconnect(token, owner, "感知服务暂不可用，等待模型恢复；恢复前不提供实时提醒")
                    else fail(token, "感知服务恢复失败，请停止使用并联系维护者检查后重试")
                else -> _state.update { it.copy(lastErrorMessage = "${message.error.code}: ${message.error.message}") }
            }
        } }

        override fun onStopped(message: StoppedMessage) { scope.launch {
            if (message.protocolVersion == "2.0" && matchesStream(token, message.sessionId, message.connectionId)) stopAssist()
        } }
        override fun onClosed(reason: String) { scope.launch {
            if (isCurrent(token)) reconnect(token, owner, reason)
        } }
        override fun onFailure(throwable: Throwable) { scope.launch {
            if (isCurrent(token)) connectionFailure(token, owner, throwable)
        } }
    }

    private fun validLimits(limits: SessionLimits): Boolean =
        limits.heartbeatIntervalMs.isFinite() && limits.idleTimeoutMs.isFinite() &&
            limits.heartbeatIntervalMs >= 1.0 && limits.idleTimeoutMs < Long.MAX_VALUE.toDouble() &&
            limits.idleTimeoutMs.toLong() > limits.heartbeatIntervalMs.toLong() &&
            limits.uploadFpsLimit.isFinite() && limits.uploadFpsLimit > 0 &&
            limits.resultTtlMs.isFinite() && limits.resultTtlMs > 0

    private fun startHeartbeat(token: Long, owner: LifecycleOwner, ready: ReadyMessage) {
        val tracker = heartbeat ?: return
        val interval = ready.limits.heartbeatIntervalMs.toLong()
        heartbeatJob = scope.launch {
            var lastPingAt = nowElapsedMs()
            while (isCurrent(token)) {
                delay(minOf((interval - (nowElapsedMs() - lastPingAt)).coerceAtLeast(1L),
                    tracker.remainingMs(nowElapsedMs()).coerceAtLeast(1L)))
                if (!isCurrent(token)) break
                if (tracker.remainingMs(nowElapsedMs()) == 0L) {
                    reconnect(token, owner, "心跳应答超时，实时分析暂不可用")
                    break
                }
                if (nowElapsedMs() - lastPingAt >= interval) {
                    val ws = activeWebSocket ?: break
                    val seq = ++messageSeq
                    val nonce = UUID.randomUUID().toString()
                    tracker.sent(seq, nonce)
                    val sent = runCatching { apiClient.sendPing(ws, PingMessage(sessionId = ready.sessionId,
                        connectionId = ready.connectionId, seq = seq, nonce = nonce)) }.getOrDefault(false)
                    if (!sent) {
                        reconnect(token, owner, "心跳发送失败，正在恢复连接")
                        break
                    }
                    lastPingAt = nowElapsedMs()
                }
            }
        }
    }

    private fun startCapture(token: Long, owner: LifecycleOwner, ready: ReadyMessage) {
        try {
            capturer.start(owner, ready.limits.uploadFpsLimit, onFrame = { frame -> scope.launch {
                if (!matchesStream(token, ready.sessionId, ready.connectionId)) return@launch
                if (heartbeat?.remainingMs(nowElapsedMs()) == 0L) {
                    reconnect(token, owner, "心跳应答超时，实时分析暂不可用")
                    return@launch
                }
                val ws = activeWebSocket ?: return@launch
                val message = FrameMessage(sessionId = ready.sessionId,
                    connectionId = ready.connectionId, seq = ++messageSeq, frameId = UUID.randomUUID().toString(),
                    capturedElapsedMs = frame.capturedElapsedMs, width = frame.width,
                    height = frame.height, imageJpegB64 = frame.jpegBase64)
                sentFrameTimes[message.frameId] = frame.capturedElapsedMs
                while (sentFrameTimes.size > 16) sentFrameTimes.remove(sentFrameTimes.keys.first())
                val sent = runCatching { apiClient.sendFrame(ws, message) }.getOrDefault(false)
                if (sent) _state.update { it.copy(framesSent = it.framesSent + 1) }
                else reconnect(token, owner, "画面发送失败，正在恢复连接")
            } }, onError = { scope.launch {
                if (isCurrent(token)) fail(token, "摄像头采集失败，请检查相机权限后重试")
            } })
        } catch (_: Exception) {
            fail(token, "摄像头初始化失败，请检查相机权限后重试")
        }
    }

    private fun connectionFailure(token: Long, owner: LifecycleOwner, error: Throwable) {
        if (error is ApiFailure && !error.retryable && error.code !in setOf("SESSION_CLOSED", "CONNECTION_CONFLICT"))
            fail(token, error.message ?: "连接失败，请检查配置")
        else reconnect(token, owner, (error as? ApiFailure)?.message ?: "网络连接中断，请检查网络")
    }

    private fun reconnect(token: Long, owner: LifecycleOwner, reason: String, credentialRenewal: Boolean = false) {
        if (!isCurrent(token)) return
        clearAttempt("client_error")
        if (reconnectAttempts >= 3) {
            fail(generation, "连接中断，自动重连已达上限，请检查网络后重新开始")
            return
        }
        val waitMs = 1_000L shl reconnectAttempts++
        val nextToken = generation
        _state.update { it.copy(lifecycle = AssistLifecycle.STARTING, cloudConnection = CloudConnectionState.RECONNECTING,
            lastStatusText = if (credentialRenewal) "授权已更新，正在建立新的辅助会话…" else "连接中断，正在重连（第 $reconnectAttempts/3 次）…",
            lastErrorMessage = if (credentialRenewal) null else reason) }
        reconnectJob = scope.launch {
            delay(waitMs)
            if (isCurrent(nextToken)) connectJob = scope.launch { connectFlow(nextToken, owner) }
        }
    }

    private fun fail(token: Long, message: String) {
        if (!isCurrent(token)) return
        wantsAssist = false
        pendingCreationKey = null
        clearAttempt("client_error")
        _state.update { it.copy(lifecycle = AssistLifecycle.ERROR, lastStatusText = message, lastErrorMessage = message) }
    }

    fun release() {
        if (released) return
        stopAssist()
        released = true
        capturer.release()
        speaker.release()
        scope.cancel()
    }
}

package com.eyeguide.android.network

import com.eyeguide.android.protocol.CreateSessionRequest
import com.eyeguide.android.protocol.DeviceView
import com.eyeguide.android.protocol.ErrorMessage
import com.eyeguide.android.protocol.FrameMessage
import com.eyeguide.android.protocol.FrameResultMessage
import com.eyeguide.android.protocol.PingMessage
import com.eyeguide.android.protocol.ReadyMessage
import com.eyeguide.android.protocol.RegisterDeviceRequest
import com.eyeguide.android.protocol.SessionView
import com.eyeguide.android.protocol.SettingsUpdateRequest
import com.eyeguide.android.protocol.SettingsView
import com.eyeguide.android.protocol.StopMessage
import com.eyeguide.android.protocol.StopSessionRequest
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import java.io.IOException
import java.util.UUID
import java.util.concurrent.TimeUnit

interface StreamCallbacks {
    fun onReady(message: ReadyMessage)
    fun onFrameResult(message: FrameResultMessage)
    fun onServerError(message: ErrorMessage)
    fun onClosed(reason: String)
    fun onFailure(throwable: Throwable)
}

class EyeGuideApiClient(
    private val baseUrlProvider: () -> String,
    private val tokenProvider: () -> String?,
) {
    private val json = Json {
        ignoreUnknownKeys = true
        encodeDefaults = true
    }

    private val httpClient = OkHttpClient.Builder()
        .connectTimeout(10, TimeUnit.SECONDS)
        .readTimeout(15, TimeUnit.SECONDS)
        .writeTimeout(15, TimeUnit.SECONDS)
        .build()

    private val jsonMediaType = "application/json; charset=utf-8".toMediaType()

    private fun requireToken(): String =
        tokenProvider()?.takeIf { it.isNotBlank() }
            ?: throw IOException("未配置访问令牌")

    private fun normalizeBaseUrl(): String =
        baseUrlProvider().trim().trimEnd('/')

    suspend fun registerDevice(request: RegisterDeviceRequest): DeviceView = withContext(Dispatchers.IO) {
        postJson("/api/v2/devices", json.encodeToString(request))
    }

    suspend fun createSession(
        deviceId: String,
        idempotencyKey: String = UUID.randomUUID().toString(),
    ): SessionView = withContext(Dispatchers.IO) {
        val body = json.encodeToString(CreateSessionRequest(deviceId = deviceId))
        // 同一次创建操作重试必须沿用同一个键，避免响应丢失后产生重复会话。
        postJson("/api/v2/assist-sessions", body, idempotencyKey)
    }

    suspend fun stopSession(sessionId: String, reason: String): SessionView = withContext(Dispatchers.IO) {
        val body = json.encodeToString(StopSessionRequest(reason = reason))
        postJson("/api/v2/assist-sessions/$sessionId/stop", body)
    }

    suspend fun getSettings(): SettingsView = withContext(Dispatchers.IO) {
        val req = Request.Builder()
            .url("${normalizeBaseUrl()}/api/v2/settings")
            .header("Authorization", "Bearer ${requireToken()}")
            .get()
            .build()
        httpClient.newCall(req).execute().use { resp ->
            val raw = resp.body?.string().orEmpty()
            if (!resp.isSuccessful) throw IOException("HTTP ${resp.code}: $raw")
            json.decodeFromString<SettingsView>(raw)
        }
    }

    suspend fun updateSettings(update: SettingsUpdateRequest): SettingsView = withContext(Dispatchers.IO) {
        val req = Request.Builder()
            .url("${normalizeBaseUrl()}/api/v2/settings")
            .header("Authorization", "Bearer ${requireToken()}")
            .put(json.encodeToString(update).toRequestBody(jsonMediaType))
            .build()
        httpClient.newCall(req).execute().use { resp ->
            val raw = resp.body?.string().orEmpty()
            if (!resp.isSuccessful) throw IOException("HTTP ${resp.code}: $raw")
            json.decodeFromString<SettingsView>(raw)
        }
    }

    fun openSessionStream(sessionId: String, callbacks: StreamCallbacks): WebSocket {
        val base = normalizeBaseUrl()
        val wsBase = when {
            base.startsWith("https://") -> "wss://" + base.removePrefix("https://")
            base.startsWith("http://") -> "ws://" + base.removePrefix("http://")
            else -> base
        }
        val req = Request.Builder()
            .url("$wsBase/api/v2/assist-sessions/$sessionId/stream")
            .header("Authorization", "Bearer ${requireToken()}")
            .build()

        return httpClient.newWebSocket(req, object : WebSocketListener() {
            override fun onMessage(webSocket: WebSocket, text: String) {
                runCatching {
                    val type = json.parseToJsonElement(text).jsonObject["type"]?.jsonPrimitive?.content
                    when (type) {
                        "session.ready" -> callbacks.onReady(json.decodeFromString<ReadyMessage>(text))
                        "frame.result" -> callbacks.onFrameResult(json.decodeFromString<FrameResultMessage>(text))
                        "error" -> callbacks.onServerError(json.decodeFromString<ErrorMessage>(text))
                        // frame.accepted / frame.dropped / pong / session.stopped 按需扩展指标统计
                    }
                }.onFailure { err ->
                    callbacks.onFailure(err)
                }
            }

            override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                webSocket.close(code, reason)
                callbacks.onClosed(reason.ifBlank { "closed($code)" })
            }

            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                callbacks.onFailure(t)
            }
        })
    }

    fun sendFrame(ws: WebSocket, message: FrameMessage): Boolean =
        ws.send(json.encodeToString(message))

    fun sendPing(ws: WebSocket, message: PingMessage): Boolean =
        ws.send(json.encodeToString(message))

    fun sendStop(ws: WebSocket, message: StopMessage): Boolean =
        ws.send(json.encodeToString(message))

    private inline fun <reified T> postJson(path: String, payload: String, idempotencyKey: String? = null): T {
        val builder = Request.Builder()
            .url("${normalizeBaseUrl()}$path")
            .header("Authorization", "Bearer ${requireToken()}")
            .post(payload.toRequestBody(jsonMediaType))
        if (idempotencyKey != null) builder.header("Idempotency-Key", idempotencyKey)
        val req = builder.build()
        httpClient.newCall(req).execute().use { resp ->
            val raw = resp.body?.string().orEmpty()
            if (!resp.isSuccessful) throw IOException("HTTP ${resp.code}: $raw")
            return json.decodeFromString<T>(raw)
        }
    }
}

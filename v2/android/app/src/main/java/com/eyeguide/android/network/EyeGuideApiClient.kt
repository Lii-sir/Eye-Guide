package com.eyeguide.android.network

import com.eyeguide.android.protocol.*
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.Call
import okhttp3.Callback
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
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException

interface StreamCallbacks {
    fun onReady(message: ReadyMessage)
    fun onPong(message: PongMessage)
    fun onFrameResult(message: FrameResultMessage)
    fun onServerError(message: ErrorMessage)
    fun onStopped(message: StoppedMessage)
    fun onClosed(reason: String)
    fun onFailure(throwable: Throwable)
}

/** 控制器只依赖这几个网络动作，测试无需真实服务和 Android 网络环境。 */
interface AssistApi {
    suspend fun registerDevice(request: RegisterDeviceRequest): DeviceView
    suspend fun createSession(deviceId: String, idempotencyKey: String): SessionView
    suspend fun getSettings(): SettingsView
    suspend fun stopSession(sessionId: String, reason: String): SessionView
    fun openSessionStream(sessionId: String, callbacks: StreamCallbacks): WebSocket
    fun sendFrame(ws: WebSocket, message: FrameMessage): Boolean
    fun sendPing(ws: WebSocket, message: PingMessage): Boolean
    fun sendStop(ws: WebSocket, message: StopMessage): Boolean
}

class ApiFailure(val code: String, message: String, val retryable: Boolean) : IOException(message)

class EyeGuideApiClient(
    private val baseUrlProvider: () -> String,
    private val tokenProvider: () -> String?,
    private val httpClient: OkHttpClient = defaultHttpClient(),
) : AssistApi, NavigationApi {
    private val json = Json { ignoreUnknownKeys = true; encodeDefaults = true }
    companion object {
        fun defaultHttpClient(): OkHttpClient = OkHttpClient.Builder()
        .followRedirects(false)
        .followSslRedirects(false)
        .connectTimeout(10, TimeUnit.SECONDS)
        .readTimeout(15, TimeUnit.SECONDS)
        .writeTimeout(15, TimeUnit.SECONDS)
        .callTimeout(15, TimeUnit.SECONDS)
        .build()
    }
    private val jsonMediaType = "application/json; charset=utf-8".toMediaType()

    private fun requireToken(): String = tokenProvider()?.takeIf { it.isNotBlank() }
        ?: throw ApiFailure("AUTH_REQUIRED", "请先配置有效的访问令牌", false)

    private fun request(path: String): Request.Builder = Request.Builder()
        .url("${baseUrlProvider().trim().trimEnd('/')}$path")
        .header("Authorization", "Bearer ${requireToken()}")

    suspend fun verifyLoginToken(base: String, candidate: String): String {
        val request = Request.Builder().url(base.trimEnd('/')+"/api/v2/me")
            .header("Authorization", "Bearer $candidate").get().build()
        val user: com.eyeguide.android.protocol.AuthenticatedUser = execute(request)
        require(user.state == "active")
        return UUID.fromString(user.userId).toString()
    }

    override suspend fun registerDevice(request: RegisterDeviceRequest): DeviceView =
        postJson("/api/v2/devices", json.encodeToString(request))

    override suspend fun createSession(deviceId: String, idempotencyKey: String): SessionView =
        postJson("/api/v2/assist-sessions", json.encodeToString(CreateSessionRequest(deviceId)), idempotencyKey)

    override suspend fun stopSession(sessionId: String, reason: String): SessionView =
        postJson("/api/v2/assist-sessions/$sessionId/stop", json.encodeToString(StopSessionRequest(reason)))

    override suspend fun getSettings(): SettingsView = execute(request("/api/v2/settings").get().build())

    override suspend fun navigationStatus(): NavigationStatus = execute(request("/api/v2/navigation/status").get().build())
    override suspend fun searchPlaces(request: PlaceSearch): PlaceResults =
        postJson("/api/v2/navigation/places/search", json.encodeToString(request))
    override suspend fun currentNavigation(deviceId: String): CurrentNavigation =
        execute(request("/api/v2/navigation/current?device_id=${UUID.fromString(deviceId)}").get().build())
    override suspend fun planRoute(request: PlanWalkingRoute, idempotencyKey: String): NavigationView =
        postJson("/api/v2/navigation/routes", json.encodeToString(request), idempotencyKey)
    override suspend fun getRoute(routeId: String): NavigationView =
        execute(request("/api/v2/navigation/routes/${UUID.fromString(routeId)}").get().build())
    override suspend fun routeAction(routeId: String, action: String, revision: Int): NavigationView {
        require(action in setOf("confirm", "advance", "repeat"))
        return postJson("/api/v2/navigation/routes/${UUID.fromString(routeId)}/$action", json.encodeToString(RouteRevision(revision)))
    }
    override suspend fun endRoute(routeId: String): NavigationView =
        execute(request("/api/v2/navigation/routes/${UUID.fromString(routeId)}/end").post("".toRequestBody(jsonMediaType)).build())

    override suspend fun chooseAutomaticProgress(routeId: String, choice: AutomaticProgressChoice): NavigationView =
        postJson("/api/v2/navigation/routes/${UUID.fromString(routeId)}/automatic-progress", json.encodeToString(choice))
    override suspend fun observeProgress(routeId: String, fix: ProgressFix): ProgressUpdate =
        postJson("/api/v2/navigation/routes/${UUID.fromString(routeId)}/position", json.encodeToString(fix))

    suspend fun updateSettings(update: SettingsUpdateRequest): SettingsView = execute(
        request("/api/v2/settings").put(json.encodeToString(update).toRequestBody(jsonMediaType)).build()
    )

    private fun httpFailure(response: Response, raw: String = ""): ApiFailure {
        val error = runCatching { json.decodeFromString<ErrorResponse>(raw).error }.getOrNull()
        val retryable = response.code == 429 || response.code >= 500
        val code = error?.code ?: when (response.code) {
            401 -> "AUTH_REQUIRED"
            403 -> "FORBIDDEN"
            409 -> "CONNECTION_CONFLICT"
            429 -> "BUSY"
            else -> "HTTP_ERROR"
        }
        // 不把整段响应体、HTML、连接串或网络异常原文带进界面。
        val navigationMessage = if (response.request.url.encodedPath.contains("/api/v2/navigation/")) when (code) {
            "MAP_UNAVAILABLE" -> when {
                error?.message?.contains("未找到") == true -> "没有找到步行路线，请更换起终点后重试"
                error?.message?.contains("配额") == true -> "地图配额或频率受限，请稍后重试"
                else -> "地图暂不可用，可检查网络后重试或联系维护者"
            }
            "LOCATION_UNAVAILABLE" -> "起点定位或设备时间无效，请检查后刷新定位并重新预览"
            "ROUTE_EXPIRED", "NOT_FOUND" -> "路线已失效，请重新规划"
            "REVISION_CONFLICT" -> "路线进度已改变，请同步后确认当前步骤"
            else -> null
        } else null
        return ApiFailure(code, navigationMessage ?: if (code == "MODEL_UNAVAILABLE") "感知模型尚未就绪或不可用，请检查服务加载和预热状态" else when (response.code) {
            401 -> "登录已失效，请更新访问令牌后重试"
            403 -> "账户或设备无访问权限，请检查配置"
            409 -> "先前会话不可用，需要重新建立会话"
            429 -> "服务繁忙，请稍后重试"
            else -> "辅助服务暂时不可用（HTTP ${response.code}）"
        }, error?.retryable ?: retryable)
    }

    private suspend fun executeBody(request: Request): String =
        suspendCancellableCoroutine { continuation ->
            val call = httpClient.newCall(request)
            continuation.invokeOnCancellation { call.cancel() }
            call.enqueue(object : Callback {
                override fun onFailure(call: Call, error: IOException) {
                    if (continuation.isActive) continuation.resumeWithException(error)
                }
                override fun onResponse(call: Call, response: Response) {
                    try {
                        val body = response.use {
                            val body = it.body?.string().orEmpty()
                            if (!it.isSuccessful) throw httpFailure(it, body)
                            body
                        }
                        if (continuation.isActive) continuation.resume(body)
                    } catch (error: Exception) {
                        if (continuation.isActive) continuation.resumeWithException(error)
                    }
                }
            })
        }

    private suspend inline fun <reified T> execute(request: Request): T =
        json.decodeFromString<T>(executeBody(request))

    private suspend inline fun <reified T> postJson(path: String, payload: String, key: String? = null): T {
        val builder = request(path).post(payload.toRequestBody(jsonMediaType))
        if (key != null) builder.header("Idempotency-Key", key)
        return execute(builder.build())
    }

    override fun openSessionStream(sessionId: String, callbacks: StreamCallbacks): WebSocket {
        val request = request("/api/v2/assist-sessions/$sessionId/stream").build()
        // OkHttp 支持把 HTTP(S) 请求升级为 WebSocket，无需在配置里保存另一套 URL。
        return httpClient.newWebSocket(request, object : WebSocketListener() {
            override fun onMessage(webSocket: WebSocket, text: String) {
                try {
                    when (json.parseToJsonElement(text).jsonObject["type"]?.jsonPrimitive?.content) {
                        "session.ready" -> callbacks.onReady(json.decodeFromString<ReadyMessage>(text))
                        "pong" -> callbacks.onPong(json.decodeFromString<PongMessage>(text))
                        "frame.result" -> callbacks.onFrameResult(json.decodeFromString<FrameResultMessage>(text))
                        "error" -> callbacks.onServerError(json.decodeFromString<ErrorMessage>(text))
                        "session.stopped" -> callbacks.onStopped(json.decodeFromString<StoppedMessage>(text))
                        // accepted/dropped 不改变客户端的存活证明，也不触发播报。
                    }
                } catch (error: Exception) {
                    callbacks.onFailure(ApiFailure("BAD_MESSAGE", "服务响应格式不符合协议", false))
                }
            }
            override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                webSocket.close(code, reason)
                callbacks.onClosed("服务连接已关闭")
            }
            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                callbacks.onFailure(if (response != null) httpFailure(response) else t)
            }
        })
    }

    override fun sendFrame(ws: WebSocket, message: FrameMessage): Boolean = ws.send(json.encodeToString(message))
    override fun sendPing(ws: WebSocket, message: PingMessage): Boolean = ws.send(json.encodeToString(message))
    override fun sendStop(ws: WebSocket, message: StopMessage): Boolean = ws.send(json.encodeToString(message))
}

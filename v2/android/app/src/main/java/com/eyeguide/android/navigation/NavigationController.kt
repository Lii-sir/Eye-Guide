package com.eyeguide.android.navigation

import com.eyeguide.android.location.LocationFix
import com.eyeguide.android.location.LocationPort
import com.eyeguide.android.network.ApiFailure
import com.eyeguide.android.network.NavigationApi
import com.eyeguide.android.protocol.*
import com.eyeguide.android.speech.NavigationSpeechResult
import com.eyeguide.android.speech.SpeechArbiter
import java.time.Instant
import java.util.UUID
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.*

data class NavigationUiState(
    val status: NavigationStatus? = null, val city: String = "", val originQuery: String = "",
    val destinationQuery: String = "", val originCandidates: List<MapPlace> = emptyList(),
    val destinationCandidates: List<MapPlace> = emptyList(), val origin: MapPlace? = null,
    val destination: MapPlace? = null, val useDeviceOrigin: Boolean = false,
    val fix: LocationFix? = null, val locationStatus: String = "unavailable", val locationAgeSeconds: Long? = null,
    val route: NavigationView? = null, val busy: Boolean = false, val needsSync: Boolean = false, val resumeRequired: Boolean = false,
    val message: String = "先配置服务，然后选择起终点", val error: String? = null,
    val speechMessage: String? = null,
) {
    val active get() = route?.state == "active"
    val preview get() = route?.state == "preview"
    val canPlan get() = status?.configured == true && destination != null &&
        (if (useDeviceOrigin) locationStatus == "fresh" && status?.isDemo == false else origin != null)
}

/** 主线程状态机；每次新操作推进代次，取消/换账号后旧网络与定位回调不能恢复状态或播报。 */
class NavigationController(
    private val api: NavigationApi,
    private val location: LocationPort,
    private val speech: SpeechArbiter,
    private val installationId: () -> String,
    private val appVersion: String,
    dispatcher: CoroutineDispatcher = Dispatchers.Main.immediate,
    private val nowElapsedMs: () -> Long = { System.nanoTime() / 1_000_000 },
    private val nowInstant: () -> Instant = { Instant.now() },
) {
    private val scope = CoroutineScope(SupervisorJob() + dispatcher)
    private val _state = MutableStateFlow(NavigationUiState())
    val state: StateFlow<NavigationUiState> = _state.asStateFlow()
    private var configured = false
    private var visible = false
    private var released = false
    private var generation = 0L
    private var locationGeneration = 0L
    private var deviceId: String? = null
    private var job: Job? = null
    private var ticker: Job? = null
    private var locationTimeout: Job? = null
    private var pendingPlan: Pair<PlanWalkingRoute, String>? = null
    private var retryAction: (() -> Unit)? = null

    private fun current(token: Long) = !released && visible && configured && token == generation

    fun configure(city: String = "") {
        cancel("配置已更新，请重新选择路线")
        speech.resetPreferenceOverride()
        ++generation
        deviceId = null
        configured = true
        _state.value = NavigationUiState(city = city, message = "打开路线导航后连接服务")
    }

    fun enter() {
        if (released) return
        visible = true
        if (!configured) {
            _state.update { it.copy(message = "请先在辅助页面配置HTTPS服务和访问令牌") }
            return
        }
        ticker?.cancel()
        ticker = scope.launch {
            while (visible) {
                delay(1_000)
                val fix = _state.value.fix
                _state.update { it.copy(locationStatus = if (it.locationStatus == "locating") "locating" else fix?.status(nowElapsedMs()) ?: it.locationStatus,
                    locationAgeSeconds = fix?.let { value -> ((nowElapsedMs()-value.observedElapsedMs).coerceAtLeast(0)/1000) }) }
                val route = _state.value.route
                if (route != null && route.state in setOf("preview", "active") && expired(route)) {
                    speech.setNavigationToken(null)
                    _state.update { it.copy(route = null, busy = false, needsSync = false,
                        message = "路线期限已到，请重新规划", error = null) }
                    ++generation; job?.cancel()
                }
            }
        }
        load()
    }

    fun load(): Unit = work("正在连接路线服务…", { load() }) { token ->
        val status = api.navigationStatus()
        if (!current(token)) return@work
        _state.update { it.copy(status = status) }
        if (!status.configured) {
            _state.update { it.copy(message = "地图服务尚未配置，请联系维护者；可返回辅助页面", error = null) }
            return@work
        }
        val settings = try { api.getSettings() }
        catch (error: CancellationException) { throw error }
        catch (error: ApiFailure) { if (!error.retryable) throw error else null }
        catch (_: Exception) { null }
        if (!current(token)) return@work
        settings?.let {
            speech.applyPreferences(it.values.speechRate, it.values.speechEnabled)
        }
        val device = deviceId ?: api.registerDevice(RegisterDeviceRequest(installationId(), "Android navigation", appVersion)).deviceId
        if (!current(token)) return@work
        deviceId = device
        val existing = api.currentNavigation(device).route
        if (!current(token)) return@work
        if (existing != null) {
            applyRoute(existing, false, nowElapsedMs())
            if (existing.state == "active") {
                speech.setNavigationToken(null)
                _state.update { it.copy(resumeRequired = true, message = "服务端仍有活动路线，请确认继续或明确结束") }
            }
        }
        else _state.update { it.copy(message = if (status.isDemo) "演示地图：请选择演示起终点，不用于实际出行" else "选择目的地和起点；也可授权后使用当前位置", error = null) }
    }

    fun setCity(value: String) { editInputs { it.copy(city = value.take(64), origin = null, destination = null,
        originCandidates = emptyList(), destinationCandidates = emptyList()) } }
    fun setQuery(origin: Boolean, value: String) { editInputs { if (origin) it.copy(originQuery = value.take(80),
        origin = null, originCandidates = emptyList()) else it.copy(destinationQuery = value.take(80),
        destination = null, destinationCandidates = emptyList()) } }
    private fun editInputs(change: (NavigationUiState) -> NavigationUiState) {
        if (_state.value.route != null) return
        ++generation; job?.cancel(); pendingPlan = null
        _state.update { change(it).copy(busy = false, error = null) }
    }

    fun search(origin: Boolean) {
        if (_state.value.route != null) return
        val value = _state.value
        val query = if (origin) value.originQuery else value.destinationQuery
        if (query.isBlank() || value.city.isBlank()) {
            _state.update { it.copy(error = "请填写城市和搜索关键词") }; return
        }
        work("正在搜索地点…", { search(origin) }) { token ->
            val results = api.searchPlaces(PlaceSearch(query.trim(), value.city.trim()))
            if (current(token)) _state.update { if (origin) it.copy(originCandidates = results.items,
                message = if (results.items.isEmpty()) "没有找到地点，请换关键词或城市" else "请选择一个具体起点")
                else it.copy(destinationCandidates = results.items,
                    message = if (results.items.isEmpty()) "没有找到地点，请换关键词或城市" else "请选择一个具体目的地") }
        }
    }

    fun select(origin: Boolean, place: MapPlace) {
        if (_state.value.route != null) return
        if (origin) { location.cancel(); locationTimeout?.cancel(); ++locationGeneration }
        editInputs { if (origin) it.copy(origin = place, useDeviceOrigin = false, originCandidates = emptyList(),
            fix = null, locationStatus = "unavailable", locationAgeSeconds = null,
            message = "已选择手动起点") else it.copy(destination = place, destinationCandidates = emptyList(), message = "已选择目的地") }
    }

    fun useDeviceOrigin() {
        if (_state.value.status?.isDemo == true) {
            _state.update { it.copy(message = "演示路线使用演示起点，本机定位不会上传") }; return
        }
        editInputs { it.copy(useDeviceOrigin = true, message = "将使用设备定位起点，请刷新并检查精度") }
    }
    fun useManualOrigin() {
        if (_state.value.route != null) return
        location.cancel(); locationTimeout?.cancel(); ++locationGeneration
        editInputs { it.copy(useDeviceOrigin = false, fix = null, locationStatus = "unavailable", locationAgeSeconds = null,
            message = "请选择手动起点") }
    }

    fun locationPermissionDenied() {
        location.cancel(); locationTimeout?.cancel(); ++locationGeneration
        _state.update { it.copy(locationStatus = "permission_required", fix = null,
            message = "未获得定位权限，可重新授权或改用手动起点", error = null) }
    }
    fun refreshLocation() {
        if (!visible || released) return
        location.cancel(); locationTimeout?.cancel()
        val token = ++locationGeneration
        _state.update { it.copy(locationStatus = "locating", message = "正在获取本机定位…", error = null) }
        location.request({ fix -> scope.launch {
            if (!visible || released || token != locationGeneration) return@launch
            locationTimeout?.cancel()
            pendingPlan = null
            val status = fix?.status(nowElapsedMs()) ?: "unavailable"
            _state.update { it.copy(fix = fix, locationStatus = status,
                message = when (status) {
                    "fresh" -> if (it.status?.isDemo == true) "本机定位已刷新，演示模式不上传真实定位" else "定位已刷新；重新预览才会改变路线"
                    "stale" -> "定位已过期，请重试或选手动起点"
                    "inaccurate" -> "定位精度不足，请到信号较好处刷新或选手动起点"
                    else -> "没有取得有效定位，请重试或选手动起点"
                }) }
        } }, { reason -> scope.launch {
            if (visible && !released && token == locationGeneration) {
                locationTimeout?.cancel()
                _state.update { it.copy(locationStatus = reason, fix = null, message = if (reason == "disabled")
                    "系统定位未开启，请开启后刷新；也可选手动起点" else "定位暂不可用，可重试或选手动起点") }
            }
        } })
        locationTimeout = scope.launch {
            delay(20_000)
            if (token == locationGeneration && _state.value.locationStatus == "locating") {
                location.cancel(); ++locationGeneration
                _state.update { it.copy(locationStatus = "unavailable", message = "定位等待超时，请刷新或选手动起点") }
            }
        }
    }

    fun plan() {
        val state = _state.value
        if (state.route != null || state.busy) return
        val origin = if (state.useDeviceOrigin && state.status?.isDemo != true) {
            val fix = state.fix
            if (fix == null || fix.status(nowElapsedMs()) != "fresh") {
                _state.update { it.copy(error = "当前位置已失效或精度不足，请刷新或选择手动起点") }; return
            }
            fix.origin()
        } else state.origin?.let { RouteOrigin(it.point, it.name) }
        val destination = state.destination
        val device = deviceId
        if (origin == null || destination == null || device == null) {
            _state.update { it.copy(error = "请连接服务并选择完整的起终点") }; return
        }
        val request = PlanWalkingRoute(device, origin, destination)
        val key = pendingPlan?.takeIf { it.first == request }?.second ?: UUID.randomUUID().toString()
        pendingPlan = request to key
        work("正在规划步行路线…", { plan() }) { token ->
            val route = api.planRoute(request, key)
            if (current(token)) { pendingPlan = null; applyRoute(route, false, nowElapsedMs()) }
        }
    }

    fun action(action: String) {
        require(action in setOf("confirm", "advance", "repeat"))
        val route = _state.value.route ?: return
        if (_state.value.busy || _state.value.needsSync) return
        if (_state.value.resumeRequired && action != "confirm") return
        speech.setNavigationToken(null)
        val started = nowElapsedMs()
        work("正在更新路线…", { sync() }, true) { token ->
            try {
                val updated = api.routeAction(route.routeId, action, route.revision)
                if (current(token)) applyRoute(updated, true, started)
            } catch (error: ApiFailure) {
                if (error.code == "REVISION_CONFLICT") {
                    val updated = api.getRoute(route.routeId)
                    if (current(token)) {
                        applyRoute(updated, false, started)
                        _state.update { it.copy(message = "进度已同步，请确认当前步骤后再操作") }
                    }
                } else throw error
            }
        }
    }

    fun sync() {
        val route = _state.value.route
        if (route == null) { load(); return }
        val started = nowElapsedMs()
        speech.setNavigationToken(null)
        work("正在同步路线，请勿重复推进…", { sync() }, true) { token ->
            val updated = api.getRoute(route.routeId)
            if (current(token)) applyRoute(updated, false, started)
        }
    }
    fun retry() { if (!_state.value.busy) retryAction?.invoke() ?: sync() }

    fun replan() {
        val fix = _state.value.fix
        cancel("请核对起点并重新预览路线")
        if (fix != null && fix.status(nowElapsedMs()) == "fresh") _state.update {
            it.copy(fix = fix, locationStatus = "fresh", locationAgeSeconds = (nowElapsedMs()-fix.observedElapsedMs).coerceAtLeast(0)/1000) }
    }

    private fun expired(route: NavigationView): Boolean = runCatching {
        !Instant.parse(route.expiresAt).isAfter(nowInstant())
    }.getOrDefault(true)

    private fun applyRoute(route: NavigationView, announce: Boolean, started: Long) {
        require(route.progressMode == "manual" && route.speechPriority == "normal" && !route.accessibilityVerified)
        require(route.steps.isNotEmpty() && route.currentStepIndex in route.steps.indices)
        require(route.state in setOf("preview", "active", "completed", "cancelled"))
        require(route.isDemo == _state.value.status?.isDemo)
        if (expired(route)) throw ApiFailure("ROUTE_EXPIRED", "路线已过期，请重新规划", false)
        val speechToken = "$generation:${route.routeId}:${route.revision}"
        speech.setNavigationToken(if (route.state in setOf("active", "completed")) speechToken else null)
        _state.update { it.copy(route = route, needsSync = false, resumeRequired = false, error = null, speechMessage = null,
            message = when (route.state) {
                "preview" -> if (route.locationState in setOf("stale", "inaccurate", "unavailable"))
                    "起点定位已失效，请刷新定位并重新预览" else "请检查起终点和路线摘要，明确确认后开始"
                "active" -> if (route.locationState in setOf("stale", "inaccurate", "unavailable"))
                    "定位无效，仅支持手动确认步骤；可刷新并重新规划" else "手动导航中，不自动判断到达"
                "completed" -> "步骤已手动确认完成，请核对目的地"
                else -> "路线已结束"
            }) }
        if (announce && route.state in setOf("active", "completed")) {
            val result = speech.speakNavigation(speechToken, route.instruction, started + 5_000)
            _state.update { it.copy(speechMessage = when (result) {
                NavigationSpeechResult.DEFERRED -> "感知提示优先，路线提示仅在仍有效时播报"
                NavigationSpeechResult.MUTED -> "已静音，可随时重复当前指令"
                NavigationSpeechResult.EXPIRED -> "路线语音已过期，请点重复指令"
                NavigationSpeechResult.UNAVAILABLE -> "语音尚未就绪，可由TalkBack读指令或稍后重复"
                else -> null
            }) }
        }
    }

    private fun work(message: String, retry: () -> Unit, uncertain: Boolean = false,
                     block: suspend (Long) -> Unit) {
        if (!visible || !configured || released) return
        job?.cancel()
        val token = ++generation
        retryAction = retry
        _state.update { it.copy(busy = true, message = message, error = null) }
        job = scope.launch {
            try {
                try { block(token) }
                catch (error: ApiFailure) {
                    if (error.code != "BUSY" || !error.retryable || uncertain) throw error
                    _state.update { it.copy(message = "服务繁忙，稍后重试一次；仍可取消") }
                    delay(1_000)
                    if (current(token)) block(token)
                }
            }
            catch (error: CancellationException) { throw error }
            catch (error: Exception) {
                if (current(token)) {
                    speech.setNavigationToken(null)
                    val expired = error is ApiFailure && error.code in setOf("NOT_FOUND", "ROUTE_EXPIRED", "SESSION_CLOSED")
                    _state.update { it.copy(route = if (expired) null else it.route,
                        needsSync = uncertain && !expired, message = if (expired) "路线已失效，请重新规划" else "操作未完成，可恢复后重试或同步",
                        error = (error as? ApiFailure)?.message ?: "网络连接异常，请检查网络后重试") }
                }
            } finally { if (current(token)) _state.update { it.copy(busy = false) } }
        }
    }

    private fun endBestEffort(routeId: String, token: Long) {
        scope.launch(start = CoroutineStart.UNDISPATCHED) {
            withContext(NonCancellable) {
                val ended = withTimeoutOrNull(5_000) {
                    try { api.endRoute(routeId); true }
                    catch (error: CancellationException) { throw error }
                    catch (_: Exception) { false }
                } == true
                if (!released && generation == token) {
                    retryAction = if (ended) null else ({
                        _state.update { it.copy(busy = true, message = "正在重试结束服务端路线…", error = null) }
                        endBestEffort(routeId, generation)
                    })
                    _state.update { it.copy(busy = false,
                        message = if (ended) "导航已结束，可重新规划" else "本机导航已停止，服务端结束待确认",
                        error = if (ended) null else "本机导航已停止，服务端结束未确认；恢复网络后重试结束") }
                }
            }
        }
    }

    fun cancel(message: String = "导航已停止，可重新规划") {
        val route = _state.value.route
        val token = ++generation
        job?.cancel(); job = null
        pendingPlan = null; retryAction = null
        locationTimeout?.cancel(); location.cancel(); ++locationGeneration
        speech.setNavigationToken(null)
        _state.update { it.copy(route = null, busy = false, needsSync = false, resumeRequired = false, fix = null,
            locationStatus = "unavailable", locationAgeSeconds = null, message = message, error = null, speechMessage = null) }
        if (route != null && route.state in setOf("preview", "active")) endBestEffort(route.routeId, token)
    }
    fun leave() { cancel("已离开导航，路线和定位已停止"); visible = false; ticker?.cancel() }
    fun release() { if (!released) { leave(); released = true; scope.cancel() } }
}

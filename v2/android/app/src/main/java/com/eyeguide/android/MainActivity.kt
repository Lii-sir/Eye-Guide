package com.eyeguide.android

import android.Manifest
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Bundle
import android.os.SystemClock
import android.net.Uri
import android.provider.Settings
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.core.content.ContextCompat
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.Lifecycle
import com.eyeguide.android.capture.CameraFrameCapturer
import com.eyeguide.android.network.EyeGuideApiClient
import com.eyeguide.android.session.AssistLifecycle
import com.eyeguide.android.session.AssistSessionController
import com.eyeguide.android.speech.AndroidTtsSpeaker
import com.eyeguide.android.speech.SpeechArbiter
import com.eyeguide.android.location.AndroidLocationReader
import com.eyeguide.android.navigation.NavigationController
import com.eyeguide.android.ui.NavigationScreen
import com.eyeguide.android.ui.EyeGuideScreen
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import java.util.UUID

class MainActivity : ComponentActivity() {
    private var serverUrl: String = "https://localhost:8443"
    private var accessToken: String = ""
    private lateinit var controller: AssistSessionController
    private lateinit var navigation: NavigationController
    private lateinit var speech: SpeechArbiter
    private var showNavigation by mutableStateOf(false)
    private var startAfterPermission = false
    private var locationAfterPermission = false

    private val locationPermissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions()
    ) { grants ->
        val requested = locationAfterPermission
        locationAfterPermission = false
        if (requested && showNavigation && lifecycle.currentState.isAtLeast(Lifecycle.State.STARTED)) {
            if (grants.values.any { it }) navigation.refreshLocation() else navigation.locationPermissionDenied()
        }
    }

    private val cameraPermissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { granted ->
        val requested = startAfterPermission
        startAfterPermission = false
        if (granted && requested && lifecycle.currentState.isAtLeast(Lifecycle.State.STARTED)) {
            controller.startAssist(this)
        } else if (!granted && requested) {
            controller.cameraPermissionDenied()
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        val prefs = getSharedPreferences("eyeguide_local", Context.MODE_PRIVATE)
        val installationId = prefs.getString("installation_id", null)
            ?: UUID.randomUUID().toString().also {
                prefs.edit().putString("installation_id", it).apply()
            }

        val apiClient = EyeGuideApiClient(
            baseUrlProvider = { serverUrl },
            tokenProvider = { accessToken },
        )
        speech = SpeechArbiter(AndroidTtsSpeaker(this)) { SystemClock.elapsedRealtime() }
        navigation = NavigationController(apiClient, AndroidLocationReader(this), speech,
            { installationId }, BuildConfig.VERSION_NAME, nowElapsedMs = { SystemClock.elapsedRealtime() })
        controller = AssistSessionController(
            apiClient = apiClient,
            capturer = CameraFrameCapturer(this),
            speaker = speech,
            installationIdProvider = { installationId },
        )

        setContent {
            MaterialTheme {
                val uiState by controller.state.collectAsStateWithLifecycle()
                val navState by navigation.state.collectAsStateWithLifecycle()
                val muted by speech.mutedState.collectAsStateWithLifecycle()
                var urlInput by remember { mutableStateOf(serverUrl) }
                var tokenInput by remember { mutableStateOf(accessToken) }
                var configApplied by remember { mutableStateOf(false) }
                var configError by remember { mutableStateOf<String?>(null) }

                // 前台感知/导航/定位操作保持唤醒；后台与停止立即释放。
                val awake = uiState.shouldKeepScreenOn || showNavigation &&
                    (navState.active || navState.preview || navState.busy || navState.locationStatus == "locating")
                LaunchedEffect(awake) {
                    if (awake) {
                        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                    } else {
                        window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                    }
                }

                if (showNavigation) {
                    NavigationScreen(navState, muted, uiState.lastStatusText, uiState.shouldCaptureAndUpload,
                        onCity = { navigation.setCity(it); prefs.edit().putString("navigation_city", it).apply() },
                        onQuery = navigation::setQuery, onSearch = navigation::search, onSelect = navigation::select,
                        onUseLocation = {
                            navigation.useDeviceOrigin()
                            if (navState.status?.isDemo == false) requestLocationAndRefresh()
                        }, onManualOrigin = navigation::useManualOrigin, onRefreshLocation = { requestLocationAndRefresh() },
                        onLocationSettings = { startActivity(Intent(Settings.ACTION_LOCATION_SOURCE_SETTINGS)) },
                        onAppSettings = { startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:$packageName"))) },
                        onPlan = navigation::plan, onAction = navigation::action, onRetry = navigation::retry,
                        onReplan = navigation::replan, onCancel = { navigation.cancel() },
                        onBack = { locationAfterPermission = false; navigation.leave(); showNavigation = false },
                        onStopAll = { stopAll(); showNavigation = false },
                        onStartAssist = { requestCameraAndStart() }, onMute = controller::toggleMute,
                        onAutomatic = { navigation.chooseAutomatic(it, acknowledged = it) })
                } else {

                EyeGuideScreen(
                    state = uiState,
                    serverUrl = urlInput,
                    accessToken = tokenInput,
                    configApplied = configApplied,
                    configError = configError,
                    onServerUrlChange = { urlInput = it; configApplied = false; configError = null },
                    onAccessTokenChange = { tokenInput = it; configApplied = false; configError = null },
                    onSaveConfig = {
                        val url = urlInput.trim().toHttpUrlOrNull()
                        if (url == null || url.scheme != "https" || url.username.isNotEmpty() ||
                            url.password.isNotEmpty() || url.query != null || url.fragment != null ||
                            tokenInput.isBlank()) {
                            configApplied = false
                            configError = "请填写 HTTPS 服务地址和有效访问令牌；地址不能包含凭据、查询参数或片段"
                        } else {
                            navigation.leave() // 先用旧配置尽力结束旧路线，再替换凭据。
                            serverUrl = url.toString().trimEnd('/')
                            accessToken = tokenInput.trim()
                            configApplied = true
                            configError = null
                            controller.markSignedIn()
                            navigation.configure(prefs.getString("navigation_city", "北京市") ?: "北京市")
                        }
                    },
                    onStartClick = { requestCameraAndStart() },
                    onStopClick = {
                        stopAll()
                    },
                    onToggleMute = { controller.toggleMute() },
                    onOpenNavigation = { showNavigation = true; navigation.enter() },
                    navigationMessage = navState.error?.takeIf { it.contains("服务端结束未确认") },
                    isMuted = muted,
                )
                }
            }
        }
    }

    private fun requestCameraAndStart() {
        val granted = ContextCompat.checkSelfPermission(this, Manifest.permission.CAMERA) ==
            PackageManager.PERMISSION_GRANTED
        if (granted) {
            controller.startAssist(this)
        } else {
            startAfterPermission = true
            cameraPermissionLauncher.launch(Manifest.permission.CAMERA)
        }
    }

    private fun requestLocationAndRefresh() {
        if (!showNavigation || !lifecycle.currentState.isAtLeast(Lifecycle.State.STARTED)) return
        val granted = listOf(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION).any {
            ContextCompat.checkSelfPermission(this, it) == PackageManager.PERMISSION_GRANTED }
        if (granted) navigation.refreshLocation()
        else {
            locationAfterPermission = true
            locationPermissionLauncher.launch(arrayOf(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION))
        }
    }

    private fun stopAll() {
        startAfterPermission = false
        locationAfterPermission = false
        navigation.leave()
        controller.stopAssist("user_stop")
        speech.stopAll()
    }

    override fun onStop() {
        startAfterPermission = false
        locationAfterPermission = false
        navigation.leave()
        showNavigation = false
        speech.stopAll()
        window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        super.onStop()
        // P0 约束：进入后台或锁屏立即停止采集、播报与连接，返回后由用户主动重新开始。
        val current = controller.state.value.lifecycle
        if (current == AssistLifecycle.STARTING || current == AssistLifecycle.RUNNING) {
            controller.stopAssist("app_background")
        }
    }

    override fun onDestroy() {
        super.onDestroy()
        navigation.release()
        controller.release()
    }
}

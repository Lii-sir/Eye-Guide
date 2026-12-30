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
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.Composable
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
import com.eyeguide.android.ui.theme.EyeGuideTheme
import com.eyeguide.android.auth.*
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import java.util.UUID
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json

class MainActivity : ComponentActivity() {
    private var serverUrl: String = "https://localhost:8443"
    private var accessToken: String = ""
    private var tokenInput by mutableStateOf("")
    private var developerReady by mutableStateOf(false)
    private lateinit var authentication: OidcSession
    private lateinit var loginProvider: AppAuthLoginProvider
    private lateinit var controller: AssistSessionController
    private lateinit var capturer: CameraFrameCapturer
    private lateinit var navigation: NavigationController
    private lateinit var speech: SpeechArbiter
    private var activeTab by mutableStateOf("assist")
    private var showSpeechDiagnostics by mutableStateOf(false)
    private val speechDiagnosticJson = Json { encodeDefaults = true }
    private var startAfterPermission = false
    private var locationAfterPermission = false
    private val loginLauncher = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) {
        if (::loginProvider.isInitialized) loginProvider.onBrowserResult(it.data)
    }

    private val locationPermissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions()
    ) { grants ->
        val requested = locationAfterPermission
        locationAfterPermission = false
        if (requested && activeTab == "navigate" && lifecycle.currentState.isAtLeast(Lifecycle.State.STARTED)) {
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
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)

        val prefs = getSharedPreferences("eyeguide_local", Context.MODE_PRIVATE)
        serverUrl = prefs.getString("backend_url", serverUrl) ?: serverUrl
        val installationId = prefs.getString("installation_id", null)
            ?: UUID.randomUUID().toString().also {
                prefs.edit().putString("installation_id", it).apply()
            }

        val apiClient = EyeGuideApiClient(
            baseUrlProvider = { serverUrl },
            tokenProvider = { if (::authentication.isInitialized) authentication.accessToken() ?:
                accessToken.takeIf { BuildConfig.DEBUG && it.isNotBlank() } else null },
        )
        speech = SpeechArbiter(AndroidTtsSpeaker(this)) { SystemClock.elapsedRealtime() }
        navigation = NavigationController(apiClient, AndroidLocationReader(this), speech,
            { installationId }, BuildConfig.VERSION_NAME, nowElapsedMs = { SystemClock.elapsedRealtime() })
        capturer = CameraFrameCapturer(this)
        controller = AssistSessionController(
            apiClient = apiClient,
            capturer = capturer,
            speaker = speech,
            installationIdProvider = { installationId },
            speechDiagnostics = speech.diagnostics,
        )
        loginProvider = AppAuthLoginProvider(this) { loginLauncher.launch(it) }
        authentication = OidcSession(loginProvider, IdentityProbe { config, candidate ->
            try { apiClient.verifyLoginToken(config.apiBase, candidate) }
            catch (error: Exception) {
                if (error is kotlinx.coroutines.CancellationException) throw error
                val tls = generateSequence<Throwable>(error) { it.cause }.take(8)
                    .any { it is javax.net.ssl.SSLException }
                val code = if (tls) "BACKEND_TLS_FAILED" else when (error) {
                    is com.eyeguide.android.network.ApiFailure -> "BACKEND_HTTP_REJECTED"
                    is kotlinx.serialization.SerializationException -> "BACKEND_SCHEMA_INVALID"
                    else -> "BACKEND_VERIFY_FAILED"
                }
                throw OidcLoginFailure(code)
            }
        }, onCredentialsLost = {
            stopAll(); activeTab = "assist"; controller.markSignedOut()
            accessToken = ""; tokenInput = ""; developerReady = false
        }, onAuthenticated = { refreshed ->
            if (refreshed) controller.accessTokenRenewed(this)
            else {
                controller.markSignedIn()
                navigation.configure(prefs.getString("navigation_city", "北京市") ?: "北京市")
            }
        }, nowMs = { SystemClock.elapsedRealtime() })

        setContent {
            EyeGuideTheme {
                val uiState by controller.state.collectAsStateWithLifecycle()
                val navState by navigation.state.collectAsStateWithLifecycle()
                val loginState by authentication.state.collectAsStateWithLifecycle()
                val muted by speech.mutedState.collectAsStateWithLifecycle()
                var urlInput by remember { mutableStateOf(serverUrl) }
                val configApplied = loginState.signedIn || BuildConfig.DEBUG && developerReady
                var issuerInput by remember { mutableStateOf(prefs.getString("oidc_issuer", "") ?: "") }
                var configError by remember { mutableStateOf<String?>(null) }
                var showCameraPreview by remember {
                    mutableStateOf(prefs.getBoolean("show_camera_preview", true))
                }
                val isAssistActive = uiState.lifecycle == AssistLifecycle.STARTING ||
                    uiState.lifecycle == AssistLifecycle.RUNNING

                // 前台感知/导航/定位操作保持唤醒；后台与停止立即释放。
                val awake = uiState.shouldKeepScreenOn || activeTab == "navigate" &&
                    (navState.active || navState.preview || navState.busy || navState.locationStatus == "locating")
                LaunchedEffect(awake) {
                    if (awake) {
                        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                    } else {
                        window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                    }
                }

                val onSaveDevConfig: () -> Unit = {
                    val url = urlInput.trim().toHttpUrlOrNull()
                    if (url == null || url.scheme != "https" || url.username.isNotEmpty() ||
                        url.password.isNotEmpty() || url.query != null || url.fragment != null ||
                        tokenInput.isBlank()) {
                        developerReady = false
                        configError = "请填写 HTTPS 服务地址和有效访问令牌；地址不能包含凭据、查询参数或片段"
                    } else {
                        val supplied = tokenInput.trim()
                        authentication.signOut(false)
                        navigation.leave() // 先用旧配置尽力结束旧路线，再替换凭据。
                        serverUrl = url.toString().trimEnd('/')
                        accessToken = supplied; tokenInput = supplied
                        developerReady = true
                        prefs.edit().putString("backend_url", serverUrl).apply()
                        configError = null
                        controller.markSignedIn()
                        navigation.configure(prefs.getString("navigation_city", "北京市") ?: "北京市")
                    }
                }

                val authPanelContent: @Composable () -> Unit = {
                    LoginPanel(
                        if (BuildConfig.DEBUG && developerReady) {
                            loginState.copy(message = "开发联调凭据已应用；正式登录请使用浏览器")
                        } else {
                            loginState
                        },
                        urlInput, issuerInput, configError,
                        onBackend = { urlInput = it; developerReady = false; configError = null },
                        onIssuer = { issuerInput = it; developerReady = false; configError = null },
                        onLogin = {
                            try {
                                val config = OidcLoginConfig(issuerInput.trim().trimEnd('/'), urlInput.trim().trimEnd('/'))
                                authentication.signIn(config)
                                serverUrl = config.apiBase
                                prefs.edit().putString("oidc_issuer", config.issuer).putString("backend_url", config.apiBase).apply()
                                configError = null
                            } catch (_: Exception) { configError = "请填写维护者提供的HTTPS辅助服务与身份服务地址" }
                        },
                        onLogout = { authentication.signOut() },
                        onCancel = { authentication.signOut(false) },
                    )
                }

                val showDevCreds = BuildConfig.DEBUG && !loginState.signedIn && loginState.status != "signing_in"

                if (!configApplied && !isAssistActive) {
                    androidx.compose.material3.Surface(
                        color = androidx.compose.material3.MaterialTheme.colorScheme.background,
                    ) {
                        com.eyeguide.android.ui.OnboardingScreen(
                            serverUrl = urlInput,
                            accessToken = tokenInput,
                            configApplied = configApplied,
                            configError = configError,
                            onServerUrlChange = { urlInput = it; developerReady = false; configError = null },
                            onAccessTokenChange = { tokenInput = it; developerReady = false; configError = null },
                            onSaveConfig = onSaveDevConfig,
                            showDevelopmentCredentials = showDevCreds,
                            authenticationContent = authPanelContent,
                        )
                    }
                } else {
                    val switchTab: (String) -> Unit = { next ->
                        if (next != activeTab) {
                            showSpeechDiagnostics = false
                            speech.stopControlled()
                            if (activeTab == "navigate") {
                                locationAfterPermission = false
                                navigation.leave()
                            }
                            activeTab = next
                            if (next == "navigate") {
                                navigation.enter()
                            }
                        }
                    }

                    androidx.compose.foundation.layout.Column(
                        modifier = androidx.compose.ui.Modifier.fillMaxSize(),
                    ) {
                        androidx.compose.material3.Surface(
                            modifier = androidx.compose.ui.Modifier.weight(1f),
                            color = androidx.compose.material3.MaterialTheme.colorScheme.background,
                        ) {
                            when (activeTab) {
                                "navigate" -> NavigationScreen(
                                    navState, muted, uiState.lastStatusText, uiState.shouldCaptureAndUpload,
                                    onCity = { navigation.setCity(it); prefs.edit().putString("navigation_city", it).apply() },
                                    onQuery = navigation::setQuery, onSearch = navigation::search, onSelect = navigation::select,
                                    onUseLocation = {
                                        navigation.useDeviceOrigin()
                                        if (navState.status?.isDemo == false) requestLocationAndRefresh()
                                    },
                                    onManualOrigin = navigation::useManualOrigin,
                                    onRefreshLocation = { requestLocationAndRefresh() },
                                    onLocationSettings = { startActivity(Intent(Settings.ACTION_LOCATION_SOURCE_SETTINGS)) },
                                    onAppSettings = { startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:$packageName"))) },
                                    onPlan = navigation::plan, onAction = navigation::action, onRetry = navigation::retry,
                                    onReplan = navigation::replan, onCancel = { navigation.cancel() },
                                    onBack = { switchTab("assist") },
                                    onStopAll = { stopAll(); activeTab = "assist" },
                                    onStartAssist = { requestCameraAndStart() }, onMute = controller::toggleMute,
                                    onAutomatic = { navigation.chooseAutomatic(it, acknowledged = it) },
                                    embeddedInTabs = true,
                                )

                                "settings" -> com.eyeguide.android.ui.SettingsScreen(
                                    state = uiState,
                                    showCameraPreview = showCameraPreview,
                                    onToggleCameraPreview = { enabled ->
                                        showCameraPreview = enabled
                                        prefs.edit().putBoolean("show_camera_preview", enabled).apply()
                                    },
                                    serverUrl = urlInput,
                                    accessToken = tokenInput,
                                    configApplied = configApplied,
                                    configError = configError,
                                    onServerUrlChange = { urlInput = it; developerReady = false; configError = null },
                                    onAccessTokenChange = { tokenInput = it; developerReady = false; configError = null },
                                    onSaveConfig = onSaveDevConfig,
                                    showDevelopmentCredentials = showDevCreds,
                                    authenticationContent = authPanelContent,
                                    onOpenSpeechDiagnostics = if (BuildConfig.DEBUG) ({ showSpeechDiagnostics = true }) else null,
                                    onStopAll = { stopAll(); activeTab = "assist" },
                                )

                                else -> EyeGuideScreen(
                                    state = uiState,
                                    configApplied = configApplied,
                                    showCameraPreview = showCameraPreview,
                                    onToggleCameraPreview = {
                                        val next = !showCameraPreview
                                        showCameraPreview = next
                                        prefs.edit().putBoolean("show_camera_preview", next).apply()
                                    },
                                    onStartClick = { requestCameraAndStart() },
                                    onStopClick = { stopAll() },
                                    onToggleMute = { controller.toggleMute() },
                                    navigationMessage = navState.error?.takeIf { it.contains("服务端结束未确认") },
                                    isMuted = muted,
                                    onAttachPreviewSurface = { surfaceProvider ->
                                        capturer.setPreviewSurfaceProvider(surfaceProvider)
                                    },
                                )
                            }
                        }

                        if (BuildConfig.DEBUG && showSpeechDiagnostics && activeTab == "settings") {
                            com.eyeguide.android.ui.SpeechDiagnosticsDialog(speech,
                                allowProbe = !isAssistActive && navState.route == null,
                                onSave = { snapshot -> runCatching {
                                    java.io.File(filesDir, "speech-diagnostics.json").writeText(
                                        speechDiagnosticJson.encodeToString(snapshot))
                                    true
                                }.getOrDefault(false) },
                                onClose = { speech.stopControlled(); showSpeechDiagnostics = false })
                        }
                        com.eyeguide.android.ui.components.EyeGuideBottomNavBar(
                            items = listOf(
                                com.eyeguide.android.ui.components.EyeGuideNavTabItem(
                                    id = "assist",
                                    label = "避障",
                                    icon = com.eyeguide.android.ui.components.EyeGuideIcons.Shield,
                                    showActiveDot = uiState.shouldCaptureAndUpload,
                                ),
                                com.eyeguide.android.ui.components.EyeGuideNavTabItem(
                                    id = "navigate",
                                    label = "导航",
                                    icon = com.eyeguide.android.ui.components.EyeGuideIcons.Navigation,
                                    showActiveDot = navState.active,
                                ),
                                com.eyeguide.android.ui.components.EyeGuideNavTabItem(
                                    id = "settings",
                                    label = "设置",
                                    icon = com.eyeguide.android.ui.components.EyeGuideIcons.Sliders,
                                ),
                            ),
                            selectedId = activeTab,
                            onSelect = switchTab,
                        )
                    }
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
        if (activeTab != "navigate" || !lifecycle.currentState.isAtLeast(Lifecycle.State.STARTED)) return
        val granted = listOf(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION).any {
            ContextCompat.checkSelfPermission(this, it) == PackageManager.PERMISSION_GRANTED }
        if (granted) navigation.refreshLocation()
        else {
            locationAfterPermission = true
            locationPermissionLauncher.launch(arrayOf(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION))
        }
    }

    private fun stopAll() {
        showSpeechDiagnostics = false
        startAfterPermission = false
        locationAfterPermission = false
        navigation.leave()
        controller.stopAssist("user_stop")
        speech.stopAll()
    }

    override fun onStop() {
        showSpeechDiagnostics = false
        if (::authentication.isInitialized) authentication.foreground(false)
        startAfterPermission = false
        locationAfterPermission = false
        navigation.leave()
        activeTab = "assist"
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
        if (::authentication.isInitialized) authentication.release()
        navigation.release()
        controller.release()
    }

    override fun onStart() {
        super.onStart()
        if (::authentication.isInitialized) authentication.foreground(true)
    }
}

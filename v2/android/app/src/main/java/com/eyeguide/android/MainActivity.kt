package com.eyeguide.android

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.os.Bundle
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
import com.eyeguide.android.ui.EyeGuideScreen
import java.util.UUID

class MainActivity : ComponentActivity() {
    private var serverUrl: String = "https://127.0.0.1:8000"
    private var accessToken: String = ""
    private lateinit var controller: AssistSessionController
    private var startAfterPermission = false

    private val cameraPermissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { granted ->
        val requested = startAfterPermission
        startAfterPermission = false
        if (granted && requested && lifecycle.currentState.isAtLeast(Lifecycle.State.STARTED)) {
            controller.startAssist(this)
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
        controller = AssistSessionController(
            apiClient = apiClient,
            capturer = CameraFrameCapturer(this),
            speaker = AndroidTtsSpeaker(this),
            installationIdProvider = { installationId },
        )

        setContent {
            MaterialTheme {
                val uiState by controller.state.collectAsStateWithLifecycle()
                var urlInput by remember { mutableStateOf(serverUrl) }
                var tokenInput by remember { mutableStateOf(accessToken) }

                // 按 P0 约束：仅在 STARTING/RUNNING 时保持屏幕常亮，其余状态立刻释放。
                LaunchedEffect(uiState.shouldKeepScreenOn) {
                    if (uiState.shouldKeepScreenOn) {
                        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                    } else {
                        window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                    }
                }

                EyeGuideScreen(
                    state = uiState,
                    serverUrl = urlInput,
                    accessToken = tokenInput,
                    onServerUrlChange = { urlInput = it },
                    onAccessTokenChange = { tokenInput = it },
                    onSaveConfig = {
                        serverUrl = urlInput.trim()
                        accessToken = tokenInput.trim()
                        if (serverUrl.isNotEmpty() && accessToken.isNotEmpty()) {
                            controller.markSignedIn()
                        }
                    },
                    onStartClick = { requestCameraAndStart() },
                    onStopClick = {
                        startAfterPermission = false
                        controller.stopAssist("user_stop")
                    },
                    onToggleMute = { controller.toggleMute() },
                )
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

    override fun onStop() {
        startAfterPermission = false
        super.onStop()
        // P0 约束：进入后台或锁屏立即停止采集、播报与连接，返回后由用户主动重新开始。
        val current = controller.state.value.lifecycle
        if (current == AssistLifecycle.STARTING || current == AssistLifecycle.RUNNING) {
            controller.stopAssist("app_background")
        }
    }

    override fun onDestroy() {
        super.onDestroy()
        controller.release()
    }
}

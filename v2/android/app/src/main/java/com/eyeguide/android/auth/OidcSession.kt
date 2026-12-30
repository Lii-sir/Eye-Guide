package com.eyeguide.android.auth

import java.net.URI
import java.io.IOException
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.*
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

data class OidcLoginConfig(val issuer: String, val apiBase: String,
    val clientId: String = "eyeguide-android",
    val redirectUri: String = "com.eyeguide.android:/oauth2redirect",
    val logoutRedirectUri: String = "com.eyeguide.android:/logout") {
    init {
        for (value in listOf(issuer, apiBase)) {
            val uri = URI(value)
            require(uri.scheme == "https" && !uri.host.isNullOrBlank() && uri.rawUserInfo == null &&
                uri.rawQuery == null && uri.rawFragment == null)
        }
        require(clientId.isNotBlank() && redirectUri == "com.eyeguide.android:/oauth2redirect" &&
            logoutRedirectUri == "com.eyeguide.android:/logout")
    }
}

/** 敏感值仅内存；拒绝data class自动toString暴露令牌。 */
class LoginTokens(val accessToken: String, val refreshToken: String?, val validForMs: Long) {
    override fun toString() = "LoginTokens([REDACTED])"
}

/** 只携带固定诊断码；不把SDK/网络异常原文、URL或令牌显示到界面。 */
class OidcLoginFailure(val diagnosticCode: String) : IOException("身份授权未完成") {
    init { require(diagnosticCode.matches(Regex("[A-Z0-9_]{1,64}"))) }
}

interface OidcLoginProvider {
    suspend fun authorize(config: OidcLoginConfig): LoginTokens
    suspend fun refresh(config: OidcLoginConfig, refreshToken: String): LoginTokens
    suspend fun revoke(config: OidcLoginConfig, refreshToken: String)
    fun openBrowserLogout(config: OidcLoginConfig)
    fun cancelAuthorization()
    fun release()
}

fun interface IdentityProbe { suspend fun userId(config: OidcLoginConfig, accessToken: String): String }
data class LoginUiState(val status: String = "signed_out", val message: String = "请通过身份服务登录") {
    val signedIn get() = status in setOf("signed_in", "refreshing")
}

/** AppAuth负责协议；此核心只管理生命周期、前台续期和退出代次，不保存账号密码/令牌文件。 */
class OidcSession(
    private val provider: OidcLoginProvider, private val probe: IdentityProbe,
    private val onCredentialsLost: () -> Unit, private val onAuthenticated: (Boolean) -> Unit,
    dispatcher: CoroutineDispatcher = Dispatchers.Main.immediate,
    private val nowMs: () -> Long = { System.nanoTime()/1_000_000 },
    private val authorizationTimeoutMs: Long = 180_000,
) {
    private val scope = CoroutineScope(SupervisorJob()+dispatcher)
    private val _state = MutableStateFlow(LoginUiState())
    val state: StateFlow<LoginUiState> = _state.asStateFlow()
    private var generation = 0L
    private var config: OidcLoginConfig? = null
    private var tokens: LoginTokens? = null
    private var expires = 0L
    private var userId: String? = null
    private var foreground = true
    private var released = false
    private var operation: Job? = null
    private var timer: Job? = null
    private val refreshing = Mutex()

    fun accessToken(): String? = tokens?.accessToken?.takeIf { !released && nowMs() < expires }

    private suspend fun discard(config: OidcLoginConfig, value: LoginTokens) {
        val refresh = value.refreshToken ?: return
        withContext(NonCancellable) { withTimeoutOrNull(10_000) { runCatching { provider.revoke(config, refresh) } } }
    }

    private fun clear() {
        ++generation
        timer?.cancel(); operation?.cancel()
        provider.cancelAuthorization()
        onCredentialsLost() // 先停止旧流/语音，再丢弃本机凭据。
        tokens = null; expires = 0; userId = null
    }

    fun signIn(value: OidcLoginConfig) {
        if (released) return
        clear(); config = value
        val token = generation
        _state.value = LoginUiState("signing_in", "将在系统浏览器中登录；App不收集账号密码")
        operation = scope.launch {
            var candidate: LoginTokens? = null
            try {
                // 外部浏览器可能停在证书/网络页面；到期撤销本次等待，允许用户重新登录。
                candidate = withTimeout(authorizationTimeoutMs) { provider.authorize(value) }
                if (token != generation || released) { discard(value, candidate); return@launch }
                require(candidate.accessToken.isNotBlank() && candidate.validForMs in 5_001..3_600_000)
                val verifiedUser = probe.userId(value, candidate.accessToken)
                if (token != generation || released) { discard(value, candidate); return@launch }
                require(verifiedUser.isNotBlank())
                tokens = candidate; expires = nowMs()+candidate.validForMs; userId = verifiedUser
                _state.value = LoginUiState("signed_in", "已登录，可开始辅助；重启应用后需要重新登录")
                onAuthenticated(false); schedule()
            } catch (_: TimeoutCancellationException) {
                if (token == generation && !released) {
                    clear(); _state.value = LoginUiState(message = "浏览器登录等待超时，已取消本次授权；请检查浏览器后重试")
                }
                candidate?.let { discard(value, it) }
            } catch (error: CancellationException) {
                candidate?.let { discard(value, it) }; throw error
            } catch (error: Exception) {
                if (token == generation && !released) {
                    val code = (error as? OidcLoginFailure)?.diagnosticCode ?:
                        if (candidate != null) "BACKEND_VERIFY_FAILED" else "AUTHORIZATION_FAILED"
                    clear(); _state.value = LoginUiState(message = "登录未完成，请重试（$code）")
                }
                candidate?.let { discard(value, it) }
            }
        }
    }

    private fun schedule() {
        timer?.cancel()
        if (!foreground || tokens == null || released) return
        val hasRefresh = tokens?.refreshToken != null
        timer = scope.launch {
            delay((if (hasRefresh) (expires-nowMs())*3/5 else expires-nowMs()).coerceAtLeast(1_000))
            if (hasRefresh) operation = scope.launch { refreshNow() } else {
                clear(); _state.value = LoginUiState(message = "登录已过期，请重新登录")
            }
        }
    }

    suspend fun refreshNow() {
      val expected = tokens
      refreshing.withLock {
        if (tokens !== expected) return@withLock
        val value = config ?: return@withLock
        val old = tokens ?: return@withLock
        val refresh = old.refreshToken ?: return@withLock
        val token = generation
        _state.value = LoginUiState("refreshing", "正在更新登录授权")
        var candidate: LoginTokens? = null
        try {
            candidate = provider.refresh(value, refresh)
            if (token != generation || released) { discard(value, candidate); return@withLock }
            require(candidate.accessToken.isNotBlank() && candidate.validForMs in 5_001..3_600_000)
            require(probe.userId(value, candidate.accessToken) == userId)
            if (token != generation || released) { discard(value, candidate); return@withLock }
            tokens = candidate; expires = nowMs()+candidate.validForMs
            _state.value = LoginUiState("signed_in", "登录授权已更新")
            onAuthenticated(true); schedule()
        } catch (error: CancellationException) {
            candidate?.let { discard(value, it) }; throw error
        } catch (_: Exception) {
            if (token == generation && !released) {
                clear(); _state.value = LoginUiState(message = "无法更新授权，辅助已停止，请重新登录")
            }
            candidate?.let { discard(value, it) }
        }
      }
    }

    fun foreground(value: Boolean) {
        foreground = value
        if (!value) timer?.cancel()
        else if (tokens != null) {
            if (nowMs() >= expires) {
                if (tokens?.refreshToken != null) operation = scope.launch { refreshNow() }
                else { clear(); _state.value = LoginUiState(message = "登录已过期，请重新登录") }
            } else schedule()
        }
    }

    fun signOut(openBrowser: Boolean = true) {
        val old = tokens; val value = config
        clear(); config = null
        _state.value = LoginUiState(message = "本机已退出，身份服务退出由浏览器确认")
        // 用户仍在前台时立即发起浏览器退出，不等待网络撤销后再从后台弹出浏览器。
        if (!released && foreground && openBrowser && value != null) {
            runCatching { provider.openBrowserLogout(value) }.onFailure {
                _state.value = LoginUiState(message = "本机已退出，身份服务退出未确认；可恢复网络后重新登录")
            }
        }
        scope.launch {
            if (value != null && old != null) discard(value, old)
        }
    }

    fun release() {
        if (released) return
        clear(); released = true; config = null
        provider.release(); scope.cancel()
    }
}

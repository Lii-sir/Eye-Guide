package com.eyeguide.android.auth

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.SystemClock
import java.io.IOException
import java.net.URI
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException
import kotlinx.coroutines.*
import net.openid.appauth.*
import okhttp3.*

/** 原生壳：AppAuth处理state/nonce/PKCE与外部浏览器；没有WebView、口令字段或client_secret。 */
class AppAuthLoginProvider(context: Context, private val launchBrowser: (Intent) -> Unit) : OidcLoginProvider {
    private val service = AuthorizationService(context)
    private val http = OkHttpClient.Builder().followRedirects(false).followSslRedirects(false)
        .callTimeout(java.time.Duration.ofSeconds(15)).build()
    private var pending: CompletableDeferred<AuthorizationResponse>? = null
    private var requestKind: String? = null
    private var expectedState: String? = null
    private var expectedRedirect: Uri? = null
    private var cached: Pair<OidcLoginConfig, AuthorizationServiceConfiguration>? = null

    private fun failure(stage: String, error: AuthorizationException?): OidcLoginFailure {
        val code = if (error == null) "INVALID_RESPONSE" else "${error.type}_${error.code}"
        return OidcLoginFailure("${stage}_$code")
    }

    private fun secure(value: String) {
        val uri = URI(value)
        require(uri.scheme == "https" && !uri.host.isNullOrBlank() && uri.rawUserInfo == null && uri.rawFragment == null)
    }

    private suspend fun discover(config: OidcLoginConfig): AuthorizationServiceConfiguration {
        cached?.takeIf { it.first == config }?.let { return it.second }
        val result = suspendCancellableCoroutine<AuthorizationServiceConfiguration> { continuation ->
            AuthorizationServiceConfiguration.fetchFromIssuer(Uri.parse(config.issuer)) { value, error ->
                if (continuation.isActive) {
                    if (value != null && error == null) continuation.resume(value)
                    else continuation.resumeWithException(failure("DISCOVERY", error))
                }
            }
        }
        require(result.discoveryDoc?.issuer == config.issuer)
        listOfNotNull(result.authorizationEndpoint, result.tokenEndpoint, result.endSessionEndpoint)
            .forEach { secure(it.toString()) }
        cached = config to result
        return result
    }

    override suspend fun authorize(config: OidcLoginConfig): LoginTokens {
        check(requestKind == null) { "浏览器授权尚未结束" }
        val discovery = discover(config)
        val request = AuthorizationRequest.Builder(discovery, config.clientId, ResponseTypeValues.CODE, Uri.parse(config.redirectUri))
            .setScopes("openid").setCodeVerifier(CodeVerifierUtil.generateRandomCodeVerifier()).build()
        val wait = CompletableDeferred<AuthorizationResponse>()
        pending = wait; requestKind = "login"; expectedState = request.state; expectedRedirect = request.redirectUri
        try {
            launchBrowser(service.getAuthorizationRequestIntent(request))
            val response = wait.await()
            return token(response.createTokenExchangeRequest(), null)
        } finally {
            if (pending === wait) cancelAuthorization()
        }
    }

    /** ActivityResult进入此处；取消/旧返回无法完成新的授权请求。 */
    fun onBrowserResult(intent: Intent?) {
        val response = intent?.let { AuthorizationResponse.fromIntent(it) }
        // 已取消旧请求的迟到回调不能撤销当前新请求。
        if (response != null && (response.state != expectedState || response.request.redirectUri != expectedRedirect)) return
        val kind = requestKind
        requestKind = null
        if (kind != "login") return
        val wait = pending ?: return
        pending = null
        if (intent != null && response != null && response.state == expectedState && response.request.redirectUri == expectedRedirect &&
            AuthorizationException.fromIntent(intent) == null) wait.complete(response)
        else wait.completeExceptionally(failure("CALLBACK", intent?.let { AuthorizationException.fromIntent(it) }))
        expectedState = null; expectedRedirect = null
    }

    private suspend fun token(request: TokenRequest, previousRefresh: String?): LoginTokens {
        val started = SystemClock.elapsedRealtime()
        return suspendCancellableCoroutine { continuation ->
            service.performTokenRequest(request) { value, error ->
                if (!continuation.isActive && value?.refreshToken != null) {
                    // 取消只能结束业务等待，OP可能已经轮换了令牌；撤销迟到的新refresh，不恢复UI。
                    runCatching { revokeRequest(request.configuration, request.clientId, value.refreshToken!!) }.getOrNull()?.let { cleanup ->
                        http.newCall(cleanup).enqueue(object : Callback {
                            override fun onFailure(call: Call, error: IOException) = Unit
                            override fun onResponse(call: Call, response: Response) { response.close() }
                        })
                    }
                }
                if (continuation.isActive) {
                    if (value?.accessToken != null && value.accessTokenExpirationTime != null && error == null) {
                        val remaining = value.accessTokenExpirationTime!!-System.currentTimeMillis()-
                            (SystemClock.elapsedRealtime()-started)-1_000
                        continuation.resume(LoginTokens(value.accessToken!!, value.refreshToken ?: previousRefresh, remaining))
                    } else continuation.resumeWithException(failure("TOKEN", error))
                }
            }
        }
    }

    override suspend fun refresh(config: OidcLoginConfig, refreshToken: String): LoginTokens {
        val request = TokenRequest.Builder(discover(config), config.clientId)
            .setGrantType(GrantTypeValues.REFRESH_TOKEN).setRefreshToken(refreshToken).build()
        return token(request, refreshToken)
    }

    override suspend fun revoke(config: OidcLoginConfig, refreshToken: String) {
        val request = revokeRequest(discover(config), config.clientId, refreshToken)
        suspendCancellableCoroutine<Unit> { continuation ->
            val call = http.newCall(request)
            continuation.invokeOnCancellation { call.cancel() }
            call.enqueue(object : Callback {
                override fun onFailure(call: Call, error: IOException) {
                    if (continuation.isActive) continuation.resumeWithException(IOException("撤销未确认"))
                }
                override fun onResponse(call: Call, response: Response) {
                    response.use {
                        if (continuation.isActive) {
                            if (it.isSuccessful) continuation.resume(Unit)
                            else continuation.resumeWithException(IOException("撤销未确认"))
                        }
                    }
                }
            })
        }
    }

    private fun revokeRequest(discovery: AuthorizationServiceConfiguration, clientId: String, refreshToken: String): Request {
        val endpoint = discovery.discoveryDoc?.docJson?.optString("revocation_endpoint")
            ?.takeIf { it.isNotBlank() } ?: throw IOException("身份服务未提供撤销入口")
        secure(endpoint)
        return Request.Builder().url(endpoint).post(FormBody.Builder().add("client_id", clientId)
            .add("token", refreshToken).add("token_type_hint", "refresh_token").build()).build()
    }

    override fun openBrowserLogout(config: OidcLoginConfig) {
        check(requestKind == null)
        val discovery = cached?.takeIf { it.first == config }?.second ?: throw IOException("身份配置不可用")
        require(discovery.endSessionEndpoint != null)
        // 用公开client_id，不把id_token放入浏览器URL/历史；IdP可能要求用户确认退出。
        val request = EndSessionRequest.Builder(discovery).setPostLogoutRedirectUri(Uri.parse(config.logoutRedirectUri))
            .setAdditionalParameters(mapOf("client_id" to config.clientId)).build()
        requestKind = "logout"
        launchBrowser(service.getEndSessionRequestIntent(request))
    }

    override fun cancelAuthorization() {
        val wait = pending
        pending = null; requestKind = null; expectedState = null; expectedRedirect = null
        wait?.cancel()
    }
    override fun release() { cancelAuthorization(); service.dispose(); http.dispatcher.cancelAll() }
}

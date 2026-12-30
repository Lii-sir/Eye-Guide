package com.eyeguide.android.auth

import kotlinx.coroutines.*
import kotlinx.coroutines.test.*
import org.junit.Assert.*
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class OidcSessionTest {
    private val config = OidcLoginConfig("https://issuer.example.invalid/realm", "https://api.example.invalid")
    private open class Provider : OidcLoginProvider {
        var refreshes = 0
        val revoked = mutableListOf<String>()
        override suspend fun authorize(config: OidcLoginConfig) = LoginTokens("controlled-a", "controlled-r", 30_000)
        override suspend fun refresh(config: OidcLoginConfig, refreshToken: String): LoginTokens {
            refreshes++; return LoginTokens("controlled-b", "controlled-r2", 30_000)
        }
        override suspend fun revoke(config: OidcLoginConfig, refreshToken: String) { revoked += refreshToken }
        override fun openBrowserLogout(config: OidcLoginConfig) = Unit
        override fun cancelAuthorization() = Unit
        override fun release() = Unit
    }

    @Test fun browserTimeoutClearsAuthorityAndAllowsAnotherLogin() = runTest {
        var attempts = 0
        val provider = object : Provider() {
            override suspend fun authorize(config: OidcLoginConfig): LoginTokens {
                if (++attempts == 1) awaitCancellation()
                return super.authorize(config)
            }
        }
        val callbacks = mutableListOf<Boolean>()
        val session = OidcSession(provider, IdentityProbe { _, _ -> "verified-user" }, {}, { callbacks += it },
            UnconfinedTestDispatcher(testScheduler), nowMs = { testScheduler.currentTime }, authorizationTimeoutMs = 1_000)
        try {
            session.foreground(false); session.signIn(config); runCurrent()
            advanceTimeBy(1_001); runCurrent()
            assertEquals("signed_out", session.state.value.status)
            assertTrue(session.state.value.message.contains("超时"))
            assertNull(session.accessToken()); assertTrue(callbacks.isEmpty())
            session.signIn(config); runCurrent()
            assertEquals("controlled-a", session.accessToken())
            assertEquals(listOf(false), callbacks)
        } finally { session.release(); runCurrent() }
    }

    @Test fun failedAuthorizationShowsOnlyBoundedDiagnosticCode() = runTest {
        val provider = object : Provider() {
            override suspend fun authorize(config: OidcLoginConfig): LoginTokens = throw OidcLoginFailure("TOKEN_0_9")
        }
        val session = OidcSession(provider, IdentityProbe { _, _ -> "unused" }, {}, {},
            UnconfinedTestDispatcher(testScheduler), nowMs = { testScheduler.currentTime })
        try {
            session.signIn(config); runCurrent()
            assertEquals("signed_out", session.state.value.status)
            assertTrue(session.state.value.message.contains("TOKEN_0_9"))
            assertNull(session.accessToken())
            assertThrows(IllegalArgumentException::class.java) { OidcLoginFailure("https://private.invalid?token=secret") }
        } finally { session.release(); runCurrent() }
    }

    @Test fun verifiedLoginRefreshIsSingleFlightAndLogoutClearsAuthority() = runTest {
        val gate = CompletableDeferred<Unit>()
        val provider = object : Provider() {
            override suspend fun refresh(config: OidcLoginConfig, refreshToken: String): LoginTokens {
                refreshes++; gate.await(); return LoginTokens("controlled-b", "controlled-r2", 30_000)
            }
        }
        var stops = 0; val callbacks = mutableListOf<Boolean>()
        val session = OidcSession(provider, IdentityProbe { _, _ -> "verified-user" }, { stops++ }, { callbacks += it },
            UnconfinedTestDispatcher(testScheduler), nowMs = { testScheduler.currentTime })
        try {
            session.foreground(false); session.signIn(config); runCurrent()
            assertEquals("controlled-a", session.accessToken()); assertEquals(listOf(false), callbacks)
            session.foreground(true); advanceTimeBy(18_001); runCurrent()
            val b = launch { session.refreshNow() }; runCurrent()
            assertEquals(1, provider.refreshes)
            session.foreground(false) // 已经发出的轮换完成；后台不再调度下一轮，不丢失新refresh。
            gate.complete(Unit); runCurrent(); b.join()
            assertEquals("controlled-b", session.accessToken()); assertEquals(listOf(false, true), callbacks)
            session.signOut(false); runCurrent()
            assertNull(session.accessToken()); assertFalse(session.state.value.signedIn)
            assertTrue(provider.revoked.contains("controlled-r2")); assertTrue(stops >= 2)
            assertFalse(LoginTokens("secret-value", null, 10_000).toString().contains("secret-value"))
        } finally { session.release(); runCurrent() }
    }

    @Test fun lateRefreshCannotResurrectLogoutAndNoRefreshTokenExpiresLocally() = runTest {
        val gate = CompletableDeferred<Unit>()
        val provider = object : Provider() {
            override suspend fun refresh(config: OidcLoginConfig, refreshToken: String): LoginTokens =
                withContext(NonCancellable) { gate.await(); LoginTokens("late-access", "late-refresh", 30_000) }
        }
        val callbacks = mutableListOf<Boolean>()
        val session = OidcSession(provider, IdentityProbe { _, _ -> "verified-user" }, {}, { callbacks += it },
            UnconfinedTestDispatcher(testScheduler), nowMs = { testScheduler.currentTime })
        try {
            session.foreground(false); session.signIn(config); runCurrent()
            val refreshing = launch { session.refreshNow() }; runCurrent()
            session.signOut(false); runCurrent(); gate.complete(Unit); refreshing.join(); runCurrent()
            assertNull(session.accessToken()); assertEquals(listOf(false), callbacks)
            assertTrue(provider.revoked.contains("late-refresh"))
        } finally { gate.complete(Unit); session.release(); runCurrent() }
        val shortProvider = object : Provider() {
            override suspend fun authorize(config: OidcLoginConfig) = LoginTokens("short-access", null, 6_000)
        }
        val short = OidcSession(shortProvider, IdentityProbe { _, _ -> "verified-user" }, {}, {},
            UnconfinedTestDispatcher(testScheduler), nowMs = { testScheduler.currentTime })
        try {
            short.signIn(config); runCurrent(); advanceTimeBy(6_001); runCurrent()
            assertNull(short.accessToken()); assertFalse(short.state.value.signedIn)
        } finally { short.release(); runCurrent() }
    }
}

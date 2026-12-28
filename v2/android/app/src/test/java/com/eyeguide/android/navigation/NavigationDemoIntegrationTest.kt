package com.eyeguide.android.navigation

import com.eyeguide.android.location.*
import com.eyeguide.android.network.EyeGuideApiClient
import com.eyeguide.android.speech.*
import java.io.File
import java.security.KeyStore
import java.security.cert.CertificateFactory
import java.util.UUID
import java.util.concurrent.Executors
import javax.net.ssl.SSLContext
import javax.net.ssl.TrustManagerFactory
import javax.net.ssl.X509TrustManager
import kotlinx.coroutines.*
import org.junit.Assert.*
import org.junit.Assume.assumeTrue
import org.junit.Test

/** 仅连接由本轮Python装配的本机HTTPS Demo；不读取个人定位，不关闭证书/主机名校验。 */
class NavigationDemoIntegrationTest {
    @Test fun actualHttpsDemoControllerRoundTrip() = runBlocking {
        val base = System.getenv("EYEGUIDE_NAV_DEMO_BASE_URL")
        assumeTrue("需要显式本机Demo测试环境", base != null)
        val ca = File(System.getenv("EYEGUIDE_NAV_DEMO_CA"))
        val tokenFile = File(System.getenv("EYEGUIDE_NAV_DEMO_TOKEN_FILE"))
        val certificate = ca.inputStream().use { CertificateFactory.getInstance("X.509").generateCertificate(it) }
        val store = KeyStore.getInstance(KeyStore.getDefaultType()).apply { load(null); setCertificateEntry("demo", certificate) }
        val factory = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm()).apply { init(store) }
        val trust = factory.trustManagers.filterIsInstance<X509TrustManager>().single()
        val tls = SSLContext.getInstance("TLS").apply { init(null, arrayOf(trust), null) }
        val http = EyeGuideApiClient.defaultHttpClient().newBuilder().sslSocketFactory(tls.socketFactory, trust).build()
        val api = EyeGuideApiClient({ base!! }, { tokenFile.readText().trim() }, http)
        val dispatcher = Executors.newSingleThreadExecutor().asCoroutineDispatcher()
        val output = RecordingOutput(); val speech = SpeechArbiter(output) { System.nanoTime()/1_000_000 }
        val location = object : LocationPort {
            var requests = 0
            override fun request(onResult: (LocationFix?) -> Unit, onError: (String) -> Unit) { requests++; onError("unavailable") }
            override fun cancel() = Unit
        }
        val installation = UUID.randomUUID().toString()
        val controller = NavigationController(api, location, speech, { installation }, "demo-check", dispatcher)
        suspend fun settled() {
            withTimeout(20_000) { while (controller.state.value.busy) delay(20) }
            assertNull(controller.state.value.error)
        }
        try {
            withContext(dispatcher) {
                controller.configure("北京市"); controller.enter(); settled()
                assertTrue(controller.state.value.status?.isDemo == true)
                controller.setQuery(true,"演示"); controller.search(true); settled()
                controller.select(true, controller.state.value.originCandidates.first())
                controller.setQuery(false,"演示"); controller.search(false); settled()
                controller.select(false, controller.state.value.destinationCandidates.last())
                controller.plan(); settled(); assertTrue(controller.state.value.preview)
                controller.action("confirm"); settled(); assertTrue(controller.state.value.active); output.done()
                controller.action("repeat"); settled(); output.done()
                controller.action("advance"); settled(); assertEquals(1, controller.state.value.route?.currentStepIndex); output.done()
                controller.action("advance"); settled(); assertEquals("completed", controller.state.value.route?.state)
                assertEquals(0, location.requests)
                assertTrue(output.calls.isNotEmpty())
                controller.cancel(); assertNull(controller.state.value.route)
            }
        } finally {
            withContext(dispatcher) { controller.release(); speech.release() }
            dispatcher.close(); http.dispatcher.executorService.shutdown(); http.connectionPool.evictAll()
        }
    }
}

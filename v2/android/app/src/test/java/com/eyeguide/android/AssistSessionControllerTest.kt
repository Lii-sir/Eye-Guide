package com.eyeguide.android

import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleObserver
import androidx.lifecycle.LifecycleOwner
import com.eyeguide.android.capture.CapturedFrame
import com.eyeguide.android.capture.FrameCapturer
import com.eyeguide.android.network.AssistApi
import com.eyeguide.android.network.StreamCallbacks
import com.eyeguide.android.protocol.*
import com.eyeguide.android.session.AssistLifecycle
import com.eyeguide.android.session.AssistSessionController
import com.eyeguide.android.session.CloudConnectionState
import com.eyeguide.android.speech.AssistSpeaker
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import okhttp3.Request
import okhttp3.WebSocket
import okio.ByteString
import org.junit.Assert.*
import org.junit.Test
import java.io.IOException

/** 只模拟网络、摄像头和 TTS；控制器与虚拟时间执行真实逻辑，不依赖实机。 */
@OptIn(ExperimentalCoroutinesApi::class)
class AssistSessionControllerTest {
    @Test fun unmatchedFrameOrTimestampCannotSpeakOrBecomeCurrentResult() = runTest {
        Fixture(StandardTestDispatcher(testScheduler), { testScheduler.currentTime }).use { f ->
            f.controller.startAssist(owner); runCurrent(); f.api.ready(0); runCurrent()
            f.api.streams[0].onFrameResult(result("s1", "c1", 1, 0)); runCurrent()
            assertTrue(f.speaker.spoken.isEmpty())
            f.camera.onFrame!!(CapturedFrame("jpeg", 2, 2, 0.0)); runCurrent()
            val sent = f.api.frameMessages.last()
            f.api.streams[0].onFrameResult(result("s1", "c1", 2, 1).copy(frameId = sent.frameId)); runCurrent()
            assertEquals(0, f.controller.state.value.framesReceivedResults.toInt())
            f.camera.onFrame!!(CapturedFrame("jpeg", 2, 2, 0.0)); runCurrent()
            f.api.streams[0].onFrameResult(result("s1", "c1", 3, 0).copy(frameId = f.api.frameMessages.last().frameId)); runCurrent()
            assertEquals(1, f.controller.state.value.framesReceivedResults.toInt())
            assertEquals(listOf("前方有障碍物"), f.speaker.spoken)
        }
    }
    private val owner = object : LifecycleOwner {
        override val lifecycle = object : Lifecycle() {
            override val currentState = Lifecycle.State.STARTED
            override fun addObserver(observer: LifecycleObserver) = Unit
            override fun removeObserver(observer: LifecycleObserver) = Unit
        }
    }

    @Test
    fun stopReleasesOldSocketAfterHttpCleanupAndImmediatelySuppressesLocalWork() = runTest {
        Fixture(StandardTestDispatcher(testScheduler), { testScheduler.currentTime }).use { f ->
            val gate = CompletableDeferred<Unit>()
            f.api.nextStop = gate
            f.controller.startAssist(owner); runCurrent(); f.api.ready(0); runCurrent()
            f.controller.stopAssist(); runCurrent()
            assertEquals(AssistLifecycle.STOPPED, f.controller.state.value.lifecycle)
            assertFalse(f.camera.running)
            assertFalse(f.api.sockets[0].cancelled)
            f.api.streams[0].onFrameResult(result("s1", "c1", 99, testScheduler.currentTime)); runCurrent()
            assertTrue(f.speaker.spoken.isEmpty())
            gate.complete(Unit); runCurrent()
            assertTrue(f.api.sockets[0].cancelled)
            assertEquals(listOf("s1"), f.api.stopped)
        }
    }

    @Test
    fun matchingPongsKeepConnectionAliveAndResultsAreOrdered() = runTest {
        Fixture(StandardTestDispatcher(testScheduler), { testScheduler.currentTime }).use { f ->
            f.controller.startAssist(owner)
            runCurrent()
            f.api.ready(0)
            runCurrent()
            repeat(4) {
                advanceTimeBy(100)
                runCurrent()
                val ping = f.api.pings.last()
                f.api.streams[0].onPong(pong(ping))
                runCurrent()
            }
            assertEquals(AssistLifecycle.RUNNING, f.controller.state.value.lifecycle)
            assertEquals(1, f.camera.starts)
            f.camera.onFrame!!(CapturedFrame("jpeg", 2, 2, testScheduler.currentTime.toDouble())); runCurrent()
            f.api.streams[0].onFrameResult(result("s1", "c1", 10, testScheduler.currentTime).copy(frameId = f.api.frameMessages.last().frameId))
            f.api.streams[0].onFrameResult(result("s1", "c1", 9, testScheduler.currentTime))
            f.api.streams[0].onFrameResult(result("old", "old", 11, testScheduler.currentTime))
            runCurrent()
            assertEquals(1L, f.controller.state.value.framesReceivedResults)
            assertEquals(listOf("前方有障碍物"), f.speaker.spoken)
        }
    }

    @Test
    fun missingPongReconnectsWithNewSessionAndOldCallbacksCannotAffectIt() = runTest {
        Fixture(StandardTestDispatcher(testScheduler), { testScheduler.currentTime }).use { f ->
            f.controller.startAssist(owner)
            runCurrent()
            f.api.ready(0)
            runCurrent()
            // 看似正常的帧结果和 nonce 不匹配的 pong，都不能掩盖心跳链路故障。
            repeat(3) {
                advanceTimeBy(100)
                runCurrent()
                f.api.streams[0].onPong(pong(f.api.pings.last()).copy(nonce = "wrong"))
                f.api.streams[0].onFrameResult(result("s1", "c1", it + 1L, testScheduler.currentTime))
                runCurrent()
            }
            assertEquals(CloudConnectionState.RECONNECTING, f.controller.state.value.cloudConnection)
            assertFalse(f.camera.running)
            assertTrue(f.speaker.spoken.isEmpty())
            assertTrue(f.api.sockets[0].cancelled)
            f.api.streams[0].onClosed("重复关闭回调")
            runCurrent()
            advanceTimeBy(1_000)
            runCurrent()
            assertEquals(2, f.api.keys.size)
            assertNotEquals(f.api.keys[0], f.api.keys[1])
            f.api.ready(1)
            runCurrent()
            f.api.ready(0)
            f.api.streams[0].onFailure(IOException("旧连接异常"))
            f.api.streams[0].onFrameResult(result("s1", "c1", 99, testScheduler.currentTime))
            runCurrent()
            assertEquals("s2", f.controller.state.value.activeSessionId)
            assertEquals(2, f.camera.starts)
            assertEquals(CloudConnectionState.ONLINE, f.controller.state.value.cloudConnection)
            // 整次用户操作至多重试三次，即使短暂 ready 也不无限重试。
            f.api.streams[1].onClosed("断网")
            runCurrent()
            advanceTimeBy(2_000)
            runCurrent()
            f.api.streams[2].onFailure(IOException("断网"))
            runCurrent()
            advanceTimeBy(4_000)
            runCurrent()
            f.api.streams[3].onFailure(IOException("断网"))
            runCurrent()
            advanceTimeBy(60_000)
            runCurrent()
            assertEquals(4, f.api.keys.size)
            assertEquals(AssistLifecycle.ERROR, f.controller.state.value.lifecycle)
            assertFalse(f.camera.running)
        }
    }

    @Test
    fun stopCleansLateCreationAndCancelsCaptureSpeechAndReconnect() = runTest {
        Fixture(StandardTestDispatcher(testScheduler), { testScheduler.currentTime }).use { f ->
            val late = CompletableDeferred<SessionView>()
            f.api.nextCreation = late
            f.controller.startAssist(owner)
            runCurrent()
            f.controller.stopAssist()
            late.complete(session("late"))
            runCurrent()
            assertEquals(listOf("late"), f.api.stopped)
            assertTrue(f.api.streams.isEmpty())
            assertEquals(AssistLifecycle.STOPPED, f.controller.state.value.lifecycle)

            f.controller.startAssist(owner)
            runCurrent()
            f.api.ready(0) // 第二次创建的会话为 s2。
            runCurrent()
            val oldCapture = f.camera.onFrame!!
            val callback = f.api.streams[0]
            f.controller.stopAssist("app_background")
            callback.onFrameResult(result("s2", "c1", 1, testScheduler.currentTime))
            callback.onFailure(IOException("迟到异常"))
            oldCapture(CapturedFrame("jpeg", 2, 2, testScheduler.currentTime.toDouble()))
            runCurrent()
            advanceTimeBy(60_000)
            runCurrent()
            assertEquals(2, f.api.keys.size)
            assertTrue(f.api.pings.isEmpty())
            assertEquals(0, f.api.frames)
            assertTrue(f.speaker.spoken.isEmpty())
            assertFalse(f.camera.running)
            assertEquals(AssistLifecycle.STOPPED, f.controller.state.value.lifecycle)

            f.controller.startAssist(owner)
            runCurrent()
            f.api.streams[1].onClosed("断网")
            runCurrent()
            f.controller.stopAssist()
            advanceTimeBy(60_000)
            runCurrent()
            assertEquals(3, f.api.keys.size) // 停止后不能执行已排队的重连。
            assertEquals(AssistLifecycle.STOPPED, f.controller.state.value.lifecycle)
        }
    }

    private class Fixture(dispatcher: CoroutineDispatcher, now: () -> Long) : AutoCloseable {
        val api = FakeApi()
        val camera = FakeCamera()
        val speaker = FakeSpeaker()
        val controller = AssistSessionController(api, camera, speaker, { "installation" },
            dispatcher = dispatcher, nowElapsedMs = now)
        init { controller.markSignedIn() }
        override fun close() = controller.release()
    }

    private class FakeApi : AssistApi {
        val frameMessages = mutableListOf<FrameMessage>()
        val keys = mutableListOf<String>()
        val streams = mutableListOf<StreamCallbacks>()
        val sessionIds = mutableListOf<String>()
        val sockets = mutableListOf<FakeSocket>()
        val pings = mutableListOf<PingMessage>()
        val stopped = mutableListOf<String>()
        var frames = 0
        var nextCreation: CompletableDeferred<SessionView>? = null
        var nextStop: CompletableDeferred<Unit>? = null
        override suspend fun registerDevice(request: RegisterDeviceRequest) = DeviceView("device", "user", "active")
        override suspend fun getSettings() = SettingsView()
        override suspend fun createSession(deviceId: String, idempotencyKey: String): SessionView {
            keys += idempotencyKey
            val gate = nextCreation
            nextCreation = null
            return gate?.await() ?: session("s${keys.size}")
        }
        override suspend fun stopSession(sessionId: String, reason: String): SessionView {
            stopped += sessionId
            nextStop?.await()
            return session(sessionId).copy(state = "ended")
        }
        override fun openSessionStream(sessionId: String, callbacks: StreamCallbacks): WebSocket {
            streams += callbacks
            sessionIds += sessionId
            return FakeSocket().also { sockets += it }
        }
        fun ready(index: Int) = streams[index].onReady(ReadyMessage("session.ready", "2.0", sessionIds[index],
            "c${index + 1}", 0, SessionLimits(1000, 2, 2, 4, 5.0, 500.0, 100.0, 300.0),
            Capabilities("fake", false, false, false)))
        override fun sendFrame(ws: WebSocket, message: FrameMessage): Boolean { frameMessages += message; frames++; return true }
        override fun sendPing(ws: WebSocket, message: PingMessage): Boolean { pings += message; return true }
        override fun sendStop(ws: WebSocket, message: StopMessage) = true
    }

    private class FakeSocket : WebSocket {
        var cancelled = false
        override fun request() = Request.Builder().url("https://test.invalid").build()
        override fun queueSize() = 0L
        override fun send(text: String) = !cancelled
        override fun send(bytes: ByteString) = !cancelled
        override fun close(code: Int, reason: String?) = true
        override fun cancel() { cancelled = true }
    }

    private class FakeCamera : FrameCapturer {
        var starts = 0
        var running = false
        var onFrame: ((CapturedFrame) -> Unit)? = null
        override fun start(lifecycleOwner: LifecycleOwner, uploadFpsLimit: Double,
                           onFrame: (CapturedFrame) -> Unit, onError: (Throwable) -> Unit) {
            check(!running) { "重复启动采集" }
            starts++
            running = true
            this.onFrame = onFrame
        }
        override fun stop() { running = false }
        override fun release() = stop()
    }

    private class FakeSpeaker : AssistSpeaker {
        val spoken = mutableListOf<String>()
        override fun setRate(rate: Float) = Unit
        override fun speak(text: String, interrupt: Boolean) { spoken += text }
        override fun stop() { spoken.clear() }
        override fun release() = stop()
    }

    companion object {
        private fun session(id: String) = SessionView(id, "device", "created", "2026-10-28T00:00:00Z")
        private fun pong(ping: PingMessage) = PongMessage("pong", "2.0", ping.sessionId, ping.connectionId,
            ping.seq, ping.nonce, "2026-10-28T00:00:00Z")
        private fun result(session: String, connection: String, seq: Long, now: Long) = FrameResultMessage(
            "frame.result", "2.0", session, connection, seq, "frame-$seq", now.toDouble(), "ok", 1.0, "medium",
            blindRoad = BlindRoad("unavailable", "unknown"),
            speech = SpeechDirective("OBSTACLE_AHEAD", "前方有障碍物", "normal", "obstacle"))
    }
}

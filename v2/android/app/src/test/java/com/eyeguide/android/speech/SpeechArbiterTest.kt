package com.eyeguide.android.speech

import org.junit.Assert.*
import org.junit.Test

class RecordingOutput : SpeechOutput {
    override var onStarted: ((String, Long) -> Unit)? = null
    override var onFinished: ((String) -> Unit)? = null
    override var onInterrupted: ((String) -> Unit)? = null
    val calls = mutableListOf<Pair<String, String>>()
    var stops = 0
    var accepts = true
    override fun setRate(rate: Float) = Unit
    override fun speakUtterance(id: String, text: String): Boolean { calls += id to text; return accepts }
    override fun stop() { stops++ }
    override fun release() = Unit
    fun done(id: String = calls.last().first) { onFinished?.invoke(id) }
    fun started(now: Long, id: String = calls.last().first) { onStarted?.invoke(id, now) }
}

class SpeechArbiterTest {
    @Test fun urgentPreemptsNavigationAndExpiredPendingDoesNotPlay() {
        var now = 0L
        val output = RecordingOutput(); val speech = SpeechArbiter(output) { now }
        speech.setNavigationToken("route:1")
        assertEquals(NavigationSpeechResult.SPOKEN, speech.speakNavigation("route:1", "路线一", 1000))
        val old = output.calls.last().first
        speech.speak("紧急障碍提醒", true)
        val urgent = output.calls.last().first
        assertEquals(NavigationSpeechResult.DEFERRED, speech.speakNavigation("route:1", "重复路线", 1000))
        speech.speak("普通提醒不能抢紧急", false)
        assertEquals(2, output.calls.size)
        output.done(old) // FLUSH旧回调不得结束当前紧急告警。
        assertEquals(2, output.calls.size)
        now = 1001; output.done(urgent)
        assertEquals(2, output.calls.size)
        speech.speak("第二条紧急提醒", true)
        speech.speakNavigation("route:1", "过时路线", 2000)
        speech.setNavigationToken(null)
        output.done()
        assertEquals(3, output.calls.size)
        speech.release()
    }

    @Test fun freshDeferredRouteAndGlobalStopRespectTokenAndMute() {
        var now = 0L
        val output = RecordingOutput(); val speech = SpeechArbiter(output) { now }
        speech.setNavigationToken("route:1")
        speech.speak("紧急提醒", true)
        speech.speakNavigation("route:1", "当前路线", 2000)
        now = 500; output.done()
        assertEquals("当前路线", output.calls.last().second)
        val stopsBefore = output.stops
        speech.stop() // 感知通道重连不终止当前前台路线。
        assertEquals(stopsBefore, output.stops)
        speech.setMuted(true)
        speech.applyPreferences(1f, true)
        assertTrue(speech.isMuted()) // 启动另一通道加载偏好不能覆盖用户刚做的静音。
        assertEquals(NavigationSpeechResult.MUTED, speech.speakNavigation("route:1", "静音不排队", 2000))
        speech.setMuted(false)
        val count = output.calls.size
        output.done(); assertEquals(count, output.calls.size)
        speech.speak("新紧急提醒", true)
        speech.speakNavigation("route:1", "候选", 2000)
        speech.stopAll(); output.done()
        assertEquals(count+1, output.calls.size)
        speech.setNavigationToken("route:2")
        assertEquals(NavigationSpeechResult.INACTIVE, speech.speakNavigation("route:1", "旧路线", 2000))
        speech.speak("被系统打断的紧急提醒", true)
        speech.speakNavigation("route:2", "不能自动接播的路线", 2000)
        val beforeInterrupt = output.calls.size
        output.onInterrupted?.invoke(output.calls.last().first)
        output.done()
        assertEquals(beforeInterrupt, output.calls.size)
        speech.release()
    }
}

package com.eyeguide.android.speech

import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import org.junit.Assert.*
import org.junit.Test

/** 虚拟时钟与TTS回调；这些数字不是设备或声学测量。 */
class SpeechDiagnosticsTest {
    @Test fun sameFrameStartMeasuresClientClockAndPreemptsStartedNavigationWithoutTextLeak() {
        var now = 1000L
        val output = RecordingOutput(); val speech = SpeechArbiter(output) { now }
        speech.setNavigationToken("route")
        speech.speakNavigation("route", "不可出现在诊断的路线文本", 3000)
        val old = output.calls.last().first
        now = 1010; output.started(now)
        now = 1200
        speech.diagnostics.record(SpeechSample(SpeechEvent.RESULT, SpeechSource.MODEL, now, captureToResultMs = 200.0))
        now = 1210
        speech.speakFrame("不可出现在诊断的模型文本", true, FrameSpeechContext(1000.0, 1200, 1500.0, { true }))
        val urgent = output.calls.last().first
        output.started(1220, old) // 旧onStart不会取消新告警。
        assertEquals(0, output.stops)
        now = 1250
        speech.diagnostics.record(SpeechSample(SpeechEvent.RESULT, SpeechSource.MODEL, now, captureToResultMs = 100.0))
        now = 1300; output.started(now, urgent)
        val snapshot = speech.diagnostics.state.value
        assertEquals(300.0, snapshot.lastCaptureToTtsStartMs!!, 0.0)
        assertEquals(100.0, snapshot.lastCaptureToResultMs!!, 0.0) // 最近收到的另一帧不能混入播报帧指标。
        assertEquals(200.0, snapshot.lastSpokenFrameToResultMs!!, 0.0)
        assertEquals(100.0, snapshot.lastResultToTtsStartMs!!, 0.0)
        assertEquals(90L, snapshot.lastModelUrgentRequestToStartMs)
        assertEquals(1, snapshot.modelUrgentPreemptions.toInt())
        assertEquals(0, snapshot.controlledUrgentPreemptions.toInt())
        val json = Json.encodeToString(snapshot)
        assertFalse(json.contains("不可出现在诊断")); assertFalse(json.contains("route"))
        repeat(40) { speech.speak("不保存的内容", true) }
        assertEquals(32, speech.diagnostics.state.value.events.size)
        speech.stopAll(); val starts = speech.diagnostics.state.value.modelStarts
        output.started(1400, urgent)
        assertEquals(starts, speech.diagnostics.state.value.modelStarts)
        speech.release()
    }

    @Test fun lateStartExpiryAndInvalidatedFrameStopPlaybackWithoutMeasuringSuccessfulStart() {
        var now = 1200L; var current = true; var rejected = 0
        val output = RecordingOutput(); val speech = SpeechArbiter(output) { now }
        speech.speakFrame("过期内容", true, FrameSpeechContext(1000.0, 1200, 1500.0, { current }, { rejected++ }))
        now = 1501; output.started(now)
        assertEquals(1, rejected); assertEquals(1, output.stops)
        assertNull(speech.diagnostics.state.value.lastCaptureToTtsStartMs)
        assertEquals(SpeechDrop.EXPIRED, speech.diagnostics.state.value.events.last().reason)
        now = 1600
        speech.speakFrame("停止后内容", true, FrameSpeechContext(1500.0, 1550, 2000.0, { current }, { rejected++ }))
        current = false; now = 1610; output.started(now)
        assertEquals(2, rejected); assertEquals(0, speech.diagnostics.state.value.modelStarts.toInt())
        speech.setNavigationToken("r"); speech.speakNavigation("r", "过期路线", 1700)
        now = 1701; output.started(now)
        assertEquals(SpeechDrop.EXPIRED, speech.diagnostics.state.value.events.last().reason)
        speech.release()
    }

    @Test fun controlledProbeNeverProducesModelCaptureMetricsAndStopsWhenDismissed() {
        var now = 0L
        val output = RecordingOutput(); val speech = SpeechArbiter(output) { now }
        output.accepts = false; assertFalse(speech.startControlledNavigation())
        output.accepts = true
        assertTrue(speech.startControlledNavigation()); assertFalse(speech.triggerControlledUrgent())
        now = 10; output.started(now)
        now = 200; assertTrue(speech.triggerControlledUrgent())
        now = 240; output.started(now)
        val snapshot = speech.diagnostics.state.value
        assertEquals(1, snapshot.controlledUrgentPreemptions.toInt())
        assertEquals(40L, snapshot.lastControlledUrgentRequestToStartMs)
        assertNull(snapshot.lastCaptureToTtsStartMs); assertEquals(0, snapshot.modelStarts.toInt())
        speech.stopControlled(); val count = speech.diagnostics.state.value.controlledStarts
        output.started(250)
        assertEquals(count, speech.diagnostics.state.value.controlledStarts)
        speech.setMuted(true); assertFalse(speech.startControlledNavigation())
        speech.setMuted(false); now = 400
        speech.speakFrame("Fake后端内容", true, FrameSpeechContext(300.0, 350, 800.0, { true }, source = SpeechSource.SIMULATED_OR_UNKNOWN_BACKEND))
        now = 410; output.started(now)
        assertEquals(1, speech.diagnostics.state.value.simulatedStarts.toInt())
        assertNull(speech.diagnostics.state.value.lastCaptureToTtsStartMs)
        assertEquals(0, speech.diagnostics.state.value.modelStarts.toInt())
        speech.release()
    }
}

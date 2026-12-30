package com.eyeguide.android.speech

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.serialization.Serializable

enum class SpeechSource { MODEL, SIMULATED_OR_UNKNOWN_BACKEND, NAVIGATION, CONTROLLED_TEST, UNATTRIBUTED }
enum class SpeechChannel { NORMAL, URGENT, NAVIGATION }
enum class SpeechEvent { RESULT, REQUESTED, STARTED, SUPPRESSED, STOPPED }
enum class SpeechDrop { EXPIRED, INVALIDATED, UNAVAILABLE, INTERRUPTED, UNKNOWN_FRAME, TIMESTAMP_MISMATCH, INVALID_TIMELINE }

/** 只在内存中关联同一帧的单调时钟，不含图像、位置、身份标识或播报文本。 */
class FrameSpeechContext(val capturedMs: Double, val receivedMs: Long, val expiresMs: Double,
    val isCurrent: () -> Boolean, val onRejected: () -> Unit = {}, val source: SpeechSource = SpeechSource.MODEL) {
    fun validAt(now: Long) = capturedMs.isFinite() && expiresMs.isFinite() && capturedMs >= 0 &&
        receivedMs >= capturedMs && now >= receivedMs && now <= expiresMs && isCurrent()
}

@Serializable data class SpeechSample(
    val event: SpeechEvent, val source: SpeechSource, val atElapsedMs: Long,
    val channel: SpeechChannel? = null, val reason: SpeechDrop? = null,
    val captureToResultMs: Double? = null, val captureToTtsStartMs: Double? = null,
    val resultToTtsStartMs: Double? = null, val requestToTtsStartMs: Long? = null,
    val replacedStartedNavigation: Boolean = false,
)

@Serializable data class SpeechDiagnosticSnapshot(
    val schemaVersion: Int = 1, val scope: String = "speaker_instance_since_creation_last_32_events",
    val clock: String = "SystemClock.elapsedRealtime", val acousticLatencyMeasured: Boolean = false,
    val results: Long = 0, val modelStarts: Long = 0, val controlledStarts: Long = 0, val suppressed: Long = 0,
    val simulatedResults: Long = 0, val simulatedStarts: Long = 0,
    val modelUrgentPreemptions: Long = 0, val controlledUrgentPreemptions: Long = 0,
    val lastCaptureToResultMs: Double? = null, val lastCaptureToTtsStartMs: Double? = null,
    val lastSpokenFrameToResultMs: Double? = null,
    val lastResultToTtsStartMs: Double? = null, val lastModelUrgentRequestToStartMs: Long? = null,
    val lastControlledUrgentRequestToStartMs: Long? = null, val events: List<SpeechSample> = emptyList(),
)

/** 回调可能来自不同线程；有界汇总不写磁盘，也不记录服务器处理耗时来冒充手机时延。 */
class SpeechDiagnostics {
    private val mutable = MutableStateFlow(SpeechDiagnosticSnapshot())
    val state = mutable.asStateFlow()
    @Synchronized fun record(sample: SpeechSample) {
        val old = mutable.value
        val started = sample.event == SpeechEvent.STARTED
        val model = sample.source == SpeechSource.MODEL
        val controlled = sample.source == SpeechSource.CONTROLLED_TEST
        val simulated = sample.source == SpeechSource.SIMULATED_OR_UNKNOWN_BACKEND
        val urgent = sample.channel == SpeechChannel.URGENT
        mutable.value = old.copy(
            results = old.results + if (sample.event == SpeechEvent.RESULT && model) 1 else 0,
            simulatedResults = old.simulatedResults + if (sample.event == SpeechEvent.RESULT && simulated) 1 else 0,
            simulatedStarts = old.simulatedStarts + if (started && simulated) 1 else 0,
            modelStarts = old.modelStarts + if (started && model) 1 else 0,
            controlledStarts = old.controlledStarts + if (started && controlled) 1 else 0,
            suppressed = old.suppressed + if (sample.event == SpeechEvent.SUPPRESSED) 1 else 0,
            modelUrgentPreemptions = old.modelUrgentPreemptions + if (started && model && sample.replacedStartedNavigation) 1 else 0,
            controlledUrgentPreemptions = old.controlledUrgentPreemptions + if (started && controlled && sample.replacedStartedNavigation) 1 else 0,
            lastCaptureToResultMs = if (sample.event == SpeechEvent.RESULT && model) sample.captureToResultMs else old.lastCaptureToResultMs,
            lastSpokenFrameToResultMs = if (started && model) sample.captureToResultMs else old.lastSpokenFrameToResultMs,
            lastCaptureToTtsStartMs = if (started && model) sample.captureToTtsStartMs else old.lastCaptureToTtsStartMs,
            lastResultToTtsStartMs = if (started && model) sample.resultToTtsStartMs else old.lastResultToTtsStartMs,
            lastModelUrgentRequestToStartMs = if (started && model && urgent) sample.requestToTtsStartMs else old.lastModelUrgentRequestToStartMs,
            lastControlledUrgentRequestToStartMs = if (started && controlled && urgent) sample.requestToTtsStartMs else old.lastControlledUrgentRequestToStartMs,
            events = (old.events + sample).takeLast(32),
        )
    }
}

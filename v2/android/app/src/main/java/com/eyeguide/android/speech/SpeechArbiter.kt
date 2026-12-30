package com.eyeguide.android.speech

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

enum class NavigationSpeechResult { SPOKEN, DEFERRED, MUTED, EXPIRED, INACTIVE, UNAVAILABLE }

/** 唯一TTS入口：只有一个正在播报的请求和一个可过期导航候选。 */
class SpeechArbiter(private val output: SpeechOutput, private val nowElapsedMs: () -> Long) : AssistSpeaker {
    val diagnostics = SpeechDiagnostics()
    private data class Playing(val id: String, val channel: SpeechChannel, val source: SpeechSource,
        val requestedMs: Long, val token: String? = null, val expiresMs: Double? = null,
        val frame: FrameSpeechContext? = null, var startedMs: Long? = null,
        val replacedStartedNavigation: Boolean = false)
    private data class Candidate(val token: String, val text: String, val expires: Long, val source: SpeechSource)
    private var current: Playing? = null
    private var pending: Candidate? = null
    private var navigationToken: String? = null
    private var probeToken: String? = null
    private var muted = false
    private var manualMuteOverride = false
    private val _mutedState = MutableStateFlow(false)
    val mutedState: StateFlow<Boolean> = _mutedState.asStateFlow()
    private var released = false
    private var sequence = 0L

    init {
        output.onStarted = { id, time -> started(id, time) }
        output.onFinished = { finished(it) }
        output.onInterrupted = { interrupted(it) }
    }

    @Synchronized override fun setRate(rate: Float) { if (!released) output.setRate(rate) }
    @Synchronized override fun setMuted(muted: Boolean) { manualMuteOverride = true; applyMute(muted) }
    private fun applyMute(muted: Boolean) { this.muted = muted; _mutedState.value = muted; if (muted) stopAll() }
    @Synchronized override fun isMuted(): Boolean = muted
    @Synchronized override fun applyPreferences(rate: Float, speechEnabled: Boolean) {
        if (released) return
        output.setRate(rate)
        if (!manualMuteOverride) applyMute(!speechEnabled)
    }
    @Synchronized fun resetPreferenceOverride() { manualMuteOverride = false }
    @Synchronized fun setNavigationToken(token: String?) {
        if (navigationToken == token) return
        navigationToken = token; pending = null
        if (probeToken != token) probeToken = null
        if (current?.channel == SpeechChannel.NAVIGATION) stopCurrent()
    }

    @Synchronized override fun speak(text: String, interrupt: Boolean) {
        if (released || muted || text.isBlank()) return
        if (!interrupt && current != null && current?.channel != SpeechChannel.NAVIGATION) return
        pending = null
        play(if (interrupt) SpeechChannel.URGENT else SpeechChannel.NORMAL, text, SpeechSource.UNATTRIBUTED)
    }

    @Synchronized override fun speakFrame(text: String, interrupt: Boolean, context: FrameSpeechContext) {
        if (released || muted || text.isBlank() || !context.validAt(nowElapsedMs())) {
            context.onRejected(); suppressed(context.source, if (nowElapsedMs() > context.expiresMs) SpeechDrop.EXPIRED else SpeechDrop.INVALIDATED)
            return
        }
        if (!interrupt && current != null && current?.channel != SpeechChannel.NAVIGATION) {
            context.onRejected(); return
        }
        pending = null
        play(if (interrupt) SpeechChannel.URGENT else SpeechChannel.NORMAL, text, context.source, frame = context,
            expiresMs = context.expiresMs)
    }

    @Synchronized fun speakNavigation(token: String, text: String, expiresElapsedMs: Long): NavigationSpeechResult =
        navigation(token, text, expiresElapsedMs, SpeechSource.NAVIGATION)

    private fun navigation(token: String, text: String, expires: Long, source: SpeechSource): NavigationSpeechResult {
        if (released || token != navigationToken || text.isBlank()) return NavigationSpeechResult.INACTIVE
        if (muted) return NavigationSpeechResult.MUTED
        if (nowElapsedMs() > expires) return NavigationSpeechResult.EXPIRED
        if (current != null && current?.channel != SpeechChannel.NAVIGATION) {
            pending = Candidate(token, text, expires, source)
            return NavigationSpeechResult.DEFERRED
        }
        return if (play(SpeechChannel.NAVIGATION, text, source, token, expires.toDouble())) NavigationSpeechResult.SPOKEN else NavigationSpeechResult.UNAVAILABLE
    }

    private fun valid(playing: Playing, now: Long) = !released && !muted && now >= playing.requestedMs &&
        (playing.expiresMs == null || now <= playing.expiresMs) &&
        (playing.channel != SpeechChannel.NAVIGATION || playing.token == navigationToken) &&
        (playing.frame?.validAt(now) ?: true)

    private fun sample(event: SpeechEvent, playing: Playing, now: Long, reason: SpeechDrop? = null) =
        SpeechSample(event, playing.source, now, playing.channel, reason,
            replacedStartedNavigation = playing.replacedStartedNavigation)

    private fun suppressed(source: SpeechSource, reason: SpeechDrop) {
        diagnostics.record(SpeechSample(SpeechEvent.SUPPRESSED, source, nowElapsedMs(), reason = reason))
    }

    private fun rejectUnstarted(playing: Playing) { if (playing.startedMs == null) playing.frame?.onRejected?.invoke() }

    private fun play(channel: SpeechChannel, text: String, source: SpeechSource, token: String? = null,
                     expiresMs: Double? = null, frame: FrameSpeechContext? = null): Boolean {
        val now = nowElapsedMs()
        val previous = current
        val playing = Playing("eyeguide-${++sequence}", channel, source, now, token, expiresMs, frame,
            replacedStartedNavigation = channel == SpeechChannel.URGENT && previous?.channel == SpeechChannel.NAVIGATION && previous.startedMs != null)
        if (!valid(playing, now)) { rejectUnstarted(playing); suppressed(source, SpeechDrop.INVALIDATED); return false }
        previous?.let { rejectUnstarted(it) }
        current = playing // QUEUE_FLUSH产生的旧回调不能结束新的紧急请求。
        diagnostics.record(sample(SpeechEvent.REQUESTED, playing, now))
        val accepted = output.speakUtterance(playing.id, text)
        if (!accepted && current?.id == playing.id) {
            current = null; rejectUnstarted(playing)
            diagnostics.record(sample(SpeechEvent.SUPPRESSED, playing, nowElapsedMs(), SpeechDrop.UNAVAILABLE))
        }
        return accepted
    }

    @Synchronized private fun started(id: String, now: Long) {
        val playing = current ?: return
        if (playing.id != id || playing.startedMs != null) return // 迟到的旧onStart不能stop新的紧急语音。
        if (!valid(playing, now)) {
            current = null; pending = null; rejectUnstarted(playing)
            diagnostics.record(sample(SpeechEvent.SUPPRESSED, playing, now,
                if (playing.expiresMs != null && now > playing.expiresMs) SpeechDrop.EXPIRED else SpeechDrop.INVALIDATED))
            output.stop(); return
        }
        playing.startedMs = now
        val frame = playing.frame
        diagnostics.record(sample(SpeechEvent.STARTED, playing, now).copy(
            captureToResultMs = frame?.let { it.receivedMs-it.capturedMs },
            captureToTtsStartMs = frame?.let { now-it.capturedMs },
            resultToTtsStartMs = frame?.let { (now-it.receivedMs).toDouble() }, requestToTtsStartMs = now-playing.requestedMs))
    }

    @Synchronized private fun finished(id: String) {
        val playing = current ?: return
        if (playing.id != id || released) return
        diagnostics.record(sample(SpeechEvent.STOPPED, playing, nowElapsedMs()))
        current = null
        val candidate = pending; pending = null
        if (candidate != null && candidate.token == navigationToken && !muted && nowElapsedMs() <= candidate.expires)
            play(SpeechChannel.NAVIGATION, candidate.text, candidate.source, candidate.token, candidate.expires.toDouble())
        if (current == null && playing.source == SpeechSource.CONTROLLED_TEST && navigationToken == probeToken) {
            navigationToken = null; probeToken = null
        }
    }

    @Synchronized private fun interrupted(id: String) {
        val playing = current ?: return
        if (playing.id != id) return
        current = null; pending = null; rejectUnstarted(playing)
        diagnostics.record(sample(if (playing.startedMs == null) SpeechEvent.SUPPRESSED else SpeechEvent.STOPPED,
            playing, nowElapsedMs(), SpeechDrop.INTERRUPTED))
        if (playing.source == SpeechSource.CONTROLLED_TEST && navigationToken == probeToken) {
            navigationToken = null; probeToken = null
        }
    }

    private fun stopCurrent() {
        val playing = current; current = null
        playing?.let { rejectUnstarted(it); diagnostics.record(sample(SpeechEvent.STOPPED, it, nowElapsedMs())) }
        output.stop()
    }

    @Synchronized override fun stop() { pending = null; if (current?.channel != SpeechChannel.NAVIGATION) stopCurrent() }
    @Synchronized fun stopAll() { pending = null; stopCurrent() }

    /** 仅Debug设置页调用：没有模型/相机时间戳，不计入真实模型时延或真实紧急抢占。 */
    @Synchronized fun startControlledNavigation(): Boolean {
        if (released || muted || current != null || navigationToken != null) return false
        val token = "controlled-${++sequence}"; probeToken = token; setNavigationToken(token)
        val accepted = navigation(token, "这是受控导航语音测试，不是实际路线。请在听到这段话时点击测试抢占。此提示仅用于检查播报中断。",
            nowElapsedMs()+10_000, SpeechSource.CONTROLLED_TEST) == NavigationSpeechResult.SPOKEN
        if (!accepted && navigationToken == probeToken) { navigationToken = null; probeToken = null }
        return accepted
    }
    val controlledNavigationStarted: Boolean @Synchronized get() = current?.let {
        it.source == SpeechSource.CONTROLLED_TEST && it.channel == SpeechChannel.NAVIGATION && it.startedMs != null
    } ?: false
    @Synchronized fun triggerControlledUrgent(): Boolean {
        if (!controlledNavigationStarted) return false
        pending = null
        return play(SpeechChannel.URGENT, "这是受控紧急语音抢占测试，不是实际危险告警。", SpeechSource.CONTROLLED_TEST,
            expiresMs = (nowElapsedMs()+5_000).toDouble())
    }
    @Synchronized fun stopControlled() {
        if (current?.source == SpeechSource.CONTROLLED_TEST) stopCurrent()
        if (pending?.source == SpeechSource.CONTROLLED_TEST) pending = null
        if (navigationToken == probeToken) { navigationToken = null; probeToken = null }
    }

    @Synchronized override fun release() {
        if (released) return
        released = true; navigationToken = null; probeToken = null; stopAll()
        output.onStarted = null; output.onFinished = null; output.onInterrupted = null
        output.release()
    }
}

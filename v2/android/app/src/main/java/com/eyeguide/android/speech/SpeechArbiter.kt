package com.eyeguide.android.speech

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

enum class NavigationSpeechResult { SPOKEN, DEFERRED, MUTED, EXPIRED, INACTIVE, UNAVAILABLE }

/** 唯一TTS入口：引擎没有语音队列，仅保留一条可过期的导航候选。 */
class SpeechArbiter(private val output: SpeechOutput, private val nowElapsedMs: () -> Long) : AssistSpeaker {
    private data class Playing(val id: String, val channel: String, val token: String? = null)
    private data class Candidate(val token: String, val text: String, val expires: Long)
    private var current: Playing? = null
    private var pending: Candidate? = null
    private var navigationToken: String? = null
    private var muted = false
    private var manualMuteOverride = false
    private val _mutedState = MutableStateFlow(false)
    val mutedState: StateFlow<Boolean> = _mutedState.asStateFlow()
    private var released = false
    private var sequence = 0L

    init {
        output.onFinished = { finished(it) }
        output.onInterrupted = { interrupted(it) }
    }

    @Synchronized override fun setRate(rate: Float) { if (!released) output.setRate(rate) }
    @Synchronized override fun setMuted(muted: Boolean) {
        manualMuteOverride = true
        applyMute(muted)
    }
    private fun applyMute(muted: Boolean) {
        this.muted = muted
        _mutedState.value = muted
        if (muted) stopAll()
    }
    @Synchronized override fun isMuted(): Boolean = muted
    @Synchronized override fun applyPreferences(rate: Float, speechEnabled: Boolean) {
        if (released) return
        output.setRate(rate)
        if (!manualMuteOverride) applyMute(!speechEnabled)
    }
    @Synchronized fun resetPreferenceOverride() { manualMuteOverride = false }
    @Synchronized fun setNavigationToken(token: String?) {
        if (navigationToken == token) return
        navigationToken = token
        pending = null
        if (current?.channel == "navigation") {
            current = null
            output.stop()
        }
    }

    @Synchronized override fun speak(text: String, interrupt: Boolean) {
        if (released || muted || text.isBlank()) return
        if (!interrupt && current != null && current?.channel != "navigation") return
        pending = null
        play(if (interrupt) "urgent" else "perception", text)
    }

    @Synchronized fun speakNavigation(token: String, text: String, expiresElapsedMs: Long): NavigationSpeechResult {
        if (released || token != navigationToken || text.isBlank()) return NavigationSpeechResult.INACTIVE
        if (muted) return NavigationSpeechResult.MUTED
        if (nowElapsedMs() > expiresElapsedMs) return NavigationSpeechResult.EXPIRED
        val candidate = Candidate(token, text, expiresElapsedMs)
        if (current != null && current?.channel != "navigation") {
            pending = candidate
            return NavigationSpeechResult.DEFERRED
        }
        return if (play("navigation", text, token)) NavigationSpeechResult.SPOKEN else NavigationSpeechResult.UNAVAILABLE
    }

    private fun play(channel: String, text: String, token: String? = null): Boolean {
        val playing = Playing("eyeguide-${++sequence}", channel, token)
        current = playing // FLUSH产生的旧回调不能结束新指令。
        val accepted = output.speakUtterance(playing.id, text)
        if (!accepted && current?.id == playing.id) current = null
        return accepted
    }

    @Synchronized private fun finished(id: String) {
        if (current?.id != id || released) return
        current = null
        val candidate = pending
        pending = null
        if (!muted && candidate != null && candidate.token == navigationToken && nowElapsedMs() <= candidate.expires) {
            play("navigation", candidate.text, candidate.token)
        }
    }

    @Synchronized private fun interrupted(id: String) {
        if (current?.id == id) { current = null; pending = null }
    }

    @Synchronized override fun stop() {
        // 感知断连/停止不接管仍在前台的路线；两通道的总停止由Activity调用stopAll。
        pending = null
        if (current?.channel != "navigation") {
            current = null
            output.stop()
        }
    }
    @Synchronized fun stopAll() {
        pending = null
        current = null
        output.stop()
    }
    @Synchronized override fun release() {
        if (released) return
        released = true
        navigationToken = null
        stopAll()
        output.onFinished = null
        output.onInterrupted = null
        output.release()
    }
}

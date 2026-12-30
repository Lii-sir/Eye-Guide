package com.eyeguide.android.speech

interface AssistSpeaker {
    fun setRate(rate: Float)
    fun applyPreferences(rate: Float, speechEnabled: Boolean) { setRate(rate); setMuted(!speechEnabled) }
    fun setMuted(muted: Boolean) { if (muted) stop() }
    fun isMuted(): Boolean? = null
    fun speak(text: String, interrupt: Boolean)
    fun speakFrame(text: String, interrupt: Boolean, context: FrameSpeechContext) { speak(text, interrupt) }
    fun stop()
    fun release()
}

interface SpeechOutput {
    var onStarted: ((String, Long) -> Unit)?
    var onFinished: ((String) -> Unit)?
    var onInterrupted: ((String) -> Unit)?
    fun setRate(rate: Float)
    fun speakUtterance(id: String, text: String): Boolean
    fun stop()
    fun release()
}

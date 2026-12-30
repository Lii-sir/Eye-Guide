package com.eyeguide.android.speech

import android.content.Context
import android.os.SystemClock
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import java.util.Locale

class AndroidTtsSpeaker(context: Context) : TextToSpeech.OnInitListener, SpeechOutput {
    @Volatile override var onStarted: ((String, Long) -> Unit)? = null
    @Volatile override var onFinished: ((String) -> Unit)? = null
    @Volatile override var onInterrupted: ((String) -> Unit)? = null
    private var tts: TextToSpeech? = TextToSpeech(context.applicationContext, this)
    @Volatile
    private var ready: Boolean = false
    @Volatile
    private var speechRate: Float = 1.0f

    override fun onInit(status: Int) {
        if (status == TextToSpeech.SUCCESS) {
            tts?.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
                override fun onStart(id: String?) { id?.let { onStarted?.invoke(it, SystemClock.elapsedRealtime()) } }
                override fun onDone(id: String?) { id?.let { onFinished?.invoke(it) } }
                @Deprecated("Legacy TTS callback")
                override fun onError(id: String?) { id?.let { onInterrupted?.invoke(it) } }
                override fun onError(id: String?, errorCode: Int) { id?.let { onInterrupted?.invoke(it) } }
                override fun onStop(id: String?, interrupted: Boolean) { id?.let { onInterrupted?.invoke(it) } }
            })
            val result = tts?.setLanguage(Locale.SIMPLIFIED_CHINESE)
            ready = result != null && result != TextToSpeech.LANG_MISSING_DATA && result != TextToSpeech.LANG_NOT_SUPPORTED
            tts?.setSpeechRate(speechRate)
        } else {
            ready = false
        }
    }

    override fun setRate(rate: Float) {
        speechRate = rate.coerceIn(0.5f, 2.0f)
        tts?.setSpeechRate(speechRate)
    }

    override fun speakUtterance(id: String, text: String): Boolean {
        if (!ready) return false
        return tts?.speak(text, TextToSpeech.QUEUE_FLUSH, null, id) == TextToSpeech.SUCCESS
    }

    override fun stop() {
        tts?.stop()
    }

    override fun release() {
        tts?.stop()
        tts?.shutdown()
        tts = null
        ready = false
    }
}

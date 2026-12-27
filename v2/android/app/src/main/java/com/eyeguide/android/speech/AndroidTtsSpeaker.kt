package com.eyeguide.android.speech

import android.content.Context
import android.speech.tts.TextToSpeech
import java.util.Locale

interface AssistSpeaker {
    fun setRate(rate: Float)
    fun speak(text: String, interrupt: Boolean)
    fun stop()
    fun release()
}

class AndroidTtsSpeaker(context: Context) : TextToSpeech.OnInitListener, AssistSpeaker {
    private var tts: TextToSpeech? = TextToSpeech(context.applicationContext, this)
    @Volatile
    private var ready: Boolean = false
    @Volatile
    private var speechRate: Float = 1.0f

    override fun onInit(status: Int) {
        if (status == TextToSpeech.SUCCESS) {
            val result = tts?.setLanguage(Locale.SIMPLIFIED_CHINESE)
            ready = result != TextToSpeech.LANG_MISSING_DATA && result != TextToSpeech.LANG_NOT_SUPPORTED
            tts?.setSpeechRate(speechRate)
        } else {
            ready = false
        }
    }

    override fun setRate(rate: Float) {
        speechRate = rate.coerceIn(0.5f, 2.0f)
        tts?.setSpeechRate(speechRate)
    }

    override fun speak(text: String, interrupt: Boolean) {
        if (!ready) return
        val mode = if (interrupt) TextToSpeech.QUEUE_FLUSH else TextToSpeech.QUEUE_ADD
        tts?.speak(text, mode, null, "eyeguide-${System.nanoTime()}")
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

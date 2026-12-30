package com.eyeguide.android

import com.eyeguide.android.protocol.BlindRoad
import com.eyeguide.android.protocol.FrameResultMessage
import com.eyeguide.android.protocol.SpeechDirective
import com.eyeguide.android.speech.AlertDecider
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class AlertDeciderTest {
    @Test fun unspokenRejectionCanRetryButCannotEraseNewerUrgentUpgrade() {
        val decider = AlertDecider(); decider.resetSession("s1", "c1")
        assertTrue(decider.evaluate(sampleResult(capturedElapsedMs = 10_000.0), 10_100, 500.0, false).shouldSpeak)
        assertTrue(decider.evaluate(sampleResult(capturedElapsedMs = 10_000.0, priority = "urgent"), 10_110, 500.0, false).shouldSpeak)
        decider.forgetUnspoken("obstacle:center", "normal", 10_100)
        assertFalse(decider.evaluate(sampleResult(capturedElapsedMs = 10_000.0, priority = "urgent"), 10_120, 500.0, false).shouldSpeak)
        decider.forgetUnspoken("obstacle:center", "urgent", 10_110)
        assertTrue(decider.evaluate(sampleResult(capturedElapsedMs = 10_000.0, priority = "urgent"), 10_120, 500.0, false).shouldSpeak)
    }
    private fun sampleResult(
        sessionId: String = "s1",
        connectionId: String = "c1",
        capturedElapsedMs: Double = 10_000.0,
        status: String = "ok",
        priority: String = "normal",
        dedupKey: String = "obstacle:center",
    ) = FrameResultMessage(
        type = "frame.result",
        protocolVersion = "2.0",
        sessionId = sessionId,
        connectionId = connectionId,
        seq = 1,
        frameId = "f1",
        capturedElapsedMs = capturedElapsedMs,
        status = status,
        serverProcessingMs = 40.0,
        hazardLevel = if (status == "unavailable") "unknown" else "medium",
        blindRoad = BlindRoad(status = "unavailable", direction = "unknown", blocked = null),
        speech = if (status == "ok") {
            SpeechDirective(
                code = "OBSTACLE_AHEAD",
                text = "前方有障碍物",
                priority = priority,
                dedupKey = dedupKey,
            )
        } else {
            null
        },
    )

    @Test
    fun rejectsStaleSessionAndExpiredResults() {
        val decider = AlertDecider(cooldownMs = 3_000L)
        decider.resetSession("s1", "c1")

        val wrongSession = decider.evaluate(
            result = sampleResult(sessionId = "s0"),
            nowElapsedMs = 10_100L,
            resultTtlMs = 500.0,
            isMuted = false,
        )
        assertFalse(wrongSession.shouldSpeak)
        assertEquals("stale_session", wrongSession.dropReason)

        val expired = decider.evaluate(
            result = sampleResult(capturedElapsedMs = 10_000.0),
            nowElapsedMs = 10_600L,
            resultTtlMs = 500.0,
            isMuted = false,
        )
        assertFalse(expired.shouldSpeak)
        assertEquals("expired_ttl", expired.dropReason)
    }

    @Test
    fun enforcesCooldownAndAllowsUrgentUpgrade() {
        val decider = AlertDecider(cooldownMs = 3_000L)
        decider.resetSession("s1", "c1")

        val first = decider.evaluate(
            result = sampleResult(capturedElapsedMs = 10_000.0, priority = "normal"),
            nowElapsedMs = 10_100L,
            resultTtlMs = 500.0,
            isMuted = false,
        )
        assertTrue(first.shouldSpeak)
        assertFalse(first.interruptCurrent)

        val duplicate = decider.evaluate(
            result = sampleResult(capturedElapsedMs = 11_000.0, priority = "normal"),
            nowElapsedMs = 11_100L,
            resultTtlMs = 500.0,
            isMuted = false,
        )
        assertFalse(duplicate.shouldSpeak)
        assertEquals("cooldown_dedup", duplicate.dropReason)

        val upgraded = decider.evaluate(
            result = sampleResult(capturedElapsedMs = 11_500.0, priority = "urgent"),
            nowElapsedMs = 11_600L,
            resultTtlMs = 500.0,
            isMuted = false,
        )
        assertTrue(upgraded.shouldSpeak)
        assertTrue(upgraded.interruptCurrent)
    }

    @Test
    fun mutedDropsWithoutRecordingCooldown() {
        val decider = AlertDecider(cooldownMs = 3_000L)
        decider.resetSession("s1", "c1")

        val muted = decider.evaluate(
            result = sampleResult(capturedElapsedMs = 10_000.0),
            nowElapsedMs = 10_100L,
            resultTtlMs = 500.0,
            isMuted = true,
        )
        assertFalse(muted.shouldSpeak)
        assertEquals("muted", muted.dropReason)

        val unmuted = decider.evaluate(
            result = sampleResult(capturedElapsedMs = 10_500.0),
            nowElapsedMs = 10_600L,
            resultTtlMs = 500.0,
            isMuted = false,
        )
        assertTrue(unmuted.shouldSpeak)
    }
}

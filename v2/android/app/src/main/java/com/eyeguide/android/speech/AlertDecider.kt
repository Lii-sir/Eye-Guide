package com.eyeguide.android.speech

import com.eyeguide.android.protocol.FrameResultMessage

/**
 * 手机端唯一的提醒决策器（纯 Kotlin，无 Android 依赖，便于单元测试）：
 * 1. 过滤非当前会话 / 非当前连接的迟到结果；
 * 2. 使用本机单调时钟做 TTL 过期检查（播报前二次检查同样调用此规则）；
 * 3. 静音时不播报且不积压旧提醒；
 * 4. 同一 dedupKey 在冷却期内只播报一次，除非升级为 urgent。
 */
data class AlertDecision(
    val shouldSpeak: Boolean,
    val text: String? = null,
    val interruptCurrent: Boolean = false,
    val dropReason: String? = null,
)

class AlertDecider(
    private val cooldownMs: Long = 3_000L,
) {
    private var activeSessionId: String? = null
    private var activeConnectionId: String? = null
    private val lastSpokenByKey = mutableMapOf<String, Pair<Long, String>>()

    fun resetSession(sessionId: String?, connectionId: String?) {
        activeSessionId = sessionId
        activeConnectionId = connectionId
        lastSpokenByKey.clear()
    }

    /** 引擎未接受或开始前已过期，不应把未播出的提醒计入“已播报”冷却。 */
    fun forgetUnspoken(key: String, priority: String, decidedMs: Long) {
        if (lastSpokenByKey[key] == (decidedMs to priority)) lastSpokenByKey.remove(key)
    }

    fun evaluate(
        result: FrameResultMessage,
        nowElapsedMs: Long,
        resultTtlMs: Double,
        isMuted: Boolean,
    ): AlertDecision {
        if (activeSessionId == null ||
            result.sessionId != activeSessionId ||
            result.connectionId != activeConnectionId
        ) {
            return AlertDecision(shouldSpeak = false, dropReason = "stale_session")
        }

        if (result.status != "ok") {
            return AlertDecision(shouldSpeak = false, dropReason = "status_${result.status}")
        }
        if (result.risk != null && result.risk.status != "observed") {
            return AlertDecision(shouldSpeak = false, dropReason = "risk_${result.risk.status}")
        }

        val ageMs = (nowElapsedMs.toDouble() - result.capturedElapsedMs).coerceAtLeast(0.0)
        if (ageMs > resultTtlMs) {
            return AlertDecision(shouldSpeak = false, dropReason = "expired_ttl")
        }

        val directive = result.speech
            ?: return AlertDecision(shouldSpeak = false, dropReason = "no_speech")

        if (isMuted) {
            return AlertDecision(shouldSpeak = false, dropReason = "muted")
        }

        val previous = lastSpokenByKey[directive.dedupKey]
        val isUrgent = directive.priority == "urgent"
        if (previous != null) {
            val (lastTimeMs, lastPriority) = previous
            val withinCooldown = (nowElapsedMs - lastTimeMs) < cooldownMs
            val upgradedToUrgent = isUrgent && lastPriority != "urgent"
            if (withinCooldown && !upgradedToUrgent) {
                return AlertDecision(shouldSpeak = false, dropReason = "cooldown_dedup")
            }
        }

        lastSpokenByKey[directive.dedupKey] = nowElapsedMs to directive.priority
        return AlertDecision(
            shouldSpeak = true,
            text = directive.text,
            interruptCurrent = isUrgent,
        )
    }
}

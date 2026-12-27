package com.eyeguide.android.session

import com.eyeguide.android.protocol.PongMessage

/** 只接受本连接实际发出的 ping 的应答；图像结果或任意 pong 都不能延长租约。 */
internal class HeartbeatTracker(
    private val sessionId: String,
    private val connectionId: String,
    val timeoutMs: Long,
    nowMs: Long,
) {
    private var confirmedAtMs = nowMs
    private var confirmedSeq = 0L
    private val pending = linkedMapOf<Long, String>()

    fun remainingMs(nowMs: Long): Long = (timeoutMs - (nowMs - confirmedAtMs)).coerceAtLeast(0L)

    fun sent(seq: Long, nonce: String) {
        pending[seq] = nonce
        // 对异常长的服务端租期也保持内存有界；旧应答保守丢弃。
        if (pending.size > 32) pending.remove(pending.keys.first())
    }

    fun confirm(pong: PongMessage, nowMs: Long): Boolean {
        if (remainingMs(nowMs) == 0L || pong.protocolVersion != "2.0" ||
            pong.sessionId != sessionId || pong.connectionId != connectionId ||
            pong.seq <= confirmedSeq || pending[pong.seq] != pong.nonce) return false
        confirmedAtMs = nowMs
        confirmedSeq = pong.seq
        pending.keys.removeAll { it <= pong.seq }
        return true
    }
}

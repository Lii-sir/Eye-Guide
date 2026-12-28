package com.eyeguide.android.capture

import kotlin.math.max
import kotlin.math.roundToInt

/** 整帧旋转后等比缩放，不裁切；三模型共享编码后画面的归一化坐标。 */
data class FrameGeometry(val rotation: Int, val scale: Float, val width: Int, val height: Int) {
    companion object {
        fun fit(width: Int, height: Int, rotation: Int, maxEdge: Int): FrameGeometry {
            require(width > 0 && height > 0 && rotation in listOf(0, 90, 180, 270))
            require(maxEdge in 320..1920)
            val swap = rotation == 90 || rotation == 270
            val uprightWidth = if (swap) height else width
            val uprightHeight = if (swap) width else height
            // 旋转后的竖屏也必须满足协议 width<=1920、height<=1080；不放大小图。
            val scale = minOf(1f, 1920f / uprightWidth, 1080f / uprightHeight,
                maxEdge.toFloat() / max(uprightWidth, uprightHeight))
            return FrameGeometry(rotation, scale, (uprightWidth * scale).roundToInt().coerceAtLeast(1),
                (uprightHeight * scale).roundToInt().coerceAtLeast(1))
        }
    }
}

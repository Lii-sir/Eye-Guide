package com.eyeguide.android.capture

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class FrameGeometryTest {
    @Test fun uprightDefaultPreservesExistingSmallFrames() {
        val frame = FrameGeometry.fit(640, 480, 90, 1920)
        assertEquals(480, frame.width)
        assertEquals(640, frame.height)
        assertEquals(1f, frame.scale, 0f)
    }

    @Test fun portraitAndLandscapeStayInsideProtocolWithoutCropping() {
        for (rotation in listOf(0, 90, 180, 270)) {
            val frame = FrameGeometry.fit(1920, 1080, rotation, 960)
            assertTrue(frame.width <= 960 && frame.height <= 960)
            val ratio = if (rotation % 180 == 0) 1920.0 / 1080 else 1080.0 / 1920
            assertEquals(ratio, frame.width.toDouble() / frame.height, .003)
        }
        val portrait = FrameGeometry.fit(1920, 1080, 270, 1920)
        assertEquals(1080, portrait.height)
    }
}

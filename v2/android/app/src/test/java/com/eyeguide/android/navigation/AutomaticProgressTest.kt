package com.eyeguide.android.navigation

import com.eyeguide.android.location.LocationFix
import com.eyeguide.android.protocol.*
import com.eyeguide.android.speech.*
import java.time.Instant
import kotlinx.coroutines.*
import kotlinx.coroutines.test.*
import org.junit.Assert.*
import org.junit.Test

/** 全部定位为合成数据，API为受控端口；不调用系统定位或高德。 */
@OptIn(ExperimentalCoroutinesApi::class)
class AutomaticProgressTest {
    @Test fun optInProgressesOnceAndStopRejectsLateResponseAndLocation() = runTest {
        val late = CompletableDeferred<Unit>()
        val api = object : FixtureApi(false) {
            var observations = 0
            var enabledCalls = 0
            override suspend fun chooseAutomaticProgress(routeId: String, choice: AutomaticProgressChoice): NavigationView {
                assertTrue(choice.dataUseAcknowledged)
                enabledCalls++
                route = route.copy(revision = route.revision+1, progressMode = "conservative_auto")
                return route
            }
            override suspend fun observeProgress(routeId: String, fix: ProgressFix): ProgressUpdate {
                observations++
                assertEquals("wgs84", fix.point.coordinateSystem)
                assertEquals(route.revision, fix.expectedRevision)
                if (observations == 3) route = route.copy(revision = route.revision+1, currentStepIndex = 1, instruction = "合成下一段")
                val response = ProgressUpdate(route, observations == 3, if (observations == 3) "advanced" else "collecting")
                if (observations == 4) withContext(NonCancellable) { late.await() }
                return response
            }
        }
        api.route = fixtureRoute(false).copy(automaticProgressAvailable = true,
            origin = Coordinate(0.0, 0.0, "wgs84"), destination = Coordinate(120/111320.0, 0.0, "wgs84"))
        val location = FixtureLocation(); val output = RecordingOutput()
        val speech = SpeechArbiter(output) { testScheduler.currentTime }
        val wall = Instant.parse("2026-01-01T00:00:00Z")
        val controller = NavigationController(api, location, speech, { "synthetic-installation" }, "test",
            UnconfinedTestDispatcher(testScheduler), nowElapsedMs = { testScheduler.currentTime },
            nowInstant = { wall.plusMillis(testScheduler.currentTime) })
        try {
            controller.configure("北京市"); controller.enter(); runCurrent()
            controller.setQuery(true, "起点"); controller.search(true); runCurrent(); controller.select(true, startPlace)
            controller.setQuery(false, "终点"); controller.search(false); runCurrent(); controller.select(false, endPlace)
            controller.plan(); runCurrent(); controller.action("confirm"); runCurrent(); output.done()
            controller.chooseAutomatic(true) // 没有数据使用确认，不能启用或采集。
            assertEquals(0, api.enabledCalls); assertNull(location.result)
            controller.chooseAutomatic(true, true); runCurrent()
            assertTrue(controller.state.value.automaticRunning)
            val before = output.calls.size
            for (index in 1..3) {
                advanceTimeBy(2_000); runCurrent()
                val now = testScheduler.currentTime
                location.result?.invoke(LocationFix(index/111320.0, 0.0, wall.toEpochMilli()+now, now, 1.0))
                runCurrent()
                assertEquals(index, api.observations)
            }
            assertEquals(1, controller.state.value.route?.currentStepIndex)
            assertEquals(before+1, output.calls.size) // collecting不重复播报，只有新版本推进一次。
            output.done()
            advanceTimeBy(2_000); runCurrent()
            val callback = location.result
            val now = testScheduler.currentTime
            callback?.invoke(LocationFix(4/111320.0, 0.0, wall.toEpochMilli()+now, now, 1.0)); runCurrent()
            assertEquals(4, api.observations)
            controller.cancel(); runCurrent()
            val stoppedCount = output.calls.size
            late.complete(Unit); callback?.invoke(LocationFix(0.0, 0.0, 0, 0, 1.0)); runCurrent()
            advanceTimeBy(10_000); runCurrent()
            assertNull(controller.state.value.route); assertFalse(controller.state.value.automaticRunning)
            assertEquals(4, api.observations); assertEquals(stoppedCount, output.calls.size)
        } finally { late.complete(Unit); controller.release(); speech.release(); runCurrent() }
    }

    @Test fun impreciseLocationPausesBeforeUploading() = runTest {
        val api = object : FixtureApi(false) {
            var observations = 0
            override suspend fun chooseAutomaticProgress(routeId: String, choice: AutomaticProgressChoice): NavigationView {
                route = route.copy(revision = route.revision+1, progressMode = "conservative_auto"); return route
            }
            override suspend fun observeProgress(routeId: String, fix: ProgressFix): ProgressUpdate {
                observations++; error("imprecise fix must stay local")
            }
        }
        api.route = fixtureRoute(false).copy(automaticProgressAvailable = true,
            origin = Coordinate(0.0, 0.0, "wgs84"), destination = Coordinate(120/111320.0, 0.0, "wgs84"))
        val location = FixtureLocation(); val output = RecordingOutput()
        val speech = SpeechArbiter(output) { testScheduler.currentTime }
        val controller = NavigationController(api, location, speech, { "installation" }, "test",
            UnconfinedTestDispatcher(testScheduler), nowElapsedMs = { testScheduler.currentTime })
        try {
            controller.configure("北京市"); controller.enter(); runCurrent()
            controller.setQuery(true, "起点"); controller.search(true); runCurrent(); controller.select(true, startPlace)
            controller.setQuery(false, "终点"); controller.search(false); runCurrent(); controller.select(false, endPlace)
            controller.plan(); runCurrent()
            controller.action("confirm"); runCurrent(); controller.chooseAutomatic(true, true); runCurrent()
            advanceTimeBy(2_000); runCurrent()
            location.result?.invoke(LocationFix(0.0, 0.0, 0, testScheduler.currentTime, 30.0)); runCurrent()
            assertFalse(controller.state.value.automaticRunning); assertEquals(0, api.observations)
            assertTrue(controller.state.value.automaticMessage!!.contains("暂停"))
        } finally { controller.release(); speech.release(); runCurrent() }
    }
}

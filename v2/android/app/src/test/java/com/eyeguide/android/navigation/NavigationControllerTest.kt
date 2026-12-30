package com.eyeguide.android.navigation

import com.eyeguide.android.location.*
import com.eyeguide.android.network.*
import com.eyeguide.android.protocol.*
import com.eyeguide.android.speech.*
import java.io.IOException
import kotlinx.coroutines.*
import kotlinx.coroutines.test.*
import org.junit.Assert.*
import org.junit.Test

class FixtureLocation : LocationPort {
    var result: ((LocationFix?) -> Unit)? = null
    override fun request(onResult: (LocationFix?) -> Unit, onError: (String) -> Unit) { result = onResult }
    override fun cancel() = Unit // 故意保留回调，用于验证控制器拒绝迟到结果。
}

val startPlace = MapPlace("start", "演示起点", "非真实地点", Coordinate(116.4,39.9,"gcj02"))
val endPlace = MapPlace("end", "演示终点", "非真实地点", Coordinate(116.401,39.901,"gcj02"))
fun fixtureRoute(demo: Boolean = true) = NavigationView("00000000-0000-0000-0000-000000000001", 0, "preview",
    if (demo) "demo" else "amap", demo, "演示起点", "演示终点", startPlace.point, endPlace.point, 150.0,120.0,
    listOf(WalkingStepView("测试步骤一",70.0,""),WalkingStepView("测试步骤二",80.0,"")),0,
    "请确认路线", "manual", "2099-01-01T00:00:00Z")

open class FixtureApi(val demo: Boolean = true) : NavigationApi {
    var route = fixtureRoute(demo)
    var advanceCalls = 0
    var loseNextAdvance = false
    var planRequest: PlanWalkingRoute? = null
    var currentRoute: NavigationView? = null
    var loseEnd = false
    var confirmGate: CompletableDeferred<Unit>? = null
    override suspend fun registerDevice(request: RegisterDeviceRequest) = DeviceView("00000000-0000-0000-0000-000000000002","user","active")
    override suspend fun getSettings() = SettingsView()
    override suspend fun navigationStatus() = NavigationStatus(if (demo) "demo" else "amap",true,demo,if (demo) "demo" else "configured_not_verified")
    override suspend fun searchPlaces(request: PlaceSearch) = PlaceResults(if (demo) "demo" else "amap",demo,listOf(startPlace,endPlace))
    override suspend fun currentNavigation(deviceId: String) = CurrentNavigation(currentRoute)
    override suspend fun planRoute(request: PlanWalkingRoute, idempotencyKey: String): NavigationView { planRequest=request; return route }
    override suspend fun getRoute(routeId: String) = route
    override suspend fun routeAction(routeId: String, action: String, revision: Int): NavigationView {
        if (action == "confirm") withContext(NonCancellable) { confirmGate?.await() }
        if (revision != route.revision) throw ApiFailure("REVISION_CONFLICT","conflict",false)
        route = when (action) {
            "confirm" -> if (route.state == "active") route else route.copy(state="active", revision=route.revision+1, instruction="测试步骤一")
            "advance" -> { advanceCalls++; if (route.currentStepIndex==0) route.copy(currentStepIndex=1, revision=route.revision+1,instruction="测试步骤二")
                else route.copy(state="completed",revision=route.revision+1,instruction="步骤手动完成") }
            else -> route
        }
        if (action=="advance" && loseNextAdvance) { loseNextAdvance=false; throw IOException("controlled network loss") }
        return route
    }
    override suspend fun endRoute(routeId: String): NavigationView {
        if (loseEnd) throw IOException("controlled stop loss")
        route=route.copy(state="cancelled",revision=route.revision+1);return route
    }
}

@OptIn(ExperimentalCoroutinesApi::class)
class NavigationControllerTest {
    @Test fun candidatesNeedExplicitCurrentSelectionAndSummaryDisambiguatesMissingMetadata() = runTest {
        val api = FixtureApi(); val output = RecordingOutput()
        val speech = SpeechArbiter(output) { testScheduler.currentTime }
        val controller = NavigationController(api, FixtureLocation(), speech, { "installation" }, "test",
            UnconfinedTestDispatcher(testScheduler), nowElapsedMs = { testScheduler.currentTime })
        try {
            controller.configure("北京市"); controller.enter(); runCurrent()
            controller.setQuery(true, "起点"); controller.search(true); runCurrent()
            assertNull(controller.state.value.origin) // 第一条候选也不能自动选中。
            controller.setQuery(true, "其他起点"); controller.select(true, startPlace)
            assertNull(controller.state.value.origin)
            controller.search(true); runCurrent(); controller.select(true, startPlace)
            assertEquals(startPlace, controller.state.value.origin)
            assertTrue(startPlace.selectionSummary.contains("类型待核对"))
            assertTrue(startPlace.selectionSummary.contains("区县未提供"))
            assertFalse(startPlace.selectionSummary.contains("116.4"))
            val hotel = endPlace.copy(name = "旅舍(东单地铁站店)", kind = "poi", typeName = "住宿服务;青年旅舍",
                provider = "amap", district = "东城区")
            assertTrue(hotel.selectionSummary.contains("青年旅舍"))
            assertTrue(hotel.selectionSummary.contains("东城区"))
            assertTrue(hotel.copy(provider = "another_map").selectionSummary.contains("another_map"))
        } finally { controller.release(); speech.release(); runCurrent() }
    }
    @Test fun demoFlowAndUncertainAdvanceSynchronizeWithoutDoubleStep() = runTest {
        val api=FixtureApi();val location=FixtureLocation();val output=RecordingOutput()
        val speech=SpeechArbiter(output) { testScheduler.currentTime }
        val controller=NavigationController(api,location,speech,{"installation"},"test",UnconfinedTestDispatcher(testScheduler),
            nowElapsedMs={testScheduler.currentTime})
        try {
            controller.configure("北京市"); controller.enter(); runCurrent()
            controller.setQuery(true,"起点");controller.search(true);runCurrent();controller.select(true,startPlace)
            controller.setQuery(false,"终点");controller.search(false);runCurrent();controller.select(false,endPlace)
            controller.refreshLocation();location.result?.invoke(LocationFix(1.0,1.0,0,0,5.0));runCurrent()
            controller.useDeviceOrigin();assertFalse(controller.state.value.useDeviceOrigin)
            controller.plan();runCurrent();assertTrue(controller.state.value.preview)
            assertEquals("manual",api.planRequest?.origin?.source)
            controller.action("confirm");runCurrent();assertTrue(controller.state.value.active)
            output.done()
            api.loseNextAdvance=true;controller.action("advance");runCurrent()
            assertTrue(controller.state.value.needsSync)
            controller.action("advance");assertEquals(1,api.advanceCalls)
            controller.retry();runCurrent();assertFalse(controller.state.value.needsSync)
            assertEquals(1,controller.state.value.route?.currentStepIndex)
            controller.action("repeat");runCurrent();output.done()
            controller.action("advance");runCurrent();assertEquals("completed",controller.state.value.route?.state)
            controller.leave()
            api.route=fixtureRoute().copy(state="active", revision=1, instruction="上次活动路线")
            api.currentRoute=api.route
            val spoken=output.calls.size
            controller.enter();runCurrent();assertTrue(controller.state.value.resumeRequired)
            assertEquals(spoken,output.calls.size)
            val advances=api.advanceCalls
            controller.action("advance");assertEquals(advances,api.advanceCalls)
            controller.action("confirm");runCurrent();assertFalse(controller.state.value.resumeRequired)
            api.loseEnd=true;controller.cancel();runCurrent()
            assertNull(controller.state.value.route);assertNotNull(controller.state.value.error)
            val before=output.calls.size
            api.loseEnd=false;controller.retry();runCurrent()
            assertEquals("cancelled",api.route.state);assertNull(controller.state.value.route)
            assertEquals(before,output.calls.size)
        } finally { controller.release();speech.release();runCurrent() }
    }

    @Test fun locationFailureAndStopDiscardLatePositionAndRouteSpeech() = runTest {
        val api=FixtureApi(false);val location=FixtureLocation();val output=RecordingOutput()
        val speech=SpeechArbiter(output) { testScheduler.currentTime }
        val controller=NavigationController(api,location,speech,{"installation"},"test",UnconfinedTestDispatcher(testScheduler),
            nowElapsedMs={testScheduler.currentTime})
        try {
            controller.configure("北京市");controller.enter();runCurrent()
            controller.setQuery(false,"终点");controller.search(false);runCurrent();controller.select(false,endPlace)
            controller.useDeviceOrigin();controller.locationPermissionDenied()
            controller.plan();assertNull(api.planRequest)
            controller.refreshLocation();location.result?.invoke(LocationFix(116.4,39.9,0,-31_000,5.0));runCurrent()
            assertEquals("stale",controller.state.value.locationStatus);controller.plan();assertNull(api.planRequest)
            controller.refreshLocation();val late=location.result
            location.result?.invoke(LocationFix(116.4,39.9,0,testScheduler.currentTime,5.0));runCurrent()
            controller.plan();runCurrent();assertEquals("wgs84",api.planRequest?.origin?.point?.coordinateSystem)
            api.confirmGate=CompletableDeferred();controller.action("confirm");runCurrent()
            controller.cancel();late?.invoke(LocationFix(0.0,0.0,0,0,1.0));api.confirmGate?.complete(Unit);runCurrent()
            assertNull(controller.state.value.route);assertNull(controller.state.value.fix)
            // 已明确选择地点时会播报选点摘要；取消后的迟到路线不能新增播报。
            assertEquals(1, output.calls.size)
        } finally { controller.release();speech.release();runCurrent() }
    }
}

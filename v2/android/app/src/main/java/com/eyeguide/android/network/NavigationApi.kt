package com.eyeguide.android.network

import com.eyeguide.android.protocol.*

interface NavigationApi {
    suspend fun registerDevice(request: RegisterDeviceRequest): DeviceView
    suspend fun getSettings(): SettingsView
    suspend fun navigationStatus(): NavigationStatus
    suspend fun searchPlaces(request: PlaceSearch): PlaceResults
    suspend fun currentNavigation(deviceId: String): CurrentNavigation
    suspend fun planRoute(request: PlanWalkingRoute, idempotencyKey: String): NavigationView
    suspend fun getRoute(routeId: String): NavigationView
    suspend fun routeAction(routeId: String, action: String, revision: Int): NavigationView
    suspend fun endRoute(routeId: String): NavigationView
    suspend fun chooseAutomaticProgress(routeId: String, choice: AutomaticProgressChoice): NavigationView =
        throw ApiFailure("LOCATION_UNAVAILABLE", "当前服务不支持定位推进", false)
    suspend fun observeProgress(routeId: String, fix: ProgressFix): ProgressUpdate =
        throw ApiFailure("LOCATION_UNAVAILABLE", "当前服务不支持定位推进", false)
}

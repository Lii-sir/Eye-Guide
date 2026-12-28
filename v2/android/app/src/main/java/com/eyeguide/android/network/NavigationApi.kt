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
}

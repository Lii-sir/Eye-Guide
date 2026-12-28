package com.eyeguide.android.protocol

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/** 使用后端统一坐标契约；客户端没有供应商SDK或地图Key。 */
@Serializable data class Coordinate(val longitude: Double, val latitude: Double,
    @SerialName("coordinate_system") val coordinateSystem: String)
@Serializable data class MapPlace(@SerialName("place_id") val placeId: String, val name: String,
    val address: String, val point: Coordinate)
@Serializable data class PlaceSearch(val keywords: String, val city: String)
@Serializable data class PlaceResults(val provider: String, @SerialName("is_demo") val isDemo: Boolean,
    val items: List<MapPlace>)
@Serializable data class NavigationStatus(val provider: String, val configured: Boolean,
    @SerialName("is_demo") val isDemo: Boolean, val detail: String,
    @SerialName("progress_mode") val progressMode: String = "manual")
@Serializable data class RouteOrigin(val point: Coordinate, val label: String, val source: String = "manual",
    @SerialName("observed_at") val observedAt: String? = null,
    @SerialName("accuracy_meters") val accuracyMeters: Double? = null)
@Serializable data class PlanWalkingRoute(@SerialName("device_id") val deviceId: String,
    val origin: RouteOrigin, val destination: MapPlace)
@Serializable data class RouteRevision(@SerialName("expected_revision") val expectedRevision: Int)
@Serializable data class AutomaticProgressChoice(@SerialName("expected_revision") val expectedRevision: Int,
    val enabled: Boolean, @SerialName("data_use_acknowledged") val dataUseAcknowledged: Boolean = false)
@Serializable data class ProgressFix(@SerialName("expected_revision") val expectedRevision: Int,
    val sequence: Long, val point: Coordinate, @SerialName("observed_at") val observedAt: String,
    @SerialName("accuracy_meters") val accuracyMeters: Double)
@Serializable data class ProgressUpdate(val route: NavigationView, val advanced: Boolean, val reason: String)
@Serializable data class WalkingStepView(val instruction: String,
    @SerialName("distance_meters") val distanceMeters: Double, val road: String,
    val target: Coordinate? = null)
@Serializable data class NavigationView(
    @SerialName("route_id") val routeId: String, val revision: Int, val state: String,
    val provider: String, @SerialName("is_demo") val isDemo: Boolean,
    @SerialName("origin_label") val originLabel: String,
    @SerialName("destination_label") val destinationLabel: String,
    val origin: Coordinate, val destination: Coordinate,
    @SerialName("distance_meters") val distanceMeters: Double,
    @SerialName("duration_seconds") val durationSeconds: Double,
    val steps: List<WalkingStepView>, @SerialName("current_step_index") val currentStepIndex: Int,
    val instruction: String, @SerialName("location_state") val locationState: String,
    @SerialName("expires_at") val expiresAt: String,
    @SerialName("progress_mode") val progressMode: String = "manual",
    @SerialName("speech_priority") val speechPriority: String = "normal",
    @SerialName("accessibility_verified") val accessibilityVerified: Boolean = false,
    @SerialName("automatic_progress_available") val automaticProgressAvailable: Boolean = false,
    @SerialName("automatic_progress_blocker") val automaticProgressBlocker: String? = null)
@Serializable data class CurrentNavigation(val route: NavigationView? = null)

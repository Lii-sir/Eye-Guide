package com.eyeguide.android.protocol

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/** 使用后端统一坐标契约；客户端没有供应商SDK或地图Key。 */
@Serializable data class Coordinate(val longitude: Double, val latitude: Double,
    @SerialName("coordinate_system") val coordinateSystem: String)
@Serializable data class MapPlace(@SerialName("place_id") val placeId: String, val name: String,
    val address: String, val point: Coordinate, val provider: String? = null, val kind: String = "unknown",
    @SerialName("type_name") val typeName: String? = null, @SerialName("type_code") val typeCode: String? = null,
    val province: String? = null, val city: String? = null, val district: String? = null) {
    val typeLabel: String get() = when (kind) {
        "metro_station" -> "地铁站"
        "metro_entrance" -> "地铁站出入口"
        "bus_stop" -> "公交站"
        "rail_station" -> "轨道车站"
        "entrance" -> "出入口"
        "poi" -> typeName?.split(';')?.filter { it.isNotBlank() }?.distinct()?.joinToString(" / ") ?: "普通地点（细分类别未提供）"
        else -> "类型待核对" + (typeName?.let { "：$it" } ?: "（未提供）")
    }
    val areaLabel: String get() = listOfNotNull(province, city, district).filter { it.isNotBlank() }
        .distinct().joinToString(" ").let { if (district.isNullOrBlank()) "$it 区县未提供".trim() else it }
    val sourceLabel: String get() = when (provider) { "amap" -> "高德地图"; "demo" -> "演示数据"; else -> provider?.takeIf { it.isNotBlank() } ?: "来源未提供" }
    val details: String get() = "$typeLabel；$areaLabel；${address.ifBlank { "详细地址未提供" }}；来源：$sourceLabel"
    val selectionSummary: String get() = "$name；$details"
}
@Serializable data class PlaceSearch(val keywords: String, val city: String)
@Serializable data class PlaceResults(val provider: String, @SerialName("is_demo") val isDemo: Boolean,
    val items: List<MapPlace>)
@Serializable data class NavigationStatus(val provider: String, val configured: Boolean,
    @SerialName("is_demo") val isDemo: Boolean, val detail: String,
    @SerialName("progress_mode") val progressMode: String = "manual")
@Serializable data class RouteOrigin(val point: Coordinate, val label: String, val source: String = "manual",
    @SerialName("observed_at") val observedAt: String? = null,
    @SerialName("accuracy_meters") val accuracyMeters: Double? = null, val place: MapPlace? = null)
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
    @SerialName("automatic_progress_blocker") val automaticProgressBlocker: String? = null,
    @SerialName("origin_place") val originPlace: MapPlace? = null,
    @SerialName("destination_place") val destinationPlace: MapPlace? = null)
@Serializable data class CurrentNavigation(val route: NavigationView? = null)

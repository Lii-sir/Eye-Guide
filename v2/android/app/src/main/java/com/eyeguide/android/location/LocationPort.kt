package com.eyeguide.android.location

import com.eyeguide.android.protocol.Coordinate
import com.eyeguide.android.protocol.RouteOrigin
import java.time.Instant

/** 设备坐标固定是WGS84；换地图服务也不在客户端猜测/换算供应商坐标。 */
data class LocationFix(val longitude: Double, val latitude: Double, val observedWallMs: Long,
    val observedElapsedMs: Long, val accuracyMeters: Double) {
    fun status(nowElapsedMs: Long): String = when {
        !longitude.isFinite() || !latitude.isFinite() || longitude !in -180.0..180.0 || latitude !in -90.0..90.0 -> "unavailable"
        !accuracyMeters.isFinite() || accuracyMeters < 0 -> "unavailable"
        observedElapsedMs > nowElapsedMs + 1_000 -> "unavailable"
        nowElapsedMs - observedElapsedMs > 30_000 -> "stale"
        accuracyMeters > 50 -> "inaccurate"
        else -> "fresh"
    }
    fun origin(): RouteOrigin = RouteOrigin(Coordinate(longitude, latitude, "wgs84"), "设备定位起点", "device",
        Instant.ofEpochMilli(observedWallMs).toString(), accuracyMeters)
}

interface LocationPort {
    /** 仅前台/已授权、主动刷新或明确选择定位推进时调用；cancel必须使迟到回调失效。 */
    fun request(onResult: (LocationFix?) -> Unit, onError: (String) -> Unit)
    fun cancel()
}

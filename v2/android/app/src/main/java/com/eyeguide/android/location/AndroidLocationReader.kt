package com.eyeguide.android.location

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.pm.PackageManager
import android.location.Location
import android.location.LocationManager
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import androidx.core.content.ContextCompat
import androidx.core.location.LocationListenerCompat
import androidx.core.location.LocationManagerCompat
import androidx.core.location.LocationRequestCompat

/** 前台单次请求，最多18秒；由明确选择的定位推进复用，不依赖地图SDK或Google Play。 */
class AndroidLocationReader(context: Context) : LocationPort {
    private val context = context.applicationContext
    private val manager = context.getSystemService(Context.LOCATION_SERVICE) as LocationManager
    private val handler = Handler(Looper.getMainLooper())
    private var listener: LocationListenerCompat? = null
    private var timeout: Runnable? = null
    private var generation = 0L

    @SuppressLint("MissingPermission")
    override fun request(onResult: (LocationFix?) -> Unit, onError: (String) -> Unit) {
        cancel()
        val token = generation
        val fine = ContextCompat.checkSelfPermission(context, Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED
        val coarse = ContextCompat.checkSelfPermission(context, Manifest.permission.ACCESS_COARSE_LOCATION) == PackageManager.PERMISSION_GRANTED
        if (!fine && !coarse) { onError("permission_required"); return }
        if (!LocationManagerCompat.isLocationEnabled(manager)) { onError("disabled"); return }
        var best: LocationFix? = null
        val callback = object : LocationListenerCompat {
            override fun onLocationChanged(value: Location) {
                if (generation != token) return
                val fix = LocationFix(value.longitude, value.latitude, value.time,
                    value.elapsedRealtimeNanos / 1_000_000, if (value.hasAccuracy()) value.accuracy.toDouble() else Double.NaN)
                if (fix.status(SystemClock.elapsedRealtime()) == "fresh") {
                    cancel()
                    onResult(fix)
                } else if (fix.accuracyMeters.isFinite() && (best == null ||
                        fix.status(SystemClock.elapsedRealtime()) == "inaccurate" && best?.status(SystemClock.elapsedRealtime()) != "inaccurate" ||
                        fix.accuracyMeters < (best?.accuracyMeters ?: Double.POSITIVE_INFINITY))) {
                    best = fix
                }
            }
        }
        listener = callback
        try {
            val available = manager.allProviders.toSet()
            val providers = listOf(LocationManager.NETWORK_PROVIDER, LocationManager.GPS_PROVIDER).filter {
                it in available && (it != LocationManager.GPS_PROVIDER || fine) && manager.isProviderEnabled(it)
            }
            if (providers.isEmpty()) { cancel(); onError("unavailable"); return }
            val request = LocationRequestCompat.Builder(1_000).setQuality(LocationRequestCompat.QUALITY_HIGH_ACCURACY)
                .setDurationMillis(18_000).setMaxUpdates(8).build()
            for (provider in providers) LocationManagerCompat.requestLocationUpdates(manager, provider, request,
                ContextCompat.getMainExecutor(context), callback)
            timeout = Runnable {
                if (generation == token) { cancel(); onResult(best) }
            }.also { handler.postDelayed(it, 18_000) }
        } catch (_: SecurityException) {
            cancel(); onError("permission_required")
        } catch (_: Exception) {
            cancel(); onError("unavailable")
        }
    }

    override fun cancel() {
        ++generation
        listener?.let { runCatching { LocationManagerCompat.removeUpdates(manager, it) } }
        listener = null
        timeout?.let { handler.removeCallbacks(it) }
        timeout = null
    }
}

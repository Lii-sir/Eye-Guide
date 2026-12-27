package com.eyeguide.android.capture

import android.content.Context
import android.graphics.Bitmap
import android.os.SystemClock
import android.util.Base64
import androidx.camera.core.CameraSelector
import androidx.camera.core.ImageAnalysis
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.core.content.ContextCompat
import androidx.lifecycle.LifecycleOwner
import java.io.ByteArrayOutputStream
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import kotlin.math.ceil

data class CapturedFrame(
    val jpegBase64: String,
    val width: Int,
    val height: Int,
    val capturedElapsedMs: Double,
)

/**
 * 前台 CameraX 采集器：
 * - 使用 STRATEGY_KEEP_ONLY_LATEST 防止帧队列积压；
 * - 按服务端下发的 upload_fps_limit 节流；
 * - 使用 SystemClock.elapsedRealtime() 记录本机单调时钟，供播报前 TTL 判龄。
 */
class CameraFrameCapturer(private val context: Context) {
    private val executor: ExecutorService = Executors.newSingleThreadExecutor()
    private var cameraProvider: ProcessCameraProvider? = null
    @Volatile
    private var lastEmitElapsedMs: Long = 0L

    fun start(
        lifecycleOwner: LifecycleOwner,
        uploadFpsLimit: Double,
        jpegQuality: Int = 70,
        onFrame: (CapturedFrame) -> Unit,
        onError: (Throwable) -> Unit,
    ) {
        require(uploadFpsLimit.isFinite() && uploadFpsLimit > 0.0) { "服务端上传速率无效" }
        // 向上取整，且不把服务端的小帧率调高，避免持续轻微超出令牌桶限额。
        val minIntervalMs = ceil(1000.0 / uploadFpsLimit.coerceAtMost(30.0)).toLong()
        val future = ProcessCameraProvider.getInstance(context)
        future.addListener({
            runCatching {
                val provider = future.get()
                cameraProvider = provider
                val analysis = ImageAnalysis.Builder()
                    .setBackpressureStrategy(ImageAnalysis.STRATEGY_KEEP_ONLY_LATEST)
                    .setOutputImageFormat(ImageAnalysis.OUTPUT_IMAGE_FORMAT_RGBA_8888)
                    .build()

                analysis.setAnalyzer(executor) { imageProxy ->
                    try {
                        val nowMs = SystemClock.elapsedRealtime()
                        if (nowMs - lastEmitElapsedMs < minIntervalMs) {
                            return@setAnalyzer
                        }
                        lastEmitElapsedMs = nowMs
                        val bitmap = imageProxy.toBitmap()
                        val stream = ByteArrayOutputStream()
                        bitmap.compress(Bitmap.CompressFormat.JPEG, jpegQuality, stream)
                        val bytes = stream.toByteArray()
                        val b64 = Base64.encodeToString(bytes, Base64.NO_WRAP)
                        onFrame(
                            CapturedFrame(
                                jpegBase64 = b64,
                                width = bitmap.width,
                                height = bitmap.height,
                                capturedElapsedMs = nowMs.toDouble(),
                            )
                        )
                    } finally {
                        imageProxy.close()
                    }
                }

                provider.unbindAll()
                provider.bindToLifecycle(
                    lifecycleOwner,
                    CameraSelector.DEFAULT_BACK_CAMERA,
                    analysis,
                )
            }.onFailure(onError)
        }, ContextCompat.getMainExecutor(context))
    }

    fun stop() {
        cameraProvider?.unbindAll()
    }

    fun release() {
        stop()
        executor.shutdown()
    }
}

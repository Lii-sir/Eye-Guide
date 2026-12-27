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
import java.util.concurrent.atomic.AtomicLong
import kotlin.math.ceil

data class CapturedFrame(
    val jpegBase64: String,
    val width: Int,
    val height: Int,
    val capturedElapsedMs: Double,
)

interface FrameCapturer {
    fun start(lifecycleOwner: LifecycleOwner, uploadFpsLimit: Double,
              onFrame: (CapturedFrame) -> Unit, onError: (Throwable) -> Unit)
    fun stop()
    fun release()
}

/**
 * 前台 CameraX 采集器：
 * - 使用 STRATEGY_KEEP_ONLY_LATEST 防止帧队列积压；
 * - 按服务端下发的 upload_fps_limit 节流；
 * - 使用 SystemClock.elapsedRealtime() 记录本机单调时钟，供播报前 TTL 判龄。
 */
class CameraFrameCapturer(private val context: Context) : FrameCapturer {
    private val executor: ExecutorService = Executors.newSingleThreadExecutor()
    private var cameraProvider: ProcessCameraProvider? = null
    private var analysis: ImageAnalysis? = null
    private var released = false
    private val generation = AtomicLong(0L)
    @Volatile
    private var lastEmitElapsedMs: Long = 0L

    override fun start(
        lifecycleOwner: LifecycleOwner,
        uploadFpsLimit: Double,
        onFrame: (CapturedFrame) -> Unit,
        onError: (Throwable) -> Unit,
    ) {
        check(!released) { "摄像头采集器已释放" }
        stop()
        val token = generation.get()
        require(uploadFpsLimit.isFinite() && uploadFpsLimit > 0.0) { "服务端上传速率无效" }
        // 向上取整，且不把服务端的小帧率调高，避免持续轻微超出令牌桶限额。
        val minIntervalMs = ceil(1000.0 / uploadFpsLimit.coerceAtMost(30.0)).toLong()
        val future = ProcessCameraProvider.getInstance(context)
        future.addListener({
            // stop/reconnect 先推进代次；迟到的 CameraProvider 不能重新绑定摄像头。
            if (generation.get() != token || released) return@addListener
            runCatching {
                val provider = future.get()
                cameraProvider = provider
                val nextAnalysis = ImageAnalysis.Builder()
                    .setBackpressureStrategy(ImageAnalysis.STRATEGY_KEEP_ONLY_LATEST)
                    .setOutputImageFormat(ImageAnalysis.OUTPUT_IMAGE_FORMAT_RGBA_8888)
                    .build()

                analysis = nextAnalysis
                nextAnalysis.setAnalyzer(executor) { imageProxy ->
                    try {
                        if (generation.get() != token) return@setAnalyzer
                        val nowMs = SystemClock.elapsedRealtime()
                        if (nowMs - lastEmitElapsedMs < minIntervalMs) {
                            return@setAnalyzer
                        }
                        lastEmitElapsedMs = nowMs
                        val bitmap = imageProxy.toBitmap()
                        val width = bitmap.width
                        val height = bitmap.height
                        val stream = ByteArrayOutputStream()
                        val b64 = try {
                            bitmap.compress(Bitmap.CompressFormat.JPEG, 70, stream)
                            Base64.encodeToString(stream.toByteArray(), Base64.NO_WRAP)
                        } finally {
                            bitmap.recycle()
                        }
                        if (generation.get() != token) return@setAnalyzer
                        onFrame(
                            CapturedFrame(
                                jpegBase64 = b64,
                                width = width,
                                height = height,
                                capturedElapsedMs = nowMs.toDouble(),
                            )
                        )
                    } catch (error: Exception) {
                        if (generation.get() == token) onError(error)
                    } finally {
                        imageProxy.close()
                    }
                }

                provider.unbindAll()
                provider.bindToLifecycle(
                    lifecycleOwner,
                    CameraSelector.DEFAULT_BACK_CAMERA,
                    nextAnalysis,
                )
            }.onFailure { if (generation.get() == token) onError(it) }
        }, ContextCompat.getMainExecutor(context))
    }

    override fun stop() {
        generation.incrementAndGet()
        analysis?.clearAnalyzer()
        analysis = null
        cameraProvider?.unbindAll()
        lastEmitElapsedMs = 0L
    }

    override fun release() {
        released = true
        stop()
        executor.shutdown()
    }
}

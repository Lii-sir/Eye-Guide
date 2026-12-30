package com.eyeguide.android.capture

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Matrix
import android.os.SystemClock
import android.util.Base64
import androidx.camera.core.CameraSelector
import androidx.camera.core.ImageAnalysis
import androidx.camera.core.Preview
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.core.content.ContextCompat
import androidx.lifecycle.LifecycleOwner
import com.eyeguide.android.BuildConfig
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
class CameraFrameCapturer(private val context: Context,
                          private val maxEdge: Int = BuildConfig.CAPTURE_MAX_EDGE) : FrameCapturer {
    init { require(maxEdge in 320..1920) }
    private val executor: ExecutorService = Executors.newSingleThreadExecutor()
    private var cameraProvider: ProcessCameraProvider? = null
    private var analysis: ImageAnalysis? = null
    private var previewUseCase: Preview? = null
    @Volatile
    private var pendingSurfaceProvider: Preview.SurfaceProvider? = null
    private var boundLifecycleOwner: LifecycleOwner? = null
    private var released = false
    private val generation = AtomicLong(0L)
    @Volatile
    private var lastEmitElapsedMs: Long = 0L

    /** 绑定/解绑可选的前台摄像头预览，不影响分析帧流与背压策略。 */
    fun setPreviewSurfaceProvider(surfaceProvider: Preview.SurfaceProvider?) {
        pendingSurfaceProvider = surfaceProvider
        val provider = cameraProvider ?: return
        val owner = boundLifecycleOwner ?: return
        val activeAnalysis = analysis ?: return
        ContextCompat.getMainExecutor(context).execute {
            if (released || cameraProvider !== provider || analysis !== activeAnalysis) return@execute
            runCatching {
                if (surfaceProvider == null) {
                    previewUseCase?.setSurfaceProvider(null)
                    previewUseCase?.let { provider.unbind(it) }
                    previewUseCase = null
                } else {
                    val preview = previewUseCase ?: Preview.Builder().build().also { previewUseCase = it }
                    preview.setSurfaceProvider(surfaceProvider)
                    if (!provider.isBound(preview)) {
                        provider.unbindAll()
                        provider.bindToLifecycle(
                            owner,
                            CameraSelector.DEFAULT_BACK_CAMERA,
                            preview,
                            activeAnalysis,
                        )
                    }
                }
            }
        }
    }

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
                        val source = imageProxy.toBitmap()
                        val geometry = FrameGeometry.fit(source.width, source.height,
                            imageProxy.imageInfo.rotationDegrees, maxEdge)
                        // toBitmap 的像素仍是传感器方向；必须先转正再编码，盲道 ROI 才对应画面下方。
                        val bitmap = try {
                            if (geometry.rotation == 0 && geometry.scale == 1f) source else {
                                val matrix = Matrix().apply {
                                    postRotate(geometry.rotation.toFloat())
                                    postScale(geometry.scale, geometry.scale)
                                }
                                Bitmap.createBitmap(source, 0, 0, source.width, source.height, matrix, true)
                            }
                        } catch (error: Exception) {
                            source.recycle()
                            throw error
                        }
                        if (bitmap !== source) source.recycle()
                        val width = bitmap.width
                        val height = bitmap.height
                        val stream = ByteArrayOutputStream()
                        val b64 = try {
                            check(bitmap.compress(Bitmap.CompressFormat.JPEG, 70, stream)) { "画面 JPEG 编码失败" }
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
                boundLifecycleOwner = lifecycleOwner
                val surface = pendingSurfaceProvider
                if (surface != null) {
                    val preview = Preview.Builder().build().also {
                        it.setSurfaceProvider(surface)
                        previewUseCase = it
                    }
                    provider.bindToLifecycle(
                        lifecycleOwner,
                        CameraSelector.DEFAULT_BACK_CAMERA,
                        preview,
                        nextAnalysis,
                    )
                } else {
                    previewUseCase = null
                    provider.bindToLifecycle(
                        lifecycleOwner,
                        CameraSelector.DEFAULT_BACK_CAMERA,
                        nextAnalysis,
                    )
                }
            }.onFailure { if (generation.get() == token) onError(it) }
        }, ContextCompat.getMainExecutor(context))
    }

    override fun stop() {
        generation.incrementAndGet()
        analysis?.clearAnalyzer()
        analysis = null
        previewUseCase?.setSurfaceProvider(null)
        previewUseCase = null
        boundLifecycleOwner = null
        cameraProvider?.unbindAll()
        lastEmitElapsedMs = 0L
    }

    override fun release() {
        released = true
        stop()
        executor.shutdown()
    }
}

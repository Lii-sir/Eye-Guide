package com.eyeguide.android.ui.components

import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.vector.path
import androidx.compose.ui.unit.dp

/**
 * 轻量级离线矢量图标集（24dp 标准网格），零外部图标库依赖，
 * 确保离线 Gradle 环境可用且保持极小的 APK 体积。
 */
object EyeGuideIcons {
    private fun icon(name: String, block: ImageVector.Builder.() -> Unit): ImageVector =
        ImageVector.Builder(
            name = name,
            defaultWidth = 24.dp,
            defaultHeight = 24.dp,
            viewportWidth = 24f,
            viewportHeight = 24f,
        ).apply(block).build()

    val Play: ImageVector by lazy {
        icon("Play") {
            path(fill = SolidColor(Color.Black)) {
                moveTo(8f, 5.5f)
                verticalLineTo(18.5f)
                lineTo(19f, 12f)
                close()
            }
        }
    }

    val Stop: ImageVector by lazy {
        icon("Stop") {
            path(fill = SolidColor(Color.Black)) {
                moveTo(6.5f, 6.5f)
                horizontalLineTo(17.5f)
                verticalLineTo(17.5f)
                horizontalLineTo(6.5f)
                close()
            }
        }
    }

    val VolumeOn: ImageVector by lazy {
        icon("VolumeOn") {
            path(fill = SolidColor(Color.Black)) {
                moveTo(3f, 9f)
                horizontalLineTo(7f)
                lineTo(12f, 4.5f)
                verticalLineTo(19.5f)
                lineTo(7f, 15f)
                horizontalLineTo(3f)
                close()
            }
            path(
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 2f,
                strokeLineCap = StrokeCap.Round,
            ) {
                moveTo(15.5f, 8.8f)
                quadTo(18f, 12f, 15.5f, 15.2f)
                moveTo(18.2f, 6.2f)
                quadTo(22f, 12f, 18.2f, 17.8f)
            }
        }
    }

    val VolumeOff: ImageVector by lazy {
        icon("VolumeOff") {
            path(fill = SolidColor(Color.Black)) {
                moveTo(3f, 9f)
                horizontalLineTo(7f)
                lineTo(12f, 4.5f)
                verticalLineTo(19.5f)
                lineTo(7f, 15f)
                horizontalLineTo(3f)
                close()
            }
            path(
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 2f,
                strokeLineCap = StrokeCap.Round,
            ) {
                moveTo(15.5f, 9.2f)
                lineTo(20.5f, 14.8f)
                moveTo(20.5f, 9.2f)
                lineTo(15.5f, 14.8f)
            }
        }
    }

    val Navigation: ImageVector by lazy {
        icon("Navigation") {
            path(
                fill = SolidColor(Color.Black),
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 0.6f,
                strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(12f, 3f)
                lineTo(19.5f, 20f)
                lineTo(12f, 16.2f)
                lineTo(4.5f, 20f)
                close()
            }
        }
    }

    val ArrowBack: ImageVector by lazy {
        icon("ArrowBack") {
            path(
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 2.2f,
                strokeLineCap = StrokeCap.Round,
                strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(19f, 12f)
                horizontalLineTo(5f)
                moveTo(11f, 6f)
                lineTo(5f, 12f)
                lineTo(11f, 18f)
            }
        }
    }

    val ChevronDown: ImageVector by lazy {
        icon("ChevronDown") {
            path(
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 2.2f,
                strokeLineCap = StrokeCap.Round,
                strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(6f, 9.5f)
                lineTo(12f, 15.5f)
                lineTo(18f, 9.5f)
            }
        }
    }

    val ChevronUp: ImageVector by lazy {
        icon("ChevronUp") {
            path(
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 2.2f,
                strokeLineCap = StrokeCap.Round,
                strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(6f, 14.5f)
                lineTo(12f, 8.5f)
                lineTo(18f, 14.5f)
            }
        }
    }

    val ChevronRight: ImageVector by lazy {
        icon("ChevronRight") {
            path(
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 2.2f,
                strokeLineCap = StrokeCap.Round,
                strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(9.5f, 6f)
                lineTo(15.5f, 12f)
                lineTo(9.5f, 18f)
            }
        }
    }

    val LocationPin: ImageVector by lazy {
        icon("LocationPin") {
            path(
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 2f,
                strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(12f, 21f)
                curveTo(12f, 21f, 5.5f, 14.8f, 5.5f, 9.8f)
                curveTo(5.5f, 6.2f, 8.4f, 3.3f, 12f, 3.3f)
                curveTo(15.6f, 3.3f, 18.5f, 6.2f, 18.5f, 9.8f)
                curveTo(18.5f, 14.8f, 12f, 21f, 12f, 21f)
                close()
            }
            path(fill = SolidColor(Color.Black)) {
                moveTo(12f, 7.3f)
                curveTo(13.4f, 7.3f, 14.5f, 8.4f, 14.5f, 9.8f)
                curveTo(14.5f, 11.2f, 13.4f, 12.3f, 12f, 12.3f)
                curveTo(10.6f, 12.3f, 9.5f, 11.2f, 9.5f, 9.8f)
                curveTo(9.5f, 8.4f, 10.6f, 7.3f, 12f, 7.3f)
                close()
            }
        }
    }

    val Camera: ImageVector by lazy {
        icon("Camera") {
            path(
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 2f,
                strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(4f, 8f)
                horizontalLineTo(7.5f)
                lineTo(9.2f, 5.5f)
                horizontalLineTo(14.8f)
                lineTo(16.5f, 8f)
                horizontalLineTo(20f)
                curveTo(20.8f, 8f, 21.5f, 8.7f, 21.5f, 9.5f)
                verticalLineTo(17.5f)
                curveTo(21.5f, 18.3f, 20.8f, 19f, 20f, 19f)
                horizontalLineTo(4f)
                curveTo(3.2f, 19f, 2.5f, 18.3f, 2.5f, 17.5f)
                verticalLineTo(9.5f)
                curveTo(2.5f, 8.7f, 3.2f, 8f, 4f, 8f)
                close()
            }
            path(stroke = SolidColor(Color.Black), strokeLineWidth = 1.9f) {
                moveTo(12f, 10.2f)
                curveTo(13.8f, 10.2f, 15.2f, 11.6f, 15.2f, 13.4f)
                curveTo(15.2f, 15.2f, 13.8f, 16.6f, 12f, 16.6f)
                curveTo(10.2f, 16.6f, 8.8f, 15.2f, 8.8f, 13.4f)
                curveTo(8.8f, 11.6f, 10.2f, 10.2f, 12f, 10.2f)
                close()
            }
        }
    }

    val Shield: ImageVector by lazy {
        icon("Shield") {
            path(
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 2f,
                strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(12f, 3f)
                lineTo(19.5f, 6f)
                verticalLineTo(11.6f)
                curveTo(19.5f, 16.3f, 16.3f, 19.8f, 12f, 21.2f)
                curveTo(7.7f, 19.8f, 4.5f, 16.3f, 4.5f, 11.6f)
                verticalLineTo(6f)
                close()
            }
            path(
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 2f,
                strokeLineCap = StrokeCap.Round,
                strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(8.8f, 12.2f)
                lineTo(11.1f, 14.5f)
                lineTo(15.6f, 9.8f)
            }
        }
    }

    val Search: ImageVector by lazy {
        icon("Search") {
            path(stroke = SolidColor(Color.Black), strokeLineWidth = 2.1f) {
                moveTo(11f, 4.5f)
                curveTo(14.6f, 4.5f, 17.5f, 7.4f, 17.5f, 11f)
                curveTo(17.5f, 14.6f, 14.6f, 17.5f, 11f, 17.5f)
                curveTo(7.4f, 17.5f, 4.5f, 14.6f, 4.5f, 11f)
                curveTo(4.5f, 7.4f, 7.4f, 4.5f, 11f, 4.5f)
                close()
            }
            path(
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 2.2f,
                strokeLineCap = StrokeCap.Round,
            ) {
                moveTo(15.8f, 15.8f)
                lineTo(20f, 20f)
            }
        }
    }

    val Repeat: ImageVector by lazy {
        icon("Repeat") {
            path(
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 2f,
                strokeLineCap = StrokeCap.Round,
                strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(17f, 3.8f)
                lineTo(20f, 6.8f)
                lineTo(17f, 9.8f)
                moveTo(4f, 11.5f)
                verticalLineTo(9.5f)
                curveTo(4f, 8f, 5.2f, 6.8f, 6.7f, 6.8f)
                horizontalLineTo(19.5f)
                moveTo(7f, 20.2f)
                lineTo(4f, 17.2f)
                lineTo(7f, 14.2f)
                moveTo(20f, 12.5f)
                verticalLineTo(14.5f)
                curveTo(20f, 16f, 18.8f, 17.2f, 17.3f, 17.2f)
                horizontalLineTo(4.5f)
            }
        }
    }

    val Check: ImageVector by lazy {
        icon("Check") {
            path(
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 2.4f,
                strokeLineCap = StrokeCap.Round,
                strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(5f, 12.5f)
                lineTo(9.8f, 17.2f)
                lineTo(19f, 7.2f)
            }
        }
    }

    val Warning: ImageVector by lazy {
        icon("Warning") {
            path(
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 2f,
                strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(12f, 4f)
                lineTo(21f, 19.5f)
                horizontalLineTo(3f)
                close()
            }
            path(
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 2.1f,
                strokeLineCap = StrokeCap.Round,
            ) {
                moveTo(12f, 9.5f)
                verticalLineTo(13.8f)
                moveTo(12f, 16.8f)
                verticalLineTo(17f)
            }
        }
    }

    val Login: ImageVector by lazy {
        icon("Login") {
            path(
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 2f,
                strokeLineCap = StrokeCap.Round,
                strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(10f, 17f)
                lineTo(15f, 12f)
                lineTo(10f, 7f)
                moveTo(14.5f, 12f)
                horizontalLineTo(3.5f)
                moveTo(14f, 4f)
                horizontalLineTo(18.5f)
                curveTo(19.6f, 4f, 20.5f, 4.9f, 20.5f, 6f)
                verticalLineTo(18f)
                curveTo(20.5f, 19.1f, 19.6f, 20f, 18.5f, 20f)
                horizontalLineTo(14f)
            }
        }
    }

    val Logout: ImageVector by lazy {
        icon("Logout") {
            path(
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 2f,
                strokeLineCap = StrokeCap.Round,
                strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(15.5f, 16.5f)
                lineTo(20f, 12f)
                lineTo(15.5f, 7.5f)
                moveTo(19.5f, 12f)
                horizontalLineTo(9.5f)
                moveTo(11f, 4f)
                horizontalLineTo(6f)
                curveTo(4.9f, 4f, 4f, 4.9f, 4f, 6f)
                verticalLineTo(18f)
                curveTo(4f, 19.1f, 4.9f, 20f, 6f, 20f)
                horizontalLineTo(11f)
            }
        }
    }

    val Sliders: ImageVector by lazy {
        icon("Sliders") {
            path(
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 2f,
                strokeLineCap = StrokeCap.Round,
            ) {
                moveTo(4f, 7f)
                horizontalLineTo(10f)
                moveTo(14f, 7f)
                horizontalLineTo(20f)
                moveTo(4f, 12f)
                horizontalLineTo(14f)
                moveTo(18f, 12f)
                horizontalLineTo(20f)
                moveTo(4f, 17f)
                horizontalLineTo(7f)
                moveTo(11f, 17f)
                horizontalLineTo(20f)
            }
            path(fill = SolidColor(Color.Black)) {
                moveTo(12f, 5f)
                curveTo(13.1f, 5f, 14f, 5.9f, 14f, 7f)
                curveTo(14f, 8.1f, 13.1f, 9f, 12f, 9f)
                curveTo(10.9f, 9f, 10f, 8.1f, 10f, 7f)
                curveTo(10f, 5.9f, 10.9f, 5f, 12f, 5f)
                close()
                moveTo(16f, 10f)
                curveTo(17.1f, 10f, 18f, 10.9f, 18f, 12f)
                curveTo(18f, 13.1f, 17.1f, 14f, 16f, 14f)
                curveTo(14.9f, 14f, 14f, 13.1f, 14f, 12f)
                curveTo(14f, 10.9f, 14.9f, 10f, 16f, 10f)
                close()
                moveTo(9f, 15f)
                curveTo(10.1f, 15f, 11f, 15.9f, 11f, 17f)
                curveTo(11f, 18.1f, 10.1f, 19f, 9f, 19f)
                curveTo(7.9f, 19f, 7f, 18.1f, 7f, 17f)
                curveTo(7f, 15.9f, 7.9f, 15f, 9f, 15f)
                close()
            }
        }
    }

    val BlindRoad: ImageVector by lazy {
        icon("BlindRoad") {
            path(
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 2f,
                strokeLineCap = StrokeCap.Round,
            ) {
                moveTo(6f, 4f)
                lineTo(4.5f, 20f)
                moveTo(18f, 4f)
                lineTo(19.5f, 20f)
                moveTo(10f, 5f)
                verticalLineTo(19f)
                moveTo(14f, 5f)
                verticalLineTo(19f)
            }
        }
    }

    val Refresh: ImageVector by lazy {
        icon("Refresh") {
            path(
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 2f,
                strokeLineCap = StrokeCap.Round,
                strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(19.5f, 12f)
                curveTo(19.5f, 16.1f, 16.1f, 19.5f, 12f, 19.5f)
                curveTo(8.5f, 19.5f, 5.6f, 17.2f, 4.7f, 14f)
                moveTo(4.5f, 12f)
                curveTo(4.5f, 7.9f, 7.9f, 4.5f, 12f, 4.5f)
                curveTo(14.7f, 4.5f, 17.1f, 6f, 18.4f, 8.2f)
                moveTo(15.2f, 8.4f)
                horizontalLineTo(19.2f)
                verticalLineTo(4.4f)
            }
        }
    }

    val Close: ImageVector by lazy {
        icon("Close") {
            path(
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 2.2f,
                strokeLineCap = StrokeCap.Round,
            ) {
                moveTo(6f, 6f)
                lineTo(18f, 18f)
                moveTo(18f, 6f)
                lineTo(6f, 18f)
            }
        }
    }
}

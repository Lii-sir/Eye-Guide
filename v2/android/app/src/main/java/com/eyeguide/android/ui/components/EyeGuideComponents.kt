package com.eyeguide.android.ui.components

import androidx.camera.core.Preview
import androidx.camera.view.PreviewView
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.animation.expandVertically
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.shrinkVertically
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.ui.semantics.Role
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxScope
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import com.eyeguide.android.protocol.BlindRoad
import com.eyeguide.android.protocol.Detection
import com.eyeguide.android.ui.theme.EyeGuideTheme

enum class StatusTone {
    SAFE,
    CAUTION,
    DANGER,
    NEUTRAL,
}

@Composable
fun toneForeground(tone: StatusTone): Color = when (tone) {
    StatusTone.SAFE -> EyeGuideTheme.colors.safe
    StatusTone.CAUTION -> EyeGuideTheme.colors.caution
    StatusTone.DANGER -> EyeGuideTheme.colors.danger
    StatusTone.NEUTRAL -> EyeGuideTheme.colors.neutral
}

@Composable
fun toneContainer(tone: StatusTone): Color = when (tone) {
    StatusTone.SAFE -> EyeGuideTheme.colors.safeContainer
    StatusTone.CAUTION -> EyeGuideTheme.colors.cautionContainer
    StatusTone.DANGER -> EyeGuideTheme.colors.dangerContainer
    StatusTone.NEUTRAL -> EyeGuideTheme.colors.neutralContainer
}

@Composable
fun toneOnContainer(tone: StatusTone): Color = when (tone) {
    StatusTone.SAFE -> EyeGuideTheme.colors.onSafeContainer
    StatusTone.CAUTION -> EyeGuideTheme.colors.onCautionContainer
    StatusTone.DANGER -> EyeGuideTheme.colors.onDangerContainer
    StatusTone.NEUTRAL -> EyeGuideTheme.colors.onNeutralContainer
}

/** 极简 EyeGuide 品牌徽标：外环 + 眼眸轮廓 + 引导视点，支持自定义尺寸。 */
@Composable
fun EyeGuideLogoMark(
    modifier: Modifier = Modifier,
    size: Dp = 44.dp,
    containerColor: Color = MaterialTheme.colorScheme.primary,
    glyphColor: Color = MaterialTheme.colorScheme.onPrimary,
) {
    val accent = EyeGuideTheme.colors.brandAccent
    Surface(
        modifier = modifier.size(size),
        shape = RoundedCornerShape(size * 0.30f),
        color = containerColor,
    ) {
        Canvas(modifier = Modifier.padding(size * 0.18f)) {
            val w = this.size.width
            val h = this.size.height
            val cy = h / 2f
            val eyePath = Path().apply {
                moveTo(w * 0.06f, cy)
                quadraticTo(w * 0.5f, h * 0.02f, w * 0.94f, cy)
                quadraticTo(w * 0.5f, h * 0.98f, w * 0.06f, cy)
                close()
            }
            drawPath(
                path = eyePath,
                color = glyphColor,
                style = Stroke(width = w * 0.085f, cap = StrokeCap.Round),
            )
            drawCircle(
                color = glyphColor,
                radius = w * 0.17f,
                center = Offset(w * 0.5f, cy),
            )
            drawCircle(
                color = accent,
                radius = w * 0.068f,
                center = Offset(w * 0.56f, cy - h * 0.055f),
            )
        }
    }
}

/** 守护中/连接中使用的柔和动态雷达光环图标，直观传达实时感知状态。 */
@Composable
fun RadarPulseBadge(
    tone: StatusTone,
    active: Boolean,
    icon: ImageVector,
    modifier: Modifier = Modifier,
    size: Dp = 64.dp,
) {
    val fg = toneForeground(tone)
    val bg = toneContainer(tone)

    val pulseScale: Float
    val pulseAlpha: Float
    if (active) {
        val transition = rememberInfiniteTransition(label = "radar_pulse")
        val p by transition.animateFloat(
            initialValue = 0f,
            targetValue = 1f,
            animationSpec = infiniteRepeatable(
                animation = tween(durationMillis = 1600),
                repeatMode = RepeatMode.Restart,
            ),
            label = "radar_progress",
        )
        pulseScale = 0.65f + 0.35f * p
        pulseAlpha = (1f - p) * 0.45f
    } else {
        pulseScale = 1f
        pulseAlpha = 0f
    }

    Box(
        modifier = modifier.size(size),
        contentAlignment = Alignment.Center,
    ) {
        if (active) {
            Canvas(modifier = Modifier.fillMaxSize()) {
                drawCircle(
                    color = fg.copy(alpha = pulseAlpha),
                    radius = (this.size.minDimension / 2f) * pulseScale,
                )
            }
        }
        Surface(
            modifier = Modifier.size(size * 0.72f),
            shape = CircleShape,
            color = bg,
            border = BorderStroke(1.5.dp, fg.copy(alpha = 0.55f)),
        ) {
            Box(contentAlignment = Alignment.Center) {
                Icon(
                    imageVector = icon,
                    contentDescription = null,
                    tint = fg,
                    modifier = Modifier.size(size * 0.38f),
                )
            }
        }
    }
}

/** 带语义指示点（可选脉冲）与文字的状态胶囊。 */
@Composable
fun StatusPill(
    label: String,
    tone: StatusTone,
    modifier: Modifier = Modifier,
    pulsing: Boolean = false,
) {
    val fg = toneForeground(tone)
    val bg = toneContainer(tone)
    val onBg = toneOnContainer(tone)

    val pulseAlpha = if (pulsing) {
        val transition = rememberInfiniteTransition(label = "status_pulse")
        val alpha by transition.animateFloat(
            initialValue = 1f,
            targetValue = 0.35f,
            animationSpec = infiniteRepeatable(
                animation = tween(durationMillis = 900),
                repeatMode = RepeatMode.Reverse,
            ),
            label = "dot_alpha",
        )
        alpha
    } else {
        1f
    }

    Surface(
        modifier = modifier,
        shape = RoundedCornerShape(999.dp),
        color = bg,
        border = BorderStroke(1.dp, fg.copy(alpha = 0.32f)),
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 11.dp, vertical = 5.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            Box(
                modifier = Modifier
                    .size(7.dp)
                    .clip(CircleShape)
                    .background(fg.copy(alpha = pulseAlpha)),
            )
            Text(
                text = label,
                style = MaterialTheme.typography.labelMedium,
                color = onBg,
                maxLines = 1,
            )
        }
    }
}

/** 方向感知雷达条：用左 / 中 / 右三区视觉化展示实时障碍物与盲道方位，一眼可辨。 */
@Composable
fun DirectionalRadarPanel(
    detections: List<Detection>,
    blindRoad: BlindRoad?,
    isActive: Boolean,
    modifier: Modifier = Modifier,
) {
    val leftCount = detections.count { it.direction == "left" }
    val centerCount = detections.count { it.direction == "center" }
    val rightCount = detections.count { it.direction == "right" }
    val nearestCenterDist = detections
        .filter { it.direction == "center" && it.distanceMeters != null }
        .minOfOrNull { it.distanceMeters!! }

    val leftTone = when {
        !isActive -> StatusTone.NEUTRAL
        leftCount > 0 -> StatusTone.CAUTION
        else -> StatusTone.SAFE
    }
    val centerTone = when {
        !isActive -> StatusTone.NEUTRAL
        nearestCenterDist != null && nearestCenterDist <= 1.5 -> StatusTone.DANGER
        centerCount > 0 -> StatusTone.CAUTION
        else -> StatusTone.SAFE
    }
    val rightTone = when {
        !isActive -> StatusTone.NEUTRAL
        rightCount > 0 -> StatusTone.CAUTION
        else -> StatusTone.SAFE
    }

    val blindText = when {
        !isActive || blindRoad == null || blindRoad.status == "unavailable" -> "盲道：未检测"
        blindRoad.status == "not_detected" -> "盲道：当前视野未见"
        blindRoad.blocked == true -> "盲道：${directionShort(blindRoad.direction)}被占用"
        else -> "盲道：${directionShort(blindRoad.direction)}延伸"
    }
    val blindTone = when {
        !isActive || blindRoad == null || blindRoad.status != "detected" -> StatusTone.NEUTRAL
        blindRoad.blocked == true -> StatusTone.DANGER
        else -> StatusTone.SAFE
    }

    Column(
        modifier = modifier
            .fillMaxWidth()
            .semantics(mergeDescendants = true) {
                contentDescription = if (isActive) {
                    "方位态势：左侧${leftCount}个目标，正前方${centerCount}个目标，右侧${rightCount}个目标。$blindText"
                } else {
                    "方位态势：辅助未开启"
                }
            },
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            RadarZoneTile(
                directionLabel = "左侧",
                count = leftCount,
                tone = leftTone,
                isActive = isActive,
                modifier = Modifier.weight(1f),
            )
            RadarZoneTile(
                directionLabel = "正前方",
                count = centerCount,
                tone = centerTone,
                isActive = isActive,
                distanceMeters = nearestCenterDist,
                emphasized = true,
                modifier = Modifier.weight(1.18f),
            )
            RadarZoneTile(
                directionLabel = "右侧",
                count = rightCount,
                tone = rightTone,
                isActive = isActive,
                modifier = Modifier.weight(1f),
            )
        }

        // 盲道状态指示条
        Surface(
            shape = RoundedCornerShape(12.dp),
            color = toneContainer(blindTone),
            border = BorderStroke(1.dp, toneForeground(blindTone).copy(alpha = 0.28f)),
            modifier = Modifier.fillMaxWidth(),
        ) {
            Row(
                modifier = Modifier.padding(horizontal = 12.dp, vertical = 9.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Icon(
                    imageVector = EyeGuideIcons.BlindRoad,
                    contentDescription = null,
                    tint = toneForeground(blindTone),
                    modifier = Modifier.size(18.dp),
                )
                Text(
                    text = blindText,
                    style = MaterialTheme.typography.labelLarge,
                    color = toneOnContainer(blindTone),
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }
        }
    }
}

@Composable
private fun RadarZoneTile(
    directionLabel: String,
    count: Int,
    tone: StatusTone,
    isActive: Boolean,
    modifier: Modifier = Modifier,
    distanceMeters: Double? = null,
    emphasized: Boolean = false,
) {
    val fg = toneForeground(tone)
    val bg = toneContainer(tone)
    val onBg = toneOnContainer(tone)
    Surface(
        modifier = modifier,
        shape = RoundedCornerShape(14.dp),
        color = bg,
        border = BorderStroke(
            width = if (emphasized && isActive && count > 0) 2.dp else 1.dp,
            color = fg.copy(alpha = if (emphasized) 0.45f else 0.28f),
        ),
    ) {
        Column(
            modifier = Modifier.padding(vertical = 10.dp, horizontal = 8.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(3.dp),
        ) {
            Text(
                text = directionLabel,
                style = MaterialTheme.typography.labelMedium,
                color = onBg.copy(alpha = 0.85f),
            )
            Text(
                text = when {
                    !isActive -> "—"
                    distanceMeters != null -> String.format("%.1fm", distanceMeters)
                    count > 0 -> "${count} 处"
                    else -> "未见"
                },
                style = MaterialTheme.typography.titleMedium.copy(fontWeight = FontWeight.Bold),
                color = onBg,
                maxLines = 1,
            )
        }
    }
}

private fun directionShort(direction: String): String = when (direction) {
    "left" -> "偏左"
    "center" -> "正前"
    "right" -> "偏右"
    else -> "前方"
}

/** 实时摄像头预览框（带归一化检测框叠加与浮动 HUD 插槽），支持一屏自适应撑满。 */
@Composable
fun CameraPreviewCard(
    detections: List<Detection>,
    onAttachSurface: (Preview.SurfaceProvider?) -> Unit,
    modifier: Modifier = Modifier,
    overlay: @Composable BoxScope.() -> Unit = {},
) {
    val dangerColor = EyeGuideTheme.colors.danger
    val cautionColor = EyeGuideTheme.colors.caution
    val safeColor = EyeGuideTheme.colors.safe

    DisposableEffect(Unit) {
        onDispose { onAttachSurface(null) }
    }

    Box(
        modifier = modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(24.dp))
            .background(Color(0xFF0A1018)),
    ) {
        AndroidView(
            modifier = Modifier.fillMaxSize(),
            factory = { context ->
                PreviewView(context).apply {
                    implementationMode = PreviewView.ImplementationMode.COMPATIBLE
                    scaleType = PreviewView.ScaleType.FILL_CENTER
                    onAttachSurface(surfaceProvider)
                }
            },
            update = { view ->
                onAttachSurface(view.surfaceProvider)
            },
        )

        // 检测框角标叠加（仅在存在合法归一化 bbox 时绘制）
        Canvas(modifier = Modifier.fillMaxSize()) {
            detections.forEach { det ->
                if (det.bbox.size == 4) {
                    val left = det.bbox[0].toFloat().coerceIn(0f, 1f) * size.width
                    val top = det.bbox[1].toFloat().coerceIn(0f, 1f) * size.height
                    val right = det.bbox[2].toFloat().coerceIn(0f, 1f) * size.width
                    val bottom = det.bbox[3].toFloat().coerceIn(0f, 1f) * size.height
                    if (right > left && bottom > top) {
                        val boxColor = when {
                            det.distanceMeters != null && det.distanceMeters <= 1.5 -> dangerColor
                            det.direction == "center" -> cautionColor
                            else -> safeColor
                        }
                        drawRoundRect(
                            color = boxColor,
                            topLeft = Offset(left, top),
                            size = Size(right - left, bottom - top),
                            cornerRadius = CornerRadius(12f, 12f),
                            style = Stroke(width = 5f),
                        )
                    }
                }
            }
        }

        // 顶部柔和暗角渐变，保证浮动胶囊清晰可读
        Box(
            modifier = Modifier
                .fillMaxWidth()
                .height(84.dp)
                .align(Alignment.TopCenter)
                .background(
                    Brush.verticalGradient(
                        colors = listOf(Color.Black.copy(alpha = 0.55f), Color.Transparent),
                    ),
                ),
        )

        // 底部柔和暗角渐变，衬托浮动方位雷达条
        Box(
            modifier = Modifier
                .fillMaxWidth()
                .height(140.dp)
                .align(Alignment.BottomCenter)
                .background(
                    Brush.verticalGradient(
                        colors = listOf(Color.Transparent, Color.Black.copy(alpha = 0.70f)),
                    ),
                ),
        )

        overlay()
    }
}

/** 感知子能力状态胶囊：清晰展示该能力“已就绪 / 未启用”。 */
@Composable
fun CapabilityChip(
    name: String,
    available: Boolean,
    modifier: Modifier = Modifier,
) {
    val tone = if (available) StatusTone.SAFE else StatusTone.NEUTRAL
    val fg = toneForeground(tone)
    val bg = toneContainer(tone)
    val onBg = toneOnContainer(tone)
    Surface(
        modifier = modifier,
        shape = RoundedCornerShape(10.dp),
        color = bg,
        border = BorderStroke(1.dp, fg.copy(alpha = if (available) 0.4f else 0.22f)),
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 10.dp, vertical = 5.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(5.dp),
        ) {
            Icon(
                imageVector = if (available) EyeGuideIcons.Check else EyeGuideIcons.Close,
                contentDescription = null,
                tint = fg,
                modifier = Modifier.size(13.dp),
            )
            Text(
                text = if (available) "$name 已就绪" else "$name 未启用",
                style = MaterialTheme.typography.labelMedium,
                color = onBg,
            )
        }
    }
}

/** 统一风格的清晰卡片容器，带柔和描边，低视力下边界清晰不杂乱。 */
@Composable
fun EyeGuideCard(
    modifier: Modifier = Modifier,
    containerColor: Color = MaterialTheme.colorScheme.surface,
    borderColor: Color = EyeGuideTheme.colors.cardBorder,
    content: @Composable ColumnScope.() -> Unit,
) {
    Card(
        modifier = modifier.fillMaxWidth(),
        shape = MaterialTheme.shapes.large,
        colors = CardDefaults.cardColors(containerColor = containerColor),
        border = BorderStroke(1.dp, borderColor),
        elevation = CardDefaults.cardElevation(defaultElevation = 0.dp),
    ) {
        Column(
            modifier = Modifier.padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
            content = content,
        )
    }
}

/** 渐变品牌横幅卡片（用于未登录引导与核心功能展示）。 */
@Composable
fun BrandHeroCard(
    title: String,
    subtitle: String,
    modifier: Modifier = Modifier,
    content: @Composable ColumnScope.() -> Unit = {},
) {
    val start = EyeGuideTheme.colors.heroStart
    val end = EyeGuideTheme.colors.heroEnd
    val onHero = EyeGuideTheme.colors.onHero
    Box(
        modifier = modifier
            .fillMaxWidth()
            .clip(MaterialTheme.shapes.extraLarge)
            .background(Brush.linearGradient(colors = listOf(start, end)))
            .padding(22.dp),
    ) {
        Column(verticalArrangement = Arrangement.spacedBy(14.dp)) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(14.dp),
            ) {
                EyeGuideLogoMark(
                    size = 52.dp,
                    containerColor = Color.White.copy(alpha = 0.16f),
                    glyphColor = Color.White,
                )
                Column(verticalArrangement = Arrangement.spacedBy(3.dp)) {
                    Text(
                        text = title,
                        style = MaterialTheme.typography.headlineSmall,
                        color = onHero,
                        modifier = Modifier.semantics { heading() },
                    )
                    Text(
                        text = subtitle,
                        style = MaterialTheme.typography.bodyMedium,
                        color = onHero.copy(alpha = 0.86f),
                    )
                }
            }
            content()
        }
    }
}

/** 可折叠面板卡片（用于渐进式披露诊断信息或调试选项，保持手机主屏简洁）。 */
@Composable
fun CollapsibleCard(
    title: String,
    subtitle: String? = null,
    expanded: Boolean,
    onToggle: () -> Unit,
    modifier: Modifier = Modifier,
    icon: ImageVector? = null,
    badgeLabel: String? = null,
    badgeTone: StatusTone = StatusTone.NEUTRAL,
    content: @Composable ColumnScope.() -> Unit,
) {
    EyeGuideCard(modifier = modifier) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .clip(RoundedCornerShape(10.dp))
                .clickable(onClick = onToggle)
                .padding(vertical = 2.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween,
        ) {
            Row(
                modifier = Modifier.weight(1f),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                if (icon != null) {
                    Surface(
                        shape = RoundedCornerShape(10.dp),
                        color = MaterialTheme.colorScheme.surfaceVariant,
                        modifier = Modifier.size(36.dp),
                    ) {
                        Box(contentAlignment = Alignment.Center) {
                            Icon(
                                imageVector = icon,
                                contentDescription = null,
                                tint = MaterialTheme.colorScheme.onSurfaceVariant,
                                modifier = Modifier.size(18.dp),
                            )
                        }
                    }
                }
                Column(modifier = Modifier.weight(1f)) {
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        Text(
                            text = title,
                            style = MaterialTheme.typography.titleMedium,
                            color = MaterialTheme.colorScheme.onSurface,
                        )
                        if (badgeLabel != null) {
                            StatusPill(label = badgeLabel, tone = badgeTone)
                        }
                    }
                    if (subtitle != null) {
                        Text(
                            text = subtitle,
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                }
            }
            Icon(
                imageVector = if (expanded) EyeGuideIcons.ChevronUp else EyeGuideIcons.ChevronDown,
                contentDescription = if (expanded) "收起$title" else "展开$title",
                tint = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.size(22.dp),
            )
        }

        AnimatedVisibility(
            visible = expanded,
            enter = expandVertically() + fadeIn(),
            exit = shrinkVertically() + fadeOut(),
        ) {
            Column(
                modifier = Modifier.padding(top = 4.dp),
                verticalArrangement = Arrangement.spacedBy(12.dp),
                content = content,
            )
        }
    }
}

/** 带语义色左边框与柔和背景的醒目提示条。 */
@Composable
fun BannerNotice(
    text: String,
    tone: StatusTone,
    modifier: Modifier = Modifier,
    title: String? = null,
    icon: ImageVector? = null,
    politeLiveRegion: Boolean = false,
    actionLabel: String? = null,
    onAction: (() -> Unit)? = null,
) {
    val fg = toneForeground(tone)
    val bg = toneContainer(tone)
    val onBg = toneOnContainer(tone)

    Surface(
        modifier = modifier.fillMaxWidth(),
        shape = MaterialTheme.shapes.medium,
        color = bg,
        border = BorderStroke(1.dp, fg.copy(alpha = 0.30f)),
    ) {
        Row(modifier = Modifier.fillMaxWidth()) {
            Box(
                modifier = Modifier
                    .width(4.dp)
                    .heightIn(min = 48.dp)
                    .background(fg),
            )
            Column(
                modifier = Modifier
                    .weight(1f)
                    .padding(horizontal = 12.dp, vertical = 10.dp),
                verticalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                if (title != null || icon != null) {
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(6.dp),
                    ) {
                        if (icon != null) {
                            Icon(
                                imageVector = icon,
                                contentDescription = null,
                                tint = fg,
                                modifier = Modifier.size(16.dp),
                            )
                        }
                        if (title != null) {
                            Text(
                                text = title,
                                style = MaterialTheme.typography.titleMedium,
                                color = onBg,
                            )
                        }
                    }
                }
                Text(
                    text = text,
                    style = MaterialTheme.typography.bodyMedium,
                    color = onBg,
                    modifier = if (politeLiveRegion) {
                        Modifier.semantics { liveRegion = LiveRegionMode.Polite }
                    } else {
                        Modifier
                    },
                )
                if (actionLabel != null && onAction != null) {
                    Spacer(Modifier.height(2.dp))
                    OutlinedButton(
                        onClick = onAction,
                        border = BorderStroke(1.dp, fg.copy(alpha = 0.6f)),
                        shape = RoundedCornerShape(12.dp),
                        modifier = Modifier
                            .fillMaxWidth()
                            .heightIn(min = 48.dp),
                    ) {
                        Text(actionLabel, color = onBg, style = MaterialTheme.typography.labelLarge)
                    }
                }
            }
        }
    }
}

/** 紧凑统计指标瓦片（不启用 liveRegion，避免逐帧数字干扰屏幕阅读器）。 */
@Composable
fun MetricTile(
    label: String,
    value: String,
    modifier: Modifier = Modifier,
) {
    Surface(
        modifier = modifier,
        shape = RoundedCornerShape(14.dp),
        color = MaterialTheme.colorScheme.surfaceVariant.copy(alpha = 0.72f),
    ) {
        Column(
            modifier = Modifier.padding(horizontal = 10.dp, vertical = 10.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(2.dp),
        ) {
            Text(
                text = value,
                style = MaterialTheme.typography.titleLarge.copy(fontWeight = FontWeight.Bold),
                color = MaterialTheme.colorScheme.onSurface,
                maxLines = 1,
            )
            Text(
                text = label,
                style = MaterialTheme.typography.labelMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 1,
            )
        }
    }
}

/** 底部固定操作栏容器，带顶部分割线与 Surface 层次，保证键盘和大字体下永不被遮挡。 */
@Composable
fun BottomActionBarContainer(
    modifier: Modifier = Modifier,
    includeNavBarPadding: Boolean = true,
    content: @Composable ColumnScope.() -> Unit,
) {
    Surface(
        modifier = modifier.fillMaxWidth(),
        color = MaterialTheme.colorScheme.surface,
        tonalElevation = 1.dp,
    ) {
        Column(modifier = Modifier.fillMaxWidth()) {
            HorizontalDivider(color = EyeGuideTheme.colors.subtleDivider)
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .then(if (includeNavBarPadding) Modifier.navigationBarsPadding() else Modifier)
                    .padding(horizontal = 16.dp, vertical = 10.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp),
                content = content,
            )
        }
    }
}

/** 底部三标签导航项描述。 */
data class EyeGuideNavTabItem(
    val id: String,
    val label: String,
    val icon: ImageVector,
    val showActiveDot: Boolean = false,
)

/**
 * 面向盲人/低视力优化的底部三标签导航栏：
 * 大热区（>=64dp）、高对比选中胶囊、清晰图标+文字与 TalkBack 选中语义。
 */
@Composable
fun EyeGuideBottomNavBar(
    items: List<EyeGuideNavTabItem>,
    selectedId: String,
    onSelect: (String) -> Unit,
    modifier: Modifier = Modifier,
) {
    Surface(
        modifier = modifier.fillMaxWidth(),
        color = MaterialTheme.colorScheme.surface,
        tonalElevation = 3.dp,
        shadowElevation = 8.dp,
    ) {
        Column(modifier = Modifier.fillMaxWidth()) {
            HorizontalDivider(color = EyeGuideTheme.colors.subtleDivider)
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .navigationBarsPadding()
                    .selectableGroup()
                    .padding(horizontal = 12.dp, vertical = 6.dp),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                items.forEach { item ->
                    val selected = item.id == selectedId
                    val contentColor = if (selected) {
                        MaterialTheme.colorScheme.primary
                    } else {
                        MaterialTheme.colorScheme.onSurfaceVariant
                    }
                    Surface(
                        modifier = Modifier
                            .weight(1f)
                            .heightIn(min = 58.dp)
                            .clip(RoundedCornerShape(16.dp))
                            .selectable(selected = selected, role = Role.Tab, onClick = { onSelect(item.id) }),
                        shape = RoundedCornerShape(16.dp),
                        color = if (selected) {
                            MaterialTheme.colorScheme.primaryContainer.copy(alpha = 0.85f)
                        } else {
                            Color.Transparent
                        },
                    ) {
                        Column(
                            modifier = Modifier.padding(vertical = 7.dp, horizontal = 4.dp),
                            horizontalAlignment = Alignment.CenterHorizontally,
                            verticalArrangement = Arrangement.spacedBy(3.dp),
                        ) {
                            Box {
                                Icon(
                                    imageVector = item.icon,
                                    contentDescription = null,
                                    tint = contentColor,
                                    modifier = Modifier.size(22.dp),
                                )
                                if (item.showActiveDot) {
                                    Box(
                                        modifier = Modifier
                                            .size(8.dp)
                                            .align(Alignment.TopEnd)
                                            .clip(CircleShape)
                                            .background(EyeGuideTheme.colors.safe),
                                    )
                                }
                            }
                            Text(
                                text = item.label,
                                style = MaterialTheme.typography.labelMedium.copy(
                                    fontWeight = if (selected) FontWeight.Bold else FontWeight.Medium,
                                ),
                                color = contentColor,
                                maxLines = 1,
                            )
                        }
                    }
                }
            }
        }
    }
}

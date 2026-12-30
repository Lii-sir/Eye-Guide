package com.eyeguide.android.ui.components

import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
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
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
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

/** 极简 EyeGuide 品牌徽标：外环 + 眼眸轮廓 + 引导视点，零外部资源依赖。 */
@Composable
fun EyeGuideLogoMark(modifier: Modifier = Modifier) {
    val primary = MaterialTheme.colorScheme.primary
    val onPrimary = MaterialTheme.colorScheme.onPrimary
    val accent = EyeGuideTheme.colors.brandAccent
    Surface(
        modifier = modifier.size(44.dp),
        shape = RoundedCornerShape(14.dp),
        color = primary,
    ) {
        Canvas(modifier = Modifier.padding(8.dp)) {
            val w = size.width
            val h = size.height
            val cy = h / 2f
            val eyePath = Path().apply {
                moveTo(w * 0.08f, cy)
                quadraticTo(w * 0.5f, h * 0.05f, w * 0.92f, cy)
                quadraticTo(w * 0.5f, h * 0.95f, w * 0.08f, cy)
                close()
            }
            drawPath(
                path = eyePath,
                color = onPrimary,
                style = Stroke(width = w * 0.09f, cap = StrokeCap.Round),
            )
            drawCircle(
                color = onPrimary,
                radius = w * 0.17f,
                center = Offset(w * 0.5f, cy),
            )
            drawCircle(
                color = accent,
                radius = w * 0.07f,
                center = Offset(w * 0.55f, cy - h * 0.05f),
            )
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
        border = BorderStroke(1.dp, fg.copy(alpha = 0.35f)),
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 12.dp, vertical = 6.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(7.dp),
        ) {
            Box(
                modifier = Modifier
                    .size(8.dp)
                    .clip(CircleShape)
                    .background(fg.copy(alpha = pulseAlpha)),
            )
            Text(
                text = label,
                style = MaterialTheme.typography.labelMedium,
                color = onBg,
            )
        }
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
        border = BorderStroke(1.dp, fg.copy(alpha = if (available) 0.4f else 0.25f)),
    ) {
        Text(
            text = if (available) "$name 已就绪" else "$name 未启用",
            style = MaterialTheme.typography.labelMedium,
            color = onBg,
            modifier = Modifier.padding(horizontal = 10.dp, vertical = 5.dp),
        )
    }
}

/** 统一风格的清晰卡片容器，带高对比度边框，方便低视力用户区分模块边界。 */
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
            modifier = Modifier.padding(18.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
            content = content,
        )
    }
}

/** 带语义色左边框与柔和背景的醒目提示条。 */
@Composable
fun BannerNotice(
    text: String,
    tone: StatusTone,
    modifier: Modifier = Modifier,
    title: String? = null,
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
        border = BorderStroke(1.dp, fg.copy(alpha = 0.35f)),
    ) {
        Row(modifier = Modifier.fillMaxWidth()) {
            Box(
                modifier = Modifier
                    .width(5.dp)
                    .heightIn(min = 52.dp)
                    .background(fg),
            )
            Column(
                modifier = Modifier
                    .weight(1f)
                    .padding(horizontal = 14.dp, vertical = 12.dp),
                verticalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                if (title != null) {
                    Text(
                        text = title,
                        style = MaterialTheme.typography.titleMedium,
                        color = onBg,
                    )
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
                        modifier = Modifier
                            .fillMaxWidth()
                            .heightIn(min = 48.dp),
                    ) {
                        Text(actionLabel, color = onBg)
                    }
                }
            }
        }
    }
}

/** 分区标题（带 heading 语义，方便 TalkBack 跳转）。 */
@Composable
fun SectionHeader(
    title: String,
    subtitle: String? = null,
    modifier: Modifier = Modifier,
) {
    Column(
        modifier = modifier.fillMaxWidth(),
        verticalArrangement = Arrangement.spacedBy(2.dp),
    ) {
        Text(
            text = title,
            style = MaterialTheme.typography.titleLarge,
            color = MaterialTheme.colorScheme.onBackground,
            modifier = Modifier.semantics { heading() },
        )
        if (subtitle != null) {
            Text(
                text = subtitle,
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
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
        color = MaterialTheme.colorScheme.surfaceVariant.copy(alpha = 0.7f),
    ) {
        Column(
            modifier = Modifier.padding(horizontal = 12.dp, vertical = 10.dp),
            verticalArrangement = Arrangement.spacedBy(2.dp),
        ) {
            Text(
                text = value,
                style = MaterialTheme.typography.titleLarge.copy(fontWeight = FontWeight.Bold),
                color = MaterialTheme.colorScheme.onSurface,
            )
            Text(
                text = label,
                style = MaterialTheme.typography.labelMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
}

/** 底部固定操作栏容器，带顶部分割线与 Surface 层次，保证键盘和大字体下永不被遮挡。 */
@Composable
fun BottomActionBarContainer(
    modifier: Modifier = Modifier,
    content: @Composable ColumnScope.() -> Unit,
) {
    Surface(
        modifier = modifier.fillMaxWidth(),
        color = MaterialTheme.colorScheme.surface,
        tonalElevation = 2.dp,
        shadowElevation = 6.dp,
    ) {
        Column(modifier = Modifier.fillMaxWidth()) {
            HorizontalDivider(color = EyeGuideTheme.colors.subtleDivider)
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .navigationBarsPadding()
                    .padding(horizontal = 20.dp, vertical = 14.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp),
                content = content,
            )
        }
    }
}

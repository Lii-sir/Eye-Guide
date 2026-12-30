package com.eyeguide.android.ui

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.eyeguide.android.navigation.NavigationUiState
import com.eyeguide.android.protocol.MapPlace
import com.eyeguide.android.ui.components.BannerNotice
import com.eyeguide.android.ui.components.BottomActionBarContainer
import com.eyeguide.android.ui.components.EyeGuideCard
import com.eyeguide.android.ui.components.EyeGuideIcons
import com.eyeguide.android.ui.components.StatusPill
import com.eyeguide.android.ui.components.StatusTone
import com.eyeguide.android.ui.theme.EyeGuideTheme

/** 无地图图片依赖：候选、预览和当前步骤均可直接被TalkBack逐项读取。 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun NavigationScreen(
    state: NavigationUiState,
    muted: Boolean,
    assistStatus: String,
    assistRunning: Boolean,
    onCity: (String) -> Unit,
    onQuery: (Boolean, String) -> Unit,
    onSearch: (Boolean) -> Unit,
    onSelect: (Boolean, MapPlace) -> Unit,
    onUseLocation: () -> Unit,
    onManualOrigin: () -> Unit,
    onRefreshLocation: () -> Unit,
    onLocationSettings: () -> Unit,
    onAppSettings: () -> Unit,
    onPlan: () -> Unit,
    onAction: (String) -> Unit,
    onRetry: () -> Unit,
    onReplan: () -> Unit,
    onCancel: () -> Unit,
    onBack: () -> Unit,
    onStopAll: () -> Unit,
    onStartAssist: () -> Unit,
    onMute: () -> Unit,
    onAutomatic: (Boolean) -> Unit,
    embeddedInTabs: Boolean = false,
) {
    val haptics = LocalHapticFeedback.current
    var showAutomaticConsent by remember { mutableStateOf(false) }

    if (showAutomaticConsent) {
        AlertDialog(
            onDismissRequest = { showAutomaticConsent = false },
            shape = MaterialTheme.shapes.extraLarge,
            title = { Text("选择保守定位推进（未实地验证）", style = MaterialTheme.typography.titleLarge) },
            text = {
                Text(
                    "仅前台获取新定位并发送给你的服务器，最多每2秒一次；不保存位置轨迹，不逐点发送给地图商。" +
                        "证据不足、断网或离开页面会暂停。仅推进步骤，不判断道路安全或实际到达，最后一步仍需手动确认。",
                    style = MaterialTheme.typography.bodyMedium,
                )
            },
            confirmButton = {
                Button(onClick = { showAutomaticConsent = false; onAutomatic(true) }) {
                    Text("同意数据使用并选择")
                }
            },
            dismissButton = {
                TextButton(onClick = { showAutomaticConsent = false }) {
                    Text("继续手动")
                }
            },
        )
    }

    BackHandler(onBack = onBack)

    Scaffold(
        modifier = Modifier.imePadding(),
        containerColor = MaterialTheme.colorScheme.background,
        topBar = {
            // 原生移动端 TopBar：把返回动作上移，大幅释放手机中下部内容空间。
            Surface(
                color = MaterialTheme.colorScheme.surface,
                tonalElevation = 1.dp,
            ) {
                Column(modifier = Modifier.statusBarsPadding()) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = if (embeddedInTabs) 18.dp else 8.dp, vertical = 10.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        if (!embeddedInTabs) {
                            IconButton(
                                onClick = {
                                    haptics.performHapticFeedback(HapticFeedbackType.TextHandleMove)
                                    onBack()
                                },
                                modifier = Modifier
                                    .size(48.dp)
                                    .semantics {
                                        contentDescription = if (state.active || state.preview) "结束导航并返回辅助" else "返回辅助"
                                    },
                            ) {
                                Icon(
                                    imageVector = EyeGuideIcons.ArrowBack,
                                    contentDescription = null,
                                    tint = MaterialTheme.colorScheme.onSurface,
                                    modifier = Modifier.size(22.dp),
                                )
                            }
                        }
                        Text(
                            text = "路线导航",
                            style = MaterialTheme.typography.titleLarge.copy(fontWeight = FontWeight.Bold),
                            modifier = Modifier
                                .weight(1f)
                                .padding(horizontal = if (embeddedInTabs) 0.dp else 4.dp)
                                .semantics { heading() },
                        )
                        StatusPill(
                            label = if (assistRunning) "避障守护中" else "避障未开启",
                            tone = if (assistRunning) StatusTone.SAFE else StatusTone.NEUTRAL,
                            pulsing = assistRunning,
                        )
                    }
                    HorizontalDivider(color = EyeGuideTheme.colors.subtleDivider)
                }
            }
        },
        bottomBar = {
            // 精简为 2 行高效率拇指区：1 行主 CTA + 1 行快捷控制（静音 / 结束 / 停止全部）。
            BottomActionBarContainer(includeNavBarPadding = !embeddedInTabs) {
                when {
                    state.needsSync -> Button(
                        onClick = {
                            haptics.performHapticFeedback(HapticFeedbackType.TextHandleMove)
                            onRetry()
                        },
                        enabled = !state.busy,
                        shape = MaterialTheme.shapes.medium,
                        modifier = Modifier
                            .fillMaxWidth()
                            .heightIn(min = 58.dp),
                    ) {
                        Icon(EyeGuideIcons.Refresh, contentDescription = null, modifier = Modifier.size(20.dp))
                        Spacer(Modifier.width(8.dp))
                        Text("同步路线（不重复推进）", style = MaterialTheme.typography.titleMedium)
                    }

                    state.resumeRequired -> Button(
                        onClick = {
                            haptics.performHapticFeedback(HapticFeedbackType.LongPress)
                            onAction("confirm")
                        },
                        enabled = !state.busy,
                        shape = MaterialTheme.shapes.medium,
                        modifier = Modifier
                            .fillMaxWidth()
                            .heightIn(min = 58.dp),
                    ) {
                        Icon(EyeGuideIcons.Play, contentDescription = null, modifier = Modifier.size(20.dp))
                        Spacer(Modifier.width(8.dp))
                        Text("确认继续这条路线", style = MaterialTheme.typography.titleMedium)
                    }

                    state.active -> Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(10.dp),
                    ) {
                        Button(
                            onClick = {
                                haptics.performHapticFeedback(HapticFeedbackType.LongPress)
                                onAction("advance")
                            },
                            enabled = !state.busy,
                            shape = MaterialTheme.shapes.medium,
                            modifier = Modifier
                                .weight(1.3f)
                                .heightIn(min = 60.dp),
                        ) {
                            Icon(EyeGuideIcons.Check, contentDescription = null, modifier = Modifier.size(20.dp))
                            Spacer(Modifier.width(6.dp))
                            Text("完成当前步", style = MaterialTheme.typography.titleMedium)
                        }
                        FilledTonalButton(
                            onClick = {
                                haptics.performHapticFeedback(HapticFeedbackType.TextHandleMove)
                                onAction("repeat")
                            },
                            enabled = !state.busy,
                            shape = MaterialTheme.shapes.medium,
                            modifier = Modifier
                                .weight(1f)
                                .heightIn(min = 60.dp),
                        ) {
                            Icon(EyeGuideIcons.Repeat, contentDescription = null, modifier = Modifier.size(18.dp))
                            Spacer(Modifier.width(6.dp))
                            Text("重复指令", style = MaterialTheme.typography.titleMedium)
                        }
                    }

                    state.preview -> Button(
                        onClick = {
                            haptics.performHapticFeedback(HapticFeedbackType.LongPress)
                            onAction("confirm")
                        },
                        enabled = !state.busy && state.route?.locationState in setOf("manual", "fresh"),
                        shape = MaterialTheme.shapes.medium,
                        modifier = Modifier
                            .fillMaxWidth()
                            .heightIn(min = 58.dp),
                    ) {
                        Icon(EyeGuideIcons.Navigation, contentDescription = null, modifier = Modifier.size(20.dp))
                        Spacer(Modifier.width(8.dp))
                        Text("确认起终点，开始手动导航", style = MaterialTheme.typography.titleMedium)
                    }

                    state.route == null -> Button(
                        onClick = {
                            haptics.performHapticFeedback(HapticFeedbackType.LongPress)
                            onPlan()
                        },
                        enabled = state.canPlan && !state.busy,
                        shape = MaterialTheme.shapes.medium,
                        modifier = Modifier
                            .fillMaxWidth()
                            .heightIn(min = 58.dp),
                    ) {
                        Icon(EyeGuideIcons.Navigation, contentDescription = null, modifier = Modifier.size(20.dp))
                        Spacer(Modifier.width(8.dp))
                        Text("预览步行路线", style = MaterialTheme.typography.titleMedium)
                    }

                    else -> Button(
                        onClick = onReplan,
                        shape = MaterialTheme.shapes.medium,
                        modifier = Modifier
                            .fillMaxWidth()
                            .heightIn(min = 56.dp),
                    ) {
                        Icon(EyeGuideIcons.Refresh, contentDescription = null, modifier = Modifier.size(18.dp))
                        Spacer(Modifier.width(8.dp))
                        Text("重新规划", style = MaterialTheme.typography.titleMedium)
                    }
                }

                // 紧凑次级控制行（三等分，文案简练，小屏手机绝不换行错位）
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    OutlinedButton(
                        onClick = {
                            haptics.performHapticFeedback(HapticFeedbackType.TextHandleMove)
                            onMute()
                        },
                        shape = MaterialTheme.shapes.medium,
                        border = BorderStroke(
                            width = if (muted) 2.dp else 1.dp,
                            color = if (muted) EyeGuideTheme.colors.caution else MaterialTheme.colorScheme.outline,
                        ),
                        colors = ButtonDefaults.outlinedButtonColors(
                            containerColor = if (muted) EyeGuideTheme.colors.cautionContainer else MaterialTheme.colorScheme.surface,
                            contentColor = if (muted) EyeGuideTheme.colors.onCautionContainer else MaterialTheme.colorScheme.onSurface,
                        ),
                        modifier = Modifier
                            .weight(1f)
                            .heightIn(min = 50.dp)
                            .semantics {
                                stateDescription = if (muted) "全部提示已静音" else "声音已开启"
                            },
                    ) {
                        Icon(
                            imageVector = if (muted) EyeGuideIcons.VolumeOff else EyeGuideIcons.VolumeOn,
                            contentDescription = null,
                            modifier = Modifier.size(16.dp),
                        )
                        Spacer(Modifier.width(4.dp))
                        Text(if (muted) "取消静音" else "静音", style = MaterialTheme.typography.labelLarge)
                    }

                    OutlinedButton(
                        onClick = onCancel,
                        shape = MaterialTheme.shapes.medium,
                        modifier = Modifier
                            .weight(1f)
                            .heightIn(min = 50.dp),
                    ) {
                        Text(
                            text = if (state.busy) "取消操作" else "结束导航",
                            style = MaterialTheme.typography.labelLarge,
                        )
                    }

                    Button(
                        onClick = {
                            haptics.performHapticFeedback(HapticFeedbackType.LongPress)
                            onStopAll()
                        },
                        shape = MaterialTheme.shapes.medium,
                        colors = ButtonDefaults.buttonColors(
                            containerColor = MaterialTheme.colorScheme.error,
                            contentColor = MaterialTheme.colorScheme.onError,
                        ),
                        modifier = Modifier
                            .weight(1f)
                            .heightIn(min = 50.dp),
                    ) {
                        Icon(EyeGuideIcons.Stop, contentDescription = null, modifier = Modifier.size(15.dp))
                        Spacer(Modifier.width(4.dp))
                        Text("停止全部", style = MaterialTheme.typography.labelLarge)
                    }
                }
            }
        },
    ) { padding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding)
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 18.dp, vertical = 14.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            if (state.status?.isDemo == true) {
                BannerNotice(
                    title = "演示模式",
                    text = "地点与路线为模拟数据，不可用于实际出行。",
                    tone = StatusTone.DANGER,
                    icon = EyeGuideIcons.Warning,
                )
            }

            // 简洁状态栏 + 联动开启避障
            EyeGuideCard {
                Text(
                    text = state.message,
                    style = MaterialTheme.typography.titleMedium,
                    modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite },
                )
                if (state.busy) {
                    LinearProgressIndicator(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clip(RoundedCornerShape(999.dp)),
                        color = MaterialTheme.colorScheme.primary,
                    )
                }
                state.error?.let { err ->
                    BannerNotice(
                        title = "操作提示",
                        text = err,
                        tone = StatusTone.DANGER,
                        icon = EyeGuideIcons.Warning,
                        politeLiveRegion = true,
                        actionLabel = if (state.needsSync) "同步当前路线" else "重试",
                        onAction = if (!state.busy) onRetry else null,
                    )
                }
                if (!assistRunning) {
                    HorizontalDivider(color = EyeGuideTheme.colors.subtleDivider)
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text(
                            text = "避障：$assistStatus",
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                            modifier = Modifier.weight(1f),
                        )
                        FilledTonalButton(
                            onClick = onStartAssist,
                            shape = RoundedCornerShape(12.dp),
                            modifier = Modifier.heightIn(min = 44.dp),
                        ) {
                            Icon(EyeGuideIcons.Shield, contentDescription = null, modifier = Modifier.size(16.dp))
                            Spacer(Modifier.width(6.dp))
                            Text("开启避障", style = MaterialTheme.typography.labelLarge)
                        }
                    }
                }
            }

            val route = state.route
            if (route == null) {
                LocationCard(state, onRefreshLocation, onLocationSettings, onAppSettings)

                EyeGuideCard {
                    Text(
                        text = "规划步行路线",
                        style = MaterialTheme.typography.titleLarge,
                        modifier = Modifier.semantics { heading() },
                    )
                    OutlinedTextField(
                        value = state.city,
                        onValueChange = onCity,
                        enabled = !state.busy,
                        label = { Text("城市或城市代码") },
                        singleLine = true,
                        shape = RoundedCornerShape(14.dp),
                        modifier = Modifier.fillMaxWidth(),
                    )

                    HorizontalDivider(color = EyeGuideTheme.colors.subtleDivider)

                    // 起点区
                    StepSectionHeader(number = "1", title = "选择起点")
                    if (state.useDeviceOrigin) {
                        BannerNotice(
                            title = "已选用设备定位",
                            text = "规划时发送 WGS84 坐标、采集时间和精度。",
                            tone = StatusTone.SAFE,
                            icon = EyeGuideIcons.LocationPin,
                        )
                        OutlinedButton(
                            onClick = onManualOrigin,
                            shape = MaterialTheme.shapes.medium,
                            modifier = Modifier
                                .fillMaxWidth()
                                .heightIn(min = 50.dp),
                        ) { Text("改用手动起点") }
                    } else {
                        SelectedPlaceChip(
                            label = "起点",
                            value = state.origin?.name,
                            emptyHint = "尚未选择起点",
                        )
                        SearchField(true, state.originQuery, state.originCandidates, state.busy, onQuery, onSearch, onSelect)
                        OutlinedButton(
                            onClick = onUseLocation,
                            enabled = state.status?.isDemo == false && !state.busy,
                            shape = MaterialTheme.shapes.medium,
                            modifier = Modifier
                                .fillMaxWidth()
                                .heightIn(min = 50.dp),
                        ) {
                            Icon(EyeGuideIcons.LocationPin, contentDescription = null, modifier = Modifier.size(18.dp))
                            Spacer(Modifier.width(6.dp))
                            Text("使用当前位置为起点")
                        }
                    }

                    HorizontalDivider(color = EyeGuideTheme.colors.subtleDivider)

                    // 目的地区
                    StepSectionHeader(number = "2", title = "选择目的地")
                    SelectedPlaceChip(
                        label = "目的地",
                        value = state.destination?.name,
                        emptyHint = "尚未选择目的地",
                    )
                    SearchField(false, state.destinationQuery, state.destinationCandidates, state.busy, onQuery, onSearch, onSelect)
                }

                Text(
                    text = "路线仅供辅助参考，不代表前方安全可通行；默认手动确认步骤，最后一步始终由你核对。",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.padding(horizontal = 4.dp),
                )
            } else {
                // 路线指令主卡（渐变突出当前指引，视觉清晰如旗舰导航 App）
                Box(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(MaterialTheme.shapes.extraLarge)
                        .background(
                            Brush.linearGradient(
                                colors = listOf(EyeGuideTheme.colors.heroStart, EyeGuideTheme.colors.heroEnd),
                            ),
                        )
                        .padding(18.dp),
                ) {
                    Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Text(
                                text = if (state.active) "正在导航" else "路线预览",
                                style = MaterialTheme.typography.labelLarge,
                                color = Color.White.copy(alpha = 0.85f),
                            )
                            Surface(
                                shape = RoundedCornerShape(999.dp),
                                color = Color.White.copy(alpha = 0.18f),
                            ) {
                                Text(
                                    text = when (route.provider) {
                                        "amap" -> "高德地图"
                                        "demo" -> "演示数据"
                                        else -> route.provider
                                    },
                                    style = MaterialTheme.typography.labelMedium,
                                    color = Color.White,
                                    modifier = Modifier.padding(horizontal = 10.dp, vertical = 4.dp),
                                )
                            }
                        }

                        // 不设置自动 liveRegion，避免与单一 TTS 仲裁重复播报；可由 TalkBack 聚焦读取。
                        Text(
                            text = route.instruction,
                            style = MaterialTheme.typography.headlineSmall.copy(fontWeight = FontWeight.Bold),
                            color = Color.White,
                            modifier = Modifier.semantics { heading() },
                        )

                        state.speechMessage?.let { speechHint ->
                            Text(
                                text = speechHint,
                                style = MaterialTheme.typography.bodyMedium,
                                color = Color.White.copy(alpha = 0.88f),
                            )
                        }

                        if (state.active && route.steps.isNotEmpty()) {
                            val stepNumber = (route.currentStepIndex + 1).coerceIn(1, route.steps.size)
                            val progress = stepNumber.toFloat() / route.steps.size.toFloat()
                            Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                                Row(
                                    modifier = Modifier.fillMaxWidth(),
                                    horizontalArrangement = Arrangement.SpaceBetween,
                                ) {
                                    Text(
                                        text = "第 $stepNumber 步 / 共 ${route.steps.size} 步",
                                        style = MaterialTheme.typography.labelMedium,
                                        color = Color.White.copy(alpha = 0.9f),
                                    )
                                    Text(
                                        text = "${(progress * 100).toInt()}%",
                                        style = MaterialTheme.typography.labelMedium,
                                        color = Color.White.copy(alpha = 0.9f),
                                    )
                                }
                                LinearProgressIndicator(
                                    progress = { progress },
                                    color = Color.White,
                                    trackColor = Color.White.copy(alpha = 0.24f),
                                    modifier = Modifier
                                        .fillMaxWidth()
                                        .height(7.dp)
                                        .clip(RoundedCornerShape(999.dp)),
                                )
                            }
                        }
                    }
                }

                // 路线概况与步骤列表卡
                EyeGuideCard {
                    Text(
                        text = "${route.originLabel} → ${route.destinationLabel}",
                        style = MaterialTheme.typography.titleMedium,
                    )
                    FlowRow(
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                        verticalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        StatusPill(label = "约 ${route.distanceMeters.toInt()} 米", tone = StatusTone.NEUTRAL)
                        StatusPill(label = "约 ${(route.durationSeconds / 60).toInt()} 分钟", tone = StatusTone.NEUTRAL)
                        StatusPill(label = "共 ${route.steps.size} 步", tone = StatusTone.NEUTRAL)
                    }

                    if (state.preview) {
                        var expanded by remember(route.routeId) { mutableStateOf(false) }
                        HorizontalDivider(color = EyeGuideTheme.colors.subtleDivider)
                        Text(
                            text = "步骤明细",
                            style = MaterialTheme.typography.titleMedium,
                            modifier = Modifier.semantics { heading() },
                        )
                        Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                            route.steps.take(if (expanded) route.steps.size else 5).forEachIndexed { index, step ->
                                Row(
                                    modifier = Modifier.fillMaxWidth(),
                                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                                    verticalAlignment = Alignment.Top,
                                ) {
                                    Box(
                                        contentAlignment = Alignment.Center,
                                        modifier = Modifier
                                            .size(26.dp)
                                            .clip(CircleShape)
                                            .background(MaterialTheme.colorScheme.primaryContainer),
                                    ) {
                                        Text(
                                            text = "${index + 1}",
                                            style = MaterialTheme.typography.labelMedium,
                                            color = MaterialTheme.colorScheme.onPrimaryContainer,
                                        )
                                    }
                                    Column(modifier = Modifier.weight(1f)) {
                                        Text(
                                            text = step.instruction,
                                            style = MaterialTheme.typography.bodyLarge,
                                        )
                                        Text(
                                            text = "约 ${step.distanceMeters.toInt()} 米",
                                            style = MaterialTheme.typography.bodySmall,
                                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                                        )
                                    }
                                }
                            }
                        }
                        if (route.steps.size > 5) {
                            TextButton(
                                onClick = { expanded = !expanded },
                                modifier = Modifier.fillMaxWidth(),
                            ) {
                                Text(if (expanded) "收起路线步骤" else "查看全部 ${route.steps.size} 步")
                            }
                        }
                    }
                }

                // 保守定位推进控制卡
                if (state.active) {
                    EyeGuideCard {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Text(
                                text = "步骤推进方式",
                                style = MaterialTheme.typography.titleMedium,
                                modifier = Modifier.semantics { heading() },
                            )
                            StatusPill(
                                label = if (state.automaticRunning) "保守定位推进" else "手动确认",
                                tone = if (state.automaticRunning) StatusTone.SAFE else StatusTone.NEUTRAL,
                                pulsing = state.automaticRunning,
                            )
                        }
                        state.automaticMessage?.let {
                            Text(it, style = MaterialTheme.typography.bodyMedium)
                        }
                        if (route.automaticProgressAvailable && !route.isDemo) {
                            OutlinedButton(
                                onClick = {
                                    if (state.automaticRunning) onAutomatic(false) else showAutomaticConsent = true
                                },
                                enabled = !state.busy && !state.needsSync && !state.resumeRequired,
                                shape = MaterialTheme.shapes.medium,
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .heightIn(min = 52.dp),
                            ) {
                                Text(if (state.automaticRunning) "关闭定位推进，改为手动" else "选择保守定位推进（未实地验证）")
                            }
                        } else {
                            BannerNotice(
                                text = when (route.automaticProgressBlocker) {
                                    "manual_finish_required" -> "最后一步始终由你手动确认，请自行核对目的地，不自动判断到达。"
                                    "map_unavailable" -> "地图暂不可用，定位推进未开启；可结束后重新规划。"
                                    else -> "本段缺少可靠的定位推进条件（同系几何或道路证据），请继续手动。"
                                },
                                tone = StatusTone.NEUTRAL,
                            )
                        }
                    }
                }

                if (state.preview || state.active) {
                    OutlinedButton(
                        onClick = onReplan,
                        enabled = !state.busy,
                        shape = MaterialTheme.shapes.medium,
                        modifier = Modifier
                            .fillMaxWidth()
                            .heightIn(min = 52.dp),
                    ) {
                        Icon(EyeGuideIcons.Refresh, contentDescription = null, modifier = Modifier.size(18.dp))
                        Spacer(Modifier.width(8.dp))
                        Text("结束当前路线并重新预览")
                    }
                }

                LocationCard(state, onRefreshLocation, onLocationSettings, onAppSettings)
            }

            Spacer(Modifier.height(4.dp))
        }
    }
}

@Composable
private fun StepSectionHeader(number: String, title: String) {
    Row(
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Box(
            contentAlignment = Alignment.Center,
            modifier = Modifier
                .size(24.dp)
                .clip(CircleShape)
                .background(MaterialTheme.colorScheme.primary),
        ) {
            Text(
                text = number,
                style = MaterialTheme.typography.labelMedium,
                color = MaterialTheme.colorScheme.onPrimary,
            )
        }
        Text(
            text = title,
            style = MaterialTheme.typography.titleMedium,
            modifier = Modifier.semantics { heading() },
        )
    }
}

@Composable
private fun SelectedPlaceChip(
    label: String,
    value: String?,
    emptyHint: String,
) {
    val selected = value != null
    Surface(
        shape = RoundedCornerShape(12.dp),
        color = if (selected) EyeGuideTheme.colors.safeContainer else MaterialTheme.colorScheme.surfaceVariant.copy(alpha = 0.6f),
        border = BorderStroke(
            1.dp,
            if (selected) EyeGuideTheme.colors.safe.copy(alpha = 0.4f) else EyeGuideTheme.colors.cardBorder,
        ),
        modifier = Modifier.fillMaxWidth(),
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 12.dp, vertical = 10.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Icon(
                imageVector = if (selected) EyeGuideIcons.Check else EyeGuideIcons.LocationPin,
                contentDescription = null,
                tint = if (selected) EyeGuideTheme.colors.safe else MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.size(16.dp),
            )
            Text(
                text = if (selected) "已选$label：$value" else emptyHint,
                style = MaterialTheme.typography.bodyMedium.copy(
                    fontWeight = if (selected) FontWeight.SemiBold else FontWeight.Normal,
                ),
                color = if (selected) EyeGuideTheme.colors.onSafeContainer else MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
}

@Composable
private fun SearchField(
    origin: Boolean,
    query: String,
    candidates: List<MapPlace>,
    busy: Boolean,
    onQuery: (Boolean, String) -> Unit,
    onSearch: (Boolean) -> Unit,
    onSelect: (Boolean, MapPlace) -> Unit,
) {
    val name = if (origin) "起点" else "目的地"
    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        OutlinedTextField(
            value = query,
            onValueChange = { onQuery(origin, it) },
            enabled = !busy,
            label = { Text("${name}关键词") },
            singleLine = true,
            shape = RoundedCornerShape(14.dp),
            modifier = Modifier.weight(1f),
        )
        FilledTonalButton(
            onClick = { onSearch(origin) },
            enabled = !busy && query.isNotBlank(),
            shape = RoundedCornerShape(14.dp),
            modifier = Modifier
                .heightIn(min = 56.dp)
                .padding(top = 6.dp),
        ) {
            Icon(
                imageVector = EyeGuideIcons.Search,
                contentDescription = "搜索$name",
                modifier = Modifier.size(20.dp),
            )
        }
    }

    candidates.forEach { place ->
        OutlinedButton(
            onClick = { onSelect(origin, place) },
            enabled = !busy,
            shape = MaterialTheme.shapes.medium,
            modifier = Modifier
                .fillMaxWidth()
                .heightIn(min = 60.dp)
                .semantics(mergeDescendants = true) {},
        ) {
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(vertical = 2.dp),
                verticalArrangement = Arrangement.spacedBy(2.dp),
            ) {
                Text(
                    text = place.name,
                    style = MaterialTheme.typography.titleMedium,
                )
                Text(
                    text = place.address,
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
    }
}

@Composable
private fun LocationCard(
    state: NavigationUiState,
    onRefreshLocation: () -> Unit,
    onLocationSettings: () -> Unit,
    onAppSettings: () -> Unit,
) {
    val (pillLabel, pillTone, pulsing) = when (state.locationStatus) {
        "fresh" -> Triple("定位有效", StatusTone.SAFE, false)
        "locating" -> Triple("定位中", StatusTone.CAUTION, true)
        "stale" -> Triple("已过期", StatusTone.CAUTION, false)
        "inaccurate" -> Triple("精度不足", StatusTone.CAUTION, false)
        "permission_required" -> Triple("需要权限", StatusTone.DANGER, false)
        "disabled" -> Triple("未开启", StatusTone.DANGER, false)
        else -> Triple("不可用", StatusTone.NEUTRAL, false)
    }

    EyeGuideCard {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Icon(
                    imageVector = EyeGuideIcons.LocationPin,
                    contentDescription = null,
                    tint = MaterialTheme.colorScheme.primary,
                    modifier = Modifier.size(20.dp),
                )
                Text(
                    text = "本机定位",
                    style = MaterialTheme.typography.titleMedium,
                    modifier = Modifier.semantics { heading() },
                )
            }
            StatusPill(label = pillLabel, tone = pillTone, pulsing = pulsing)
        }

        val locationText = when (state.locationStatus) {
            "fresh" -> "WGS84 · 精度约 ${state.fix?.accuracyMeters?.toInt()} 米 · ${state.locationAgeSeconds ?: 0} 秒前采集"
            "locating" -> "正在获取定位，最长约 20 秒"
            "stale" -> "定位已过期，请刷新"
            "inaccurate" -> "定位精度不足，请刷新或改用手动起点"
            "permission_required" -> "未获得定位权限，可重新授权或手动选点"
            "disabled" -> "系统定位已关闭，可开启后刷新"
            else -> "定位不可用，可刷新或手动选点"
        }
        Text(
            text = locationText,
            style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )

        if (state.status?.isDemo == true) {
            Text(
                text = "演示路线只用演示起点；刷新定位仅在本机显示，不会上传。",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }

        OutlinedButton(
            onClick = onRefreshLocation,
            shape = MaterialTheme.shapes.medium,
            modifier = Modifier
                .fillMaxWidth()
                .heightIn(min = 50.dp),
        ) {
            Icon(EyeGuideIcons.Refresh, contentDescription = null, modifier = Modifier.size(18.dp))
            Spacer(Modifier.width(6.dp))
            Text("授权并刷新定位", style = MaterialTheme.typography.labelLarge)
        }

        if (state.locationStatus == "disabled") {
            TextButton(
                onClick = onLocationSettings,
                modifier = Modifier.fillMaxWidth(),
            ) { Text("打开系统定位设置") }
        }
        if (state.locationStatus == "permission_required") {
            TextButton(
                onClick = onAppSettings,
                modifier = Modifier.fillMaxWidth(),
            ) { Text("打开应用权限设置") }
        }
    }
}

package com.eyeguide.android.ui

import androidx.camera.core.Preview
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.expandVertically
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.shrinkVertically
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.clickable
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
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import com.eyeguide.android.session.AssistLifecycle
import com.eyeguide.android.session.AssistUiState
import com.eyeguide.android.session.CloudConnectionState
import com.eyeguide.android.ui.components.BannerNotice
import com.eyeguide.android.ui.components.BottomActionBarContainer
import com.eyeguide.android.ui.components.BrandHeroCard
import com.eyeguide.android.ui.components.CameraPreviewCard
import com.eyeguide.android.ui.components.CapabilityChip
import com.eyeguide.android.ui.components.CollapsibleCard
import com.eyeguide.android.ui.components.DirectionalRadarPanel
import com.eyeguide.android.ui.components.EyeGuideCard
import com.eyeguide.android.ui.components.EyeGuideIcons
import com.eyeguide.android.ui.components.EyeGuideLogoMark
import com.eyeguide.android.ui.components.MetricTile
import com.eyeguide.android.ui.components.RadarPulseBadge
import com.eyeguide.android.ui.components.StatusPill
import com.eyeguide.android.ui.components.StatusTone
import com.eyeguide.android.ui.components.toneContainer
import com.eyeguide.android.ui.components.toneForeground
import com.eyeguide.android.ui.components.toneOnContainer
import com.eyeguide.android.ui.theme.EyeGuideTheme

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun EyeGuideScreen(
    state: AssistUiState,
    serverUrl: String,
    accessToken: String,
    configApplied: Boolean,
    configError: String?,
    onServerUrlChange: (String) -> Unit,
    onAccessTokenChange: (String) -> Unit,
    onSaveConfig: () -> Unit,
    onStartClick: () -> Unit,
    onStopClick: () -> Unit,
    onToggleMute: () -> Unit,
    onOpenNavigation: () -> Unit = {},
    navigationMessage: String? = null,
    isMuted: Boolean = state.isMuted,
    showDevelopmentCredentials: Boolean = false,
    onAttachPreviewSurface: (Preview.SurfaceProvider?) -> Unit = {},
    authenticationContent: @Composable () -> Unit = {},
) {
    val haptics = LocalHapticFeedback.current
    val isActive = state.lifecycle == AssistLifecycle.STARTING || state.lifecycle == AssistLifecycle.RUNNING
    val isRunning = state.lifecycle == AssistLifecycle.RUNNING
    val connTone = connectionTone(state.cloudConnection)
    val hazardTone = hazardTone(state.lastHazardLevel, isActive)

    var showCameraPreview by rememberSaveable { mutableStateOf(true) }
    var diagnosticsExpanded by rememberSaveable { mutableStateOf(false) }
    var devExpanded by rememberSaveable { mutableStateOf(false) }

    // 有配置错误时自动展开调试卡片，避免错误被折叠隐藏。
    LaunchedEffect(configError) {
        if (configError != null) devExpanded = true
    }

    // 风险升级到高/紧急时触发触觉震动提醒（符合盲人/低视力多模态交互规范）。
    LaunchedEffect(state.lastHazardLevel, state.framesReceivedResults, isRunning) {
        if (isRunning && (state.lastHazardLevel == "high" || state.lastHazardLevel == "urgent")) {
            haptics.performHapticFeedback(HapticFeedbackType.LongPress)
        }
    }

    // 主操作固定在底部拇指热区，内容可滚动；大字体和键盘不会遮挡停止按钮。
    Scaffold(
        modifier = Modifier.imePadding(),
        containerColor = MaterialTheme.colorScheme.background,
        bottomBar = if (configApplied || isActive) {
            {
                BottomActionBarContainer {
                    if (!isActive) {
                        Button(
                            onClick = {
                                haptics.performHapticFeedback(HapticFeedbackType.LongPress)
                                onStartClick()
                            },
                            enabled = configApplied && state.lifecycle != AssistLifecycle.SIGNED_OUT,
                            shape = MaterialTheme.shapes.medium,
                            modifier = Modifier
                                .fillMaxWidth()
                                .heightIn(min = 66.dp),
                        ) {
                            Icon(
                                imageVector = EyeGuideIcons.Play,
                                contentDescription = null,
                                modifier = Modifier.size(22.dp),
                            )
                            Spacer(Modifier.width(10.dp))
                            Text("开始避障辅助", style = MaterialTheme.typography.titleLarge)
                        }
                    } else {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.spacedBy(12.dp),
                        ) {
                            OutlinedButton(
                                onClick = {
                                    haptics.performHapticFeedback(HapticFeedbackType.TextHandleMove)
                                    onToggleMute()
                                },
                                shape = MaterialTheme.shapes.medium,
                                border = BorderStroke(
                                    width = if (isMuted) 2.dp else 1.2.dp,
                                    color = if (isMuted) EyeGuideTheme.colors.caution else MaterialTheme.colorScheme.outline,
                                ),
                                colors = ButtonDefaults.outlinedButtonColors(
                                    containerColor = if (isMuted) EyeGuideTheme.colors.cautionContainer else MaterialTheme.colorScheme.surface,
                                    contentColor = if (isMuted) EyeGuideTheme.colors.onCautionContainer else MaterialTheme.colorScheme.onSurface,
                                ),
                                modifier = Modifier
                                    .weight(1f)
                                    .heightIn(min = 66.dp)
                                    .semantics {
                                        stateDescription = if (isMuted) "已静音" else "声音已开启"
                                    },
                            ) {
                                Icon(
                                    imageVector = if (isMuted) EyeGuideIcons.VolumeOff else EyeGuideIcons.VolumeOn,
                                    contentDescription = null,
                                    modifier = Modifier.size(20.dp),
                                )
                                Spacer(Modifier.width(8.dp))
                                Text(
                                    text = if (isMuted) "取消静音" else "静音",
                                    style = MaterialTheme.typography.titleMedium,
                                )
                            }
                            Button(
                                onClick = {
                                    haptics.performHapticFeedback(HapticFeedbackType.LongPress)
                                    onStopClick()
                                },
                                shape = MaterialTheme.shapes.medium,
                                colors = ButtonDefaults.buttonColors(
                                    containerColor = MaterialTheme.colorScheme.error,
                                    contentColor = MaterialTheme.colorScheme.onError,
                                ),
                                modifier = Modifier
                                    .weight(1f)
                                    .heightIn(min = 66.dp),
                            ) {
                                Icon(
                                    imageVector = EyeGuideIcons.Stop,
                                    contentDescription = null,
                                    modifier = Modifier.size(20.dp),
                                )
                                Spacer(Modifier.width(8.dp))
                                Text("停止辅助", style = MaterialTheme.typography.titleMedium)
                            }
                        }
                    }
                }
            }
        } else {
            {}
        },
    ) { innerPadding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(innerPadding)
                .statusBarsPadding()
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 18.dp, vertical = 14.dp),
            verticalArrangement = Arrangement.spacedBy(14.dp),
        ) {
            if (!configApplied && !isActive) {
                // === 未登录引导态：聚焦品牌价值与登录入口，不堆砌无效的 0/0/0 监控卡片 ===
                BrandHeroCard(
                    title = "EyeGuide",
                    subtitle = "面向视障出行的实时感知与步行引导",
                ) {
                    FlowRow(
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                        verticalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        HeroFeatureTag(icon = EyeGuideIcons.Shield, label = "障碍物感知")
                        HeroFeatureTag(icon = EyeGuideIcons.BlindRoad, label = "盲道识别")
                        HeroFeatureTag(icon = EyeGuideIcons.Navigation, label = "逐步语音导航")
                    }
                }

                authenticationContent()

                if (showDevelopmentCredentials) {
                    DevelopmentCredentialsCard(
                        expanded = devExpanded,
                        onToggle = { devExpanded = !devExpanded },
                        serverUrl = serverUrl,
                        accessToken = accessToken,
                        configApplied = configApplied,
                        configError = configError,
                        onServerUrlChange = onServerUrlChange,
                        onAccessTokenChange = onAccessTokenChange,
                        onSaveConfig = onSaveConfig,
                    )
                }

                Spacer(Modifier.height(8.dp))
                return@Column
            }

            // === 已登录 / 守护态驾驶舱 ===
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    EyeGuideLogoMark(size = 38.dp)
                    Text(
                        text = "EyeGuide",
                        style = MaterialTheme.typography.headlineSmall,
                        modifier = Modifier.semantics { heading() },
                    )
                }
                StatusPill(
                    label = connectionLabel(state.cloudConnection),
                    tone = connTone,
                    pulsing = state.cloudConnection == CloudConnectionState.ONLINE ||
                        state.cloudConnection == CloudConnectionState.CONNECTING ||
                        state.cloudConnection == CloudConnectionState.RECONNECTING,
                )
            }

            // 核心实时避障态势卡（带动态雷达光环 + 左/中/右方位态势）
            val heroBorder = if (isActive) {
                toneForeground(hazardTone).copy(alpha = 0.55f)
            } else {
                EyeGuideTheme.colors.cardBorder
            }
            EyeGuideCard(borderColor = heroBorder) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(14.dp),
                ) {
                    RadarPulseBadge(
                        tone = if (isActive) hazardTone else lifecycleTone(state.lifecycle),
                        active = isActive,
                        icon = when {
                            state.lifecycle == AssistLifecycle.ERROR -> EyeGuideIcons.Warning
                            hazardTone == StatusTone.DANGER -> EyeGuideIcons.Warning
                            isRunning -> EyeGuideIcons.Shield
                            else -> EyeGuideIcons.Camera
                        },
                        size = 62.dp,
                    )
                    Column(
                        modifier = Modifier.weight(1f),
                        verticalArrangement = Arrangement.spacedBy(3.dp),
                    ) {
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                        ) {
                            Text(
                                text = if (isRunning) hazardLabel(state.lastHazardLevel) else lifecycleLabel(state.lifecycle),
                                style = MaterialTheme.typography.headlineSmall.copy(fontWeight = FontWeight.Bold),
                                color = if (isRunning) toneOnContainer(hazardTone).let {
                                    if (hazardTone == StatusTone.DANGER) EyeGuideTheme.colors.danger else MaterialTheme.colorScheme.onSurface
                                } else MaterialTheme.colorScheme.onSurface,
                            )
                            if (isRunning) {
                                StatusPill(
                                    label = "守护中",
                                    tone = StatusTone.SAFE,
                                    pulsing = true,
                                )
                            }
                        }
                        // 仅稳定状态/错误主动播报，逐帧计数不进入 liveRegion。
                        Text(
                            text = state.lastStatusText,
                            style = MaterialTheme.typography.bodyMedium,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                            modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite },
                        )
                    }
                }

                // 方向态势雷达 + 盲道指示
                DirectionalRadarPanel(
                    detections = state.lastDetections,
                    blindRoad = state.lastBlindRoad,
                    isActive = isRunning,
                )

                // Fake 联调显著警示
                if (state.capabilities?.backend == "fake") {
                    BannerNotice(
                        title = "Fake 联调模式",
                        text = "当前识别与语音均为模拟结果，不可用于真实出行。",
                        tone = StatusTone.CAUTION,
                        icon = EyeGuideIcons.Warning,
                    )
                }

                // 异常错误提示
                state.lastErrorMessage?.let { error ->
                    BannerNotice(
                        title = "状态异常",
                        text = error,
                        tone = StatusTone.DANGER,
                        icon = EyeGuideIcons.Warning,
                        politeLiveRegion = true,
                    )
                }
            }

            // 实时摄像头取景预览（仅运行中提供，可一键关闭以省电或纯听觉使用）
            AnimatedVisibility(
                visible = isRunning,
                enter = expandVertically() + fadeIn(),
                exit = shrinkVertically() + fadeOut(),
            ) {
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
                                imageVector = EyeGuideIcons.Camera,
                                contentDescription = null,
                                tint = MaterialTheme.colorScheme.primary,
                                modifier = Modifier.size(20.dp),
                            )
                            Text(
                                text = "摄像头实时画面",
                                style = MaterialTheme.typography.titleMedium,
                                modifier = Modifier.semantics { heading() },
                            )
                        }
                        Switch(
                            checked = showCameraPreview,
                            onCheckedChange = { showCameraPreview = it },
                            modifier = Modifier.semantics {
                                stateDescription = if (showCameraPreview) "画面预览已开启" else "画面预览已关闭"
                            },
                        )
                    }
                    AnimatedVisibility(visible = showCameraPreview) {
                        CameraPreviewCard(
                            detections = state.lastDetections,
                            onAttachSurface = onAttachPreviewSurface,
                        )
                    }
                    if (!showCameraPreview) {
                        Text(
                            text = "已隐藏预览画面，后台实时分析仍在前台持续运行。",
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }
            }

            // 步行路线导航快捷入口卡（原生列表入口设计，点击热区 >= 72dp）
            Surface(
                modifier = Modifier
                    .fillMaxWidth()
                    .clip(MaterialTheme.shapes.large)
                    .clickable(enabled = configApplied) {
                        haptics.performHapticFeedback(HapticFeedbackType.TextHandleMove)
                        onOpenNavigation()
                    },
                shape = MaterialTheme.shapes.large,
                color = MaterialTheme.colorScheme.surface,
                border = BorderStroke(1.dp, EyeGuideTheme.colors.cardBorder),
            ) {
                Column(
                    modifier = Modifier.padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(14.dp),
                    ) {
                        Surface(
                            shape = RoundedCornerShape(14.dp),
                            color = MaterialTheme.colorScheme.primaryContainer,
                            modifier = Modifier.size(48.dp),
                        ) {
                            Box(contentAlignment = Alignment.Center) {
                                Icon(
                                    imageVector = EyeGuideIcons.Navigation,
                                    contentDescription = null,
                                    tint = MaterialTheme.colorScheme.primary,
                                    modifier = Modifier.size(24.dp),
                                )
                            }
                        }
                        Column(
                            modifier = Modifier.weight(1f),
                            verticalArrangement = Arrangement.spacedBy(2.dp),
                        ) {
                            Text(
                                text = "步行路线导航",
                                style = MaterialTheme.typography.titleLarge,
                                modifier = Modifier.semantics { heading() },
                            )
                            Text(
                                text = "地点检索 · 逐步语音指引 · 手动/定位推进",
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                        }
                        Icon(
                            imageVector = EyeGuideIcons.ChevronRight,
                            contentDescription = "进入路线导航",
                            tint = MaterialTheme.colorScheme.onSurfaceVariant,
                            modifier = Modifier.size(22.dp),
                        )
                    }
                    navigationMessage?.let {
                        BannerNotice(
                            text = it,
                            tone = StatusTone.CAUTION,
                            icon = EyeGuideIcons.Warning,
                            politeLiveRegion = true,
                        )
                    }
                }
            }

            // 渐进式披露：运行详情与诊断面板（默认折叠，让主屏保持冷静清晰）
            CollapsibleCard(
                title = "运行详情与诊断",
                subtitle = if (isRunning) {
                    "已收 ${state.framesReceivedResults} 帧 · 过期 ${state.framesExpiredDropped} 帧" +
                        (state.lastProcessingMs?.let { " · ${it.toInt()}ms" } ?: "")
                } else {
                    "查看模型能力、传输统计与融合提示"
                },
                icon = EyeGuideIcons.Sliders,
                expanded = diagnosticsExpanded,
                onToggle = { diagnosticsExpanded = !diagnosticsExpanded },
            ) {
                state.riskSummary?.let { summary ->
                    Surface(
                        shape = RoundedCornerShape(12.dp),
                        color = toneContainer(hazardTone),
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Text(
                            text = "融合提示：$summary",
                            style = MaterialTheme.typography.bodyMedium,
                            color = toneOnContainer(hazardTone),
                            modifier = Modifier.padding(12.dp),
                        )
                    }
                }

                state.capabilities?.let { caps ->
                    FlowRow(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                        verticalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        CapabilityChip(name = "障碍物", available = caps.obstacles)
                        CapabilityChip(name = "距离估计", available = caps.depth)
                        CapabilityChip(name = "盲道分割", available = caps.blindRoad)
                    }
                }

                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    MetricTile(
                        label = "已上传",
                        value = state.framesSent.toString(),
                        modifier = Modifier.weight(1f),
                    )
                    MetricTile(
                        label = "已收结果",
                        value = state.framesReceivedResults.toString(),
                        modifier = Modifier.weight(1f),
                    )
                    MetricTile(
                        label = "过期丢弃",
                        value = state.framesExpiredDropped.toString(),
                        modifier = Modifier.weight(1f),
                    )
                    MetricTile(
                        label = "耗时ms",
                        value = state.lastProcessingMs?.toInt()?.toString() ?: "—",
                        modifier = Modifier.weight(1f),
                    )
                }
            }

            // 账户信息卡（已登录状态非常紧凑）
            authenticationContent()

            // DEBUG 调试凭据（默认折叠）
            if (!isActive && showDevelopmentCredentials) {
                DevelopmentCredentialsCard(
                    expanded = devExpanded,
                    onToggle = { devExpanded = !devExpanded },
                    serverUrl = serverUrl,
                    accessToken = accessToken,
                    configApplied = configApplied,
                    configError = configError,
                    onServerUrlChange = onServerUrlChange,
                    onAccessTokenChange = onAccessTokenChange,
                    onSaveConfig = onSaveConfig,
                )
            }

            Spacer(Modifier.height(4.dp))
        }
    }
}

@Composable
private fun HeroFeatureTag(
    icon: androidx.compose.ui.graphics.vector.ImageVector,
    label: String,
) {
    Surface(
        shape = RoundedCornerShape(999.dp),
        color = Color.White.copy(alpha = 0.16f),
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 11.dp, vertical = 6.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            Icon(
                imageVector = icon,
                contentDescription = null,
                tint = Color.White,
                modifier = Modifier.size(14.dp),
            )
            Text(
                text = label,
                style = MaterialTheme.typography.labelMedium,
                color = Color.White,
            )
        }
    }
}

@Composable
private fun DevelopmentCredentialsCard(
    expanded: Boolean,
    onToggle: () -> Unit,
    serverUrl: String,
    accessToken: String,
    configApplied: Boolean,
    configError: String?,
    onServerUrlChange: (String) -> Unit,
    onAccessTokenChange: (String) -> Unit,
    onSaveConfig: () -> Unit,
) {
    CollapsibleCard(
        title = "开发联调凭据",
        subtitle = if (configApplied) "已应用联调令牌" else "可选：填入 HTTPS 地址与令牌快速调试",
        badgeLabel = "DEBUG",
        badgeTone = StatusTone.CAUTION,
        expanded = expanded,
        onToggle = onToggle,
    ) {
        OutlinedTextField(
            value = serverUrl,
            onValueChange = onServerUrlChange,
            label = { Text("HTTPS 后端地址") },
            singleLine = true,
            shape = RoundedCornerShape(14.dp),
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri),
            modifier = Modifier.fillMaxWidth(),
        )
        OutlinedTextField(
            value = accessToken,
            onValueChange = onAccessTokenChange,
            label = { Text("访问令牌（开发联调）") },
            singleLine = true,
            shape = RoundedCornerShape(14.dp),
            visualTransformation = PasswordVisualTransformation(),
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
            modifier = Modifier.fillMaxWidth(),
        )
        configError?.let { error ->
            BannerNotice(
                text = error,
                tone = StatusTone.DANGER,
                icon = EyeGuideIcons.Warning,
                politeLiveRegion = true,
            )
        }
        OutlinedButton(
            onClick = onSaveConfig,
            shape = MaterialTheme.shapes.medium,
            modifier = Modifier
                .fillMaxWidth()
                .heightIn(min = 52.dp),
        ) {
            Text(
                text = if (configApplied) "配置已应用" else "应用配置并就绪",
                style = MaterialTheme.typography.labelLarge,
            )
        }
    }
}

private fun lifecycleLabel(lifecycle: AssistLifecycle) = when (lifecycle) {
    AssistLifecycle.SIGNED_OUT -> "未登录"
    AssistLifecycle.READY -> "已就绪"
    AssistLifecycle.STARTING -> "正在连接"
    AssistLifecycle.RUNNING -> "守护中"
    AssistLifecycle.STOPPED -> "已停止"
    AssistLifecycle.ERROR -> "需要处理"
}

private fun lifecycleTone(lifecycle: AssistLifecycle) = when (lifecycle) {
    AssistLifecycle.RUNNING -> StatusTone.SAFE
    AssistLifecycle.STARTING -> StatusTone.CAUTION
    AssistLifecycle.ERROR -> StatusTone.DANGER
    AssistLifecycle.SIGNED_OUT, AssistLifecycle.READY, AssistLifecycle.STOPPED -> StatusTone.NEUTRAL
}

private fun connectionLabel(state: CloudConnectionState) = when (state) {
    CloudConnectionState.OFFLINE -> "已断开"
    CloudConnectionState.CONNECTING -> "连接中"
    CloudConnectionState.ONLINE -> "在线"
    CloudConnectionState.RECONNECTING -> "重连中"
}

private fun connectionTone(state: CloudConnectionState) = when (state) {
    CloudConnectionState.ONLINE -> StatusTone.SAFE
    CloudConnectionState.CONNECTING, CloudConnectionState.RECONNECTING -> StatusTone.CAUTION
    CloudConnectionState.OFFLINE -> StatusTone.NEUTRAL
}

private fun hazardLabel(level: String) = when (level) {
    "none" -> "前方暂未见风险"
    "low" -> "一般提醒"
    "medium" -> "需要注意前方"
    "high" -> "高优先级提醒"
    "urgent" -> "紧急避让提醒"
    else -> "等待分析"
}

private fun hazardTone(level: String, isActive: Boolean) = when (level) {
    "high", "urgent" -> StatusTone.DANGER
    "medium" -> StatusTone.CAUTION
    "none", "low" -> if (isActive) StatusTone.SAFE else StatusTone.NEUTRAL
    else -> StatusTone.NEUTRAL
}

package com.eyeguide.android.ui

import androidx.camera.core.Preview
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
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
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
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
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import com.eyeguide.android.session.AssistLifecycle
import com.eyeguide.android.session.AssistUiState
import com.eyeguide.android.session.CloudConnectionState
import com.eyeguide.android.ui.components.BannerNotice
import com.eyeguide.android.ui.components.BottomActionBarContainer
import com.eyeguide.android.ui.components.BrandHeroCard
import com.eyeguide.android.ui.components.CameraPreviewCard
import com.eyeguide.android.ui.components.CollapsibleCard
import com.eyeguide.android.ui.components.DirectionalRadarPanel
import com.eyeguide.android.ui.components.EyeGuideCard
import com.eyeguide.android.ui.components.EyeGuideIcons
import com.eyeguide.android.ui.components.EyeGuideLogoMark
import com.eyeguide.android.ui.components.RadarPulseBadge
import com.eyeguide.android.ui.components.StatusPill
import com.eyeguide.android.ui.components.StatusTone
import com.eyeguide.android.ui.components.toneForeground
import com.eyeguide.android.ui.theme.EyeGuideTheme

/**
 * 未登录引导页：无底部标签栏，居中聚焦品牌定位与 OIDC 登录入口。
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun OnboardingScreen(
    serverUrl: String,
    accessToken: String,
    configApplied: Boolean,
    configError: String?,
    onServerUrlChange: (String) -> Unit,
    onAccessTokenChange: (String) -> Unit,
    onSaveConfig: () -> Unit,
    showDevelopmentCredentials: Boolean,
    authenticationContent: @Composable () -> Unit,
    modifier: Modifier = Modifier,
) {
    var devExpanded by rememberSaveable { mutableStateOf(false) }
    LaunchedEffect(configError) {
        if (configError != null) devExpanded = true
    }

    Column(
        modifier = modifier
            .fillMaxSize()
            .imePadding()
            .statusBarsPadding()
            .verticalScroll(rememberScrollState())
            .padding(horizontal = 18.dp, vertical = 16.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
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
            CollapsibleCard(
                title = "开发联调凭据",
                subtitle = if (configApplied) "已应用联调令牌" else "可选：填入 HTTPS 地址与令牌快速调试",
                badgeLabel = "DEBUG",
                badgeTone = StatusTone.CAUTION,
                expanded = devExpanded,
                onToggle = { devExpanded = !devExpanded },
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
    }
}

/**
 * 一屏零滚动的「避障」主驾驶舱（对标 Google Lookout / Seeing AI）：
 * - 顶部精简栏：Logo + 连接状态 + 实时画面开关
 * - 中央 weight(1f) 主视区：运行且开启预览时为取景框+浮动方位 HUD；其余状态为居中雷达主卡
 * - 底部拇指区：大尺寸开始 / 静音 + 停止按钮
 */
@Composable
fun EyeGuideScreen(
    state: AssistUiState,
    configApplied: Boolean,
    showCameraPreview: Boolean,
    onToggleCameraPreview: () -> Unit,
    onStartClick: () -> Unit,
    onStopClick: () -> Unit,
    onToggleMute: () -> Unit,
    navigationMessage: String? = null,
    isMuted: Boolean = state.isMuted,
    onAttachPreviewSurface: (Preview.SurfaceProvider?) -> Unit = {},
    modifier: Modifier = Modifier,
) {
    val haptics = LocalHapticFeedback.current
    val isActive = state.lifecycle == AssistLifecycle.STARTING || state.lifecycle == AssistLifecycle.RUNNING
    val isRunning = state.lifecycle == AssistLifecycle.RUNNING
    val connTone = connectionTone(state.cloudConnection)
    val hazardTone = hazardTone(state.lastHazardLevel, isActive)

    // 风险升级到高/紧急时触发触觉震动提醒（符合盲人/低视力多模态交互规范）。
    LaunchedEffect(state.lastHazardLevel, state.framesReceivedResults, isRunning) {
        if (isRunning && (state.lastHazardLevel == "high" || state.lastHazardLevel == "urgent")) {
            haptics.performHapticFeedback(HapticFeedbackType.LongPress)
        }
    }

    Column(
        modifier = modifier
            .fillMaxSize()
            .statusBarsPadding(),
    ) {
        // 1. 顶部精简头栏
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 18.dp, vertical = 10.dp),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                EyeGuideLogoMark(size = 36.dp)
                Text(
                    text = "EyeGuide",
                    style = MaterialTheme.typography.titleLarge.copy(fontWeight = FontWeight.Bold),
                    modifier = Modifier.semantics { heading() },
                )
            }

            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                if (isRunning) {
                    IconButton(
                        onClick = {
                            haptics.performHapticFeedback(HapticFeedbackType.TextHandleMove)
                            onToggleCameraPreview()
                        },
                        modifier = Modifier
                            .size(40.dp)
                            .semantics {
                                contentDescription = if (showCameraPreview) "隐藏实时画面，切换为纯雷达模式" else "显示实时摄像头画面"
                            },
                    ) {
                        Icon(
                            imageVector = EyeGuideIcons.Camera,
                            contentDescription = null,
                            tint = if (showCameraPreview) {
                                MaterialTheme.colorScheme.primary
                            } else {
                                MaterialTheme.colorScheme.onSurfaceVariant
                            },
                            modifier = Modifier.size(21.dp),
                        )
                    }
                }
                StatusPill(
                    label = connectionLabel(state.cloudConnection),
                    tone = connTone,
                    pulsing = state.cloudConnection == CloudConnectionState.ONLINE ||
                        state.cloudConnection == CloudConnectionState.CONNECTING ||
                        state.cloudConnection == CloudConnectionState.RECONNECTING,
                )
            }
        }

        // 2. 零滚动主视区（weight(1f) 自适应撑满剩余高度）
        Column(
            modifier = Modifier
                .weight(1f)
                .fillMaxWidth()
                .padding(horizontal = 16.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            navigationMessage?.let {
                BannerNotice(
                    text = it,
                    tone = StatusTone.CAUTION,
                    icon = EyeGuideIcons.Warning,
                    politeLiveRegion = true,
                )
            }

            if (isRunning && showCameraPreview) {
                // === 全屏沉浸式取景器 + 浮动风险与方向雷达 HUD ===
                CameraPreviewCard(
                    detections = state.lastDetections,
                    onAttachSurface = onAttachPreviewSurface,
                    modifier = Modifier.weight(1f),
                ) {
                    // 顶部浮动状态条
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .align(Alignment.TopCenter)
                            .padding(12.dp),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Surface(
                            shape = RoundedCornerShape(999.dp),
                            color = Color.Black.copy(alpha = 0.62f),
                        ) {
                            Row(
                                modifier = Modifier.padding(horizontal = 12.dp, vertical = 6.dp),
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(6.dp),
                            ) {
                                Icon(
                                    imageVector = if (hazardTone == StatusTone.DANGER) EyeGuideIcons.Warning else EyeGuideIcons.Shield,
                                    contentDescription = null,
                                    tint = if (hazardTone == StatusTone.DANGER) Color(0xFFF87171)
                                    else if (hazardTone == StatusTone.CAUTION) Color(0xFFFBBF24)
                                    else Color(0xFF34D399),
                                    modifier = Modifier.size(16.dp),
                                )
                                Text(
                                    text = hazardLabel(state.lastHazardLevel),
                                    style = MaterialTheme.typography.labelLarge,
                                    color = Color.White,
                                    modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite },
                                )
                            }
                        }

                        if (state.capabilities?.backend == "fake") {
                            StatusPill(label = "Fake 模拟", tone = StatusTone.CAUTION)
                        } else {
                            Surface(
                                shape = RoundedCornerShape(999.dp),
                                color = Color.Black.copy(alpha = 0.56f),
                            ) {
                                Text(
                                    text = "${state.lastDetections.size} 目标",
                                    style = MaterialTheme.typography.labelMedium,
                                    color = Color.White,
                                    modifier = Modifier.padding(horizontal = 10.dp, vertical = 5.dp),
                                )
                            }
                        }
                    }

                    // 底部浮动方向雷达与盲道指示
                    DirectionalRadarPanel(
                        detections = state.lastDetections,
                        blindRoad = state.lastBlindRoad,
                        isActive = true,
                        modifier = Modifier
                            .align(Alignment.BottomCenter)
                            .padding(12.dp),
                    )
                }

                state.lastErrorMessage?.let { error ->
                    BannerNotice(
                        text = error,
                        tone = StatusTone.DANGER,
                        icon = EyeGuideIcons.Warning,
                        politeLiveRegion = true,
                    )
                }
            } else {
                // === 纯雷达 / 就绪大字号主卡（一屏居中，零干扰，低视力与纯听觉首选） ===
                val heroBorder = if (isActive) {
                    toneForeground(hazardTone).copy(alpha = 0.55f)
                } else {
                    EyeGuideTheme.colors.cardBorder
                }
                EyeGuideCard(
                    modifier = Modifier.weight(1f),
                    borderColor = heroBorder,
                ) {
                    Column(
                        modifier = Modifier.fillMaxSize(),
                        verticalArrangement = Arrangement.SpaceBetween,
                        horizontalAlignment = Alignment.CenterHorizontally,
                    ) {
                        // 顶部状态胶囊
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            StatusPill(
                                label = lifecycleLabel(state.lifecycle),
                                tone = lifecycleTone(state.lifecycle),
                                pulsing = isRunning,
                            )
                            if (state.capabilities?.backend == "fake") {
                                StatusPill(label = "Fake 模拟结果", tone = StatusTone.CAUTION)
                            }
                        }

                        // 中央超大雷达视觉焦点
                        Column(
                            horizontalAlignment = Alignment.CenterHorizontally,
                            verticalArrangement = Arrangement.spacedBy(14.dp),
                            modifier = Modifier.padding(horizontal = 8.dp),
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
                                size = 96.dp,
                            )
                            Text(
                                text = if (isRunning) hazardLabel(state.lastHazardLevel) else lifecycleHeadline(state.lifecycle),
                                style = MaterialTheme.typography.headlineMedium.copy(fontWeight = FontWeight.Bold),
                                color = if (isRunning && hazardTone == StatusTone.DANGER) {
                                    EyeGuideTheme.colors.danger
                                } else {
                                    MaterialTheme.colorScheme.onSurface
                                },
                                textAlign = TextAlign.Center,
                            )
                            Text(
                                text = state.lastStatusText,
                                style = MaterialTheme.typography.bodyLarge,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                                textAlign = TextAlign.Center,
                                modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite },
                            )
                        }

                        // 底部方向雷达与错误提示
                        Column(
                            modifier = Modifier.fillMaxWidth(),
                            verticalArrangement = Arrangement.spacedBy(10.dp),
                        ) {
                            DirectionalRadarPanel(
                                detections = state.lastDetections,
                                blindRoad = state.lastBlindRoad,
                                isActive = isRunning,
                            )
                            state.lastErrorMessage?.let { error ->
                                BannerNotice(
                                    text = error,
                                    tone = StatusTone.DANGER,
                                    icon = EyeGuideIcons.Warning,
                                    politeLiveRegion = true,
                                )
                            }
                        }
                    }
                }
            }
        }

        // 3. 固定拇指区主操作行（紧贴底部三标签栏上方）
        BottomActionBarContainer(includeNavBarPadding = false) {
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
                        .heightIn(min = 60.dp),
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
                    horizontalArrangement = Arrangement.spacedBy(10.dp),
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
                            .heightIn(min = 60.dp)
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
                            .heightIn(min = 60.dp),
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

private fun lifecycleLabel(lifecycle: AssistLifecycle) = when (lifecycle) {
    AssistLifecycle.SIGNED_OUT -> "未登录"
    AssistLifecycle.READY -> "已就绪"
    AssistLifecycle.STARTING -> "连接中"
    AssistLifecycle.RUNNING -> "守护中"
    AssistLifecycle.STOPPED -> "已停止"
    AssistLifecycle.ERROR -> "异常"
}

private fun lifecycleHeadline(lifecycle: AssistLifecycle) = when (lifecycle) {
    AssistLifecycle.SIGNED_OUT -> "请先登录"
    AssistLifecycle.READY -> "准备就绪"
    AssistLifecycle.STARTING -> "正在连接服务"
    AssistLifecycle.RUNNING -> "守护中"
    AssistLifecycle.STOPPED -> "辅助已停止"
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

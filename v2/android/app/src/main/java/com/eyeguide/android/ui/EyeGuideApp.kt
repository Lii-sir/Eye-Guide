package com.eyeguide.android.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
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
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.FilledTonalButton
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
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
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
import com.eyeguide.android.ui.components.CapabilityChip
import com.eyeguide.android.ui.components.EyeGuideCard
import com.eyeguide.android.ui.components.EyeGuideLogoMark
import com.eyeguide.android.ui.components.MetricTile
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
    authenticationContent: @Composable () -> Unit = {},
) {
    val isActive = state.lifecycle == AssistLifecycle.STARTING || state.lifecycle == AssistLifecycle.RUNNING
    val connTone = connectionTone(state.cloudConnection)
    val hazardTone = hazardTone(state.lastHazardLevel, isActive)
    var devExpanded by rememberSaveable { mutableStateOf(true) }

    // 操作固定在底部，内容可滚动；键盘及大字体不能把停止按钮挤出屏幕。
    Scaffold(
        modifier = Modifier.imePadding(),
        containerColor = MaterialTheme.colorScheme.background,
        bottomBar = {
            BottomActionBarContainer {
                if (!isActive) {
                    val canStart = configApplied && state.lifecycle != AssistLifecycle.SIGNED_OUT
                    if (!canStart) {
                        Text(
                            text = "请先完成登录授权或应用联调配置后再开启辅助",
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                    Button(
                        onClick = onStartClick,
                        enabled = canStart,
                        shape = MaterialTheme.shapes.medium,
                        modifier = Modifier
                            .fillMaxWidth()
                            .heightIn(min = 68.dp),
                    ) {
                        Text("开始辅助", style = MaterialTheme.typography.titleLarge)
                    }
                } else {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(12.dp),
                    ) {
                        OutlinedButton(
                            onClick = onToggleMute,
                            shape = MaterialTheme.shapes.medium,
                            border = BorderStroke(
                                width = if (isMuted) 2.dp else 1.dp,
                                color = if (isMuted) EyeGuideTheme.colors.caution else MaterialTheme.colorScheme.outline,
                            ),
                            colors = ButtonDefaults.outlinedButtonColors(
                                containerColor = if (isMuted) EyeGuideTheme.colors.cautionContainer else MaterialTheme.colorScheme.surface,
                                contentColor = if (isMuted) EyeGuideTheme.colors.onCautionContainer else MaterialTheme.colorScheme.onSurface,
                            ),
                            modifier = Modifier
                                .weight(1f)
                                .heightIn(min = 68.dp)
                                .semantics {
                                    stateDescription = if (isMuted) "已静音" else "声音已开启"
                                },
                        ) {
                            Text(
                                text = if (isMuted) "取消静音" else "静音",
                                style = MaterialTheme.typography.titleMedium,
                            )
                        }
                        Button(
                            onClick = onStopClick,
                            shape = MaterialTheme.shapes.medium,
                            colors = ButtonDefaults.buttonColors(
                                containerColor = MaterialTheme.colorScheme.error,
                                contentColor = MaterialTheme.colorScheme.onError,
                            ),
                            modifier = Modifier
                                .weight(1f)
                                .heightIn(min = 68.dp),
                        ) {
                            Text("停止辅助", style = MaterialTheme.typography.titleMedium)
                        }
                    }
                }
            }
        },
    ) { innerPadding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(innerPadding)
                .statusBarsPadding()
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 20.dp, vertical = 16.dp),
            verticalArrangement = Arrangement.spacedBy(16.dp),
        ) {
            // 顶部品牌头栏
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    EyeGuideLogoMark()
                    Column {
                        Text(
                            text = "EyeGuide 辅助",
                            style = MaterialTheme.typography.headlineSmall,
                            modifier = Modifier.semantics { heading() },
                        )
                        Text(
                            text = "障碍感知 · 盲道识别 · 步行引导",
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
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

            // 核心实时感知态势卡
            val heroBorder = if (isActive) {
                toneForeground(hazardTone).copy(alpha = 0.55f)
            } else {
                EyeGuideTheme.colors.cardBorder
            }
            EyeGuideCard(borderColor = heroBorder) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(
                        text = "实时避障状态",
                        style = MaterialTheme.typography.titleLarge,
                        modifier = Modifier.semantics { heading() },
                    )
                    StatusPill(
                        label = lifecycleLabel(state.lifecycle),
                        tone = lifecycleTone(state.lifecycle),
                        pulsing = state.lifecycle == AssistLifecycle.RUNNING,
                    )
                }

                // 仅稳定状态/错误主动播报，逐帧计数不进入 liveRegion。
                Text(
                    text = state.lastStatusText,
                    style = MaterialTheme.typography.bodyLarge,
                    color = MaterialTheme.colorScheme.onSurface,
                    modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite },
                )

                // 风险态势高亮区
                Surface(
                    shape = MaterialTheme.shapes.medium,
                    color = toneContainer(hazardTone),
                    border = BorderStroke(1.dp, toneForeground(hazardTone).copy(alpha = 0.35f)),
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Column(
                        modifier = Modifier.padding(14.dp),
                        verticalArrangement = Arrangement.spacedBy(4.dp),
                    ) {
                        Text(
                            text = "最近提醒等级",
                            style = MaterialTheme.typography.labelMedium,
                            color = toneOnContainer(hazardTone).copy(alpha = 0.85f),
                        )
                        Text(
                            text = hazardLabel(state.lastHazardLevel),
                            style = MaterialTheme.typography.headlineSmall.copy(fontWeight = FontWeight.Bold),
                            color = toneOnContainer(hazardTone),
                        )
                        state.riskSummary?.let { summary ->
                            Spacer(Modifier.height(2.dp))
                            Text(
                                text = "融合提示：$summary",
                                style = MaterialTheme.typography.bodyMedium,
                                color = toneOnContainer(hazardTone),
                            )
                        }
                    }
                }

                // 感知能力状态胶囊
                state.capabilities?.let { caps ->
                    if (caps.backend == "fake") {
                        BannerNotice(
                            title = "Fake 联调模式",
                            text = "当前画面处理与语音提醒均为模拟结果，不可用于真实出行。",
                            tone = StatusTone.CAUTION,
                        )
                    }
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

                // 帧率与传输指标（三列紧凑瓦片，不打扰 TalkBack）
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    MetricTile(
                        label = "已上传帧",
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
                }

                state.lastErrorMessage?.let { error ->
                    BannerNotice(
                        title = "服务异常",
                        text = error,
                        tone = StatusTone.DANGER,
                        politeLiveRegion = true,
                    )
                }
            }

            // 路线导航入口卡
            EyeGuideCard {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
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
                            text = "支持地点检索、逐步语音播报与手动/保守定位推进",
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }
                navigationMessage?.let {
                    BannerNotice(text = it, tone = StatusTone.CAUTION, politeLiveRegion = true)
                }
                FilledTonalButton(
                    onClick = onOpenNavigation,
                    enabled = configApplied,
                    shape = MaterialTheme.shapes.medium,
                    modifier = Modifier
                        .fillMaxWidth()
                        .heightIn(min = 60.dp),
                ) {
                    Text("打开路线导航", style = MaterialTheme.typography.titleMedium)
                }
            }

            // 账户登录与授权卡片
            authenticationContent()

            // 开发联调凭据（仅 DEBUG 且未通过浏览器登录时显示，支持折叠）
            if (!isActive && showDevelopmentCredentials) {
                EyeGuideCard(
                    containerColor = MaterialTheme.colorScheme.surfaceVariant.copy(alpha = 0.45f),
                ) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                        ) {
                            Text(
                                text = "开发联调凭据",
                                style = MaterialTheme.typography.titleMedium,
                                modifier = Modifier.semantics { heading() },
                            )
                            StatusPill(label = "DEBUG", tone = StatusTone.CAUTION)
                        }
                        TextButton(onClick = { devExpanded = !devExpanded }) {
                            Text(if (devExpanded) "收起" else "展开")
                        }
                    }

                    if (devExpanded) {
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
                            BannerNotice(text = error, tone = StatusTone.DANGER, politeLiveRegion = true)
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

            Spacer(Modifier.height(4.dp))
        }
    }
}

private fun lifecycleLabel(lifecycle: AssistLifecycle) = when (lifecycle) {
    AssistLifecycle.SIGNED_OUT -> "未登录"
    AssistLifecycle.READY -> "已就绪"
    AssistLifecycle.STARTING -> "启动中"
    AssistLifecycle.RUNNING -> "守护中"
    AssistLifecycle.STOPPED -> "已停止"
    AssistLifecycle.ERROR -> "异常"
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
    "none" -> "暂无提醒"
    "low" -> "一般提醒"
    "medium" -> "需要注意"
    "high" -> "高优先级提醒"
    "urgent" -> "紧急提醒"
    else -> "等待分析"
}

private fun hazardTone(level: String, isActive: Boolean) = when (level) {
    "high", "urgent" -> StatusTone.DANGER
    "medium" -> StatusTone.CAUTION
    "none", "low" -> if (isActive) StatusTone.SAFE else StatusTone.NEUTRAL
    else -> StatusTone.NEUTRAL
}

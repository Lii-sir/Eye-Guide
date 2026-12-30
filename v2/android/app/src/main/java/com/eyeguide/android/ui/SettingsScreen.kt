package com.eyeguide.android.ui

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
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Icon
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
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
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import com.eyeguide.android.session.AssistLifecycle
import com.eyeguide.android.session.AssistUiState
import com.eyeguide.android.ui.components.BannerNotice
import com.eyeguide.android.ui.components.CapabilityChip
import com.eyeguide.android.ui.components.CollapsibleCard
import com.eyeguide.android.ui.components.EyeGuideCard
import com.eyeguide.android.ui.components.EyeGuideIcons
import com.eyeguide.android.ui.components.MetricTile
import com.eyeguide.android.ui.components.StatusTone

/**
 * 独立的「设置与诊断」标签页：
 * 收纳所有低频内容（账户、偏好开关、模型能力、帧统计、DEBUG 凭据），
 * 让「避障」和「导航」主屏保持零滚动、清爽专注。
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun SettingsScreen(
    state: AssistUiState,
    showCameraPreview: Boolean,
    onToggleCameraPreview: (Boolean) -> Unit,
    serverUrl: String,
    accessToken: String,
    configApplied: Boolean,
    configError: String?,
    onServerUrlChange: (String) -> Unit,
    onAccessTokenChange: (String) -> Unit,
    onSaveConfig: () -> Unit,
    showDevelopmentCredentials: Boolean,
    authenticationContent: @Composable () -> Unit,
    onStopAll: () -> Unit,
    onOpenSpeechDiagnostics: (() -> Unit)? = null,
    modifier: Modifier = Modifier,
) {
    val isActive = state.lifecycle == AssistLifecycle.STARTING || state.lifecycle == AssistLifecycle.RUNNING
    var devExpanded by rememberSaveable { mutableStateOf(false) }

    LaunchedEffect(configError) {
        if (configError != null) devExpanded = true
    }

    Column(
        modifier = modifier
            .fillMaxSize()
            .statusBarsPadding()
            .verticalScroll(rememberScrollState())
            .padding(horizontal = 18.dp, vertical = 14.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Text(
                text = "设置与诊断",
                style = MaterialTheme.typography.headlineMedium,
                modifier = Modifier.semantics { heading() },
            )
            Text(
                text = "切换到此页不会停止正在运行的避障守护",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }

        if (isActive) {
            Button(onClick = onStopAll, colors = ButtonDefaults.buttonColors(
                containerColor = MaterialTheme.colorScheme.error, contentColor = MaterialTheme.colorScheme.onError),
                modifier = Modifier.fillMaxWidth().heightIn(min = 52.dp)) { Text("停止全部辅助") }
        }
        // 账户与登录态
        authenticationContent()

        // 辅助偏好
        EyeGuideCard {
            Text(
                text = "显示与偏好",
                style = MaterialTheme.typography.titleMedium,
                modifier = Modifier.semantics { heading() },
            )
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Row(
                    modifier = Modifier.weight(1f),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    Icon(
                        imageVector = EyeGuideIcons.Camera,
                        contentDescription = null,
                        tint = MaterialTheme.colorScheme.primary,
                        modifier = Modifier.size(20.dp),
                    )
                    Column {
                        Text(
                            text = "避障时显示实时画面",
                            style = MaterialTheme.typography.bodyLarge,
                        )
                        Text(
                            text = "关闭后改为纯方位雷达与语音，更省电",
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }
                Switch(
                    checked = showCameraPreview,
                    onCheckedChange = onToggleCameraPreview,
                    modifier = Modifier.semantics {
                        contentDescription = "避障时显示实时画面"
                        stateDescription = if (showCameraPreview) "已开启实时画面" else "已关闭实时画面"
                    },
                )
            }
        }

        // 运行详情与诊断
        EyeGuideCard {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Icon(
                    imageVector = EyeGuideIcons.Sliders,
                    contentDescription = null,
                    tint = MaterialTheme.colorScheme.primary,
                    modifier = Modifier.size(20.dp),
                )
                Text(
                    text = "运行诊断与能力",
                    style = MaterialTheme.typography.titleMedium,
                    modifier = Modifier.semantics { heading() },
                )
            }

            state.riskSummary?.let { summary ->
                Surface(
                    shape = RoundedCornerShape(12.dp),
                    color = MaterialTheme.colorScheme.surfaceVariant.copy(alpha = 0.7f),
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Text(
                        text = "融合提示：$summary",
                        style = MaterialTheme.typography.bodyMedium,
                        modifier = Modifier.padding(12.dp),
                    )
                }
            }

            val caps = state.capabilities
            if (caps != null) {
                FlowRow(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    CapabilityChip(name = "障碍物", available = caps.obstacles)
                    CapabilityChip(name = "距离估计", available = caps.depth)
                    CapabilityChip(name = "盲道分割", available = caps.blindRoad)
                }
            } else {
                Text(
                    text = "启动避障并连接服务后，此处会显示实时模型能力状态。",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                MetricTile(label = "已上传", value = state.framesSent.toString(), modifier = Modifier.weight(1f))
                MetricTile(label = "已收结果", value = state.framesReceivedResults.toString(), modifier = Modifier.weight(1f))
                MetricTile(label = "过期丢弃", value = state.framesExpiredDropped.toString(), modifier = Modifier.weight(1f))
                MetricTile(
                    label = "服务端ms",
                    value = state.lastProcessingMs?.toInt()?.toString() ?: "—",
                    modifier = Modifier.weight(1f),
                )
            }
        }

        onOpenSpeechDiagnostics?.let { open ->
            OutlinedButton(onClick = open, modifier = Modifier.fillMaxWidth().heightIn(min = 52.dp)) {
                Text("语音检查与时间戳（联调）")
            }
        }
        // 开发联调凭据（仅 DEBUG 且未通过浏览器登录时显示）
        if (!isActive && showDevelopmentCredentials) {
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

        Spacer(Modifier.height(6.dp))
    }
}

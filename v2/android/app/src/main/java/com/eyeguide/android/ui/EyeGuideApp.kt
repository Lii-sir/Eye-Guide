package com.eyeguide.android.ui

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import com.eyeguide.android.session.AssistLifecycle
import com.eyeguide.android.session.AssistUiState
import com.eyeguide.android.session.CloudConnectionState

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
    // 操作固定在底部，内容可滚动；键盘及大字体不能把停止按钮挤出屏幕。
    Scaffold(
        modifier = Modifier.imePadding(),
        bottomBar = {
            Column(Modifier.fillMaxWidth().navigationBarsPadding().padding(20.dp)) {
                if (!isActive) {
                    Button(onClick = onStartClick,
                        enabled = configApplied && state.lifecycle != AssistLifecycle.SIGNED_OUT,
                        modifier = Modifier.fillMaxWidth().heightIn(min = 68.dp)) {
                        Text("开始辅助", style = MaterialTheme.typography.titleLarge)
                    }
                } else {
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                        OutlinedButton(onClick = onToggleMute,
                            modifier = Modifier.weight(1f).heightIn(min = 68.dp).semantics {
                                stateDescription = if (isMuted) "已静音" else "声音已开启"
                            }) {
                            Text(if (isMuted) "取消静音" else "静音")
                        }
                        Button(onClick = onStopClick,
                            colors = ButtonDefaults.buttonColors(containerColor = MaterialTheme.colorScheme.error),
                            modifier = Modifier.weight(1f).heightIn(min = 68.dp)) {
                            Text("停止辅助", style = MaterialTheme.typography.titleMedium)
                        }
                    }
                }
            }
        },
    ) { innerPadding ->
        Column(Modifier.fillMaxSize().padding(innerPadding).verticalScroll(rememberScrollState()).padding(20.dp),
            verticalArrangement = Arrangement.spacedBy(16.dp)) {
            Text("EyeGuide 辅助", style = MaterialTheme.typography.headlineSmall)
            authenticationContent()
            Button(onClick = onOpenNavigation, enabled = configApplied,
                modifier = Modifier.fillMaxWidth().heightIn(min = 64.dp)) { Text("打开路线导航") }
            navigationMessage?.let { Text(it, modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite }) }
            Card(Modifier.fillMaxWidth()) {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    // 仅稳定状态/错误主动播报，逐帧计数不进入 liveRegion。
                    Text(state.lastStatusText, modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite },
                        style = MaterialTheme.typography.titleMedium)
                    Text("连接：${connectionLabel(state.cloudConnection)}")
                    if (state.capabilities?.backend == "fake") {
                        Text("Fake 联调：画面处理和语音为模拟结果", style = MaterialTheme.typography.bodyMedium)
                    }
                    Text("最近提醒：${hazardLabel(state.lastHazardLevel)}")
                    state.riskSummary?.let { Text("融合提示：$it", style = MaterialTheme.typography.bodyMedium) }
                    Text("已上传：${state.framesSent} 帧 | 已收结果：${state.framesReceivedResults} | 过期丢弃：${state.framesExpiredDropped}",
                        style = MaterialTheme.typography.bodySmall)
                    state.lastErrorMessage?.let { error ->
                        Text(error, color = MaterialTheme.colorScheme.error,
                            modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite })
                    }
                }
            }
            if (!isActive && showDevelopmentCredentials) {
                OutlinedTextField(value = serverUrl, onValueChange = onServerUrlChange,
                    label = { Text("HTTPS 后端地址") }, singleLine = true,
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri),
                    modifier = Modifier.fillMaxWidth())
                OutlinedTextField(value = accessToken, onValueChange = onAccessTokenChange,
                    label = { Text("访问令牌（开发联调）") }, singleLine = true,
                    visualTransformation = PasswordVisualTransformation(),
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
                    modifier = Modifier.fillMaxWidth())
                configError?.let { error ->
                    Text(error, color = MaterialTheme.colorScheme.error,
                        modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite })
                }
                OutlinedButton(onClick = onSaveConfig,
                    modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp)) {
                    Text(if (configApplied) "配置已应用" else "应用配置并就绪")
                }
            }
        }
    }
}

private fun connectionLabel(state: CloudConnectionState) = when (state) {
    CloudConnectionState.OFFLINE -> "已断开"
    CloudConnectionState.CONNECTING -> "正在连接"
    CloudConnectionState.ONLINE -> "在线"
    CloudConnectionState.RECONNECTING -> "正在重连"
}

private fun hazardLabel(level: String) = when (level) {
    "none" -> "暂无提醒"
    "low" -> "一般提醒"
    "medium" -> "需要注意"
    "high" -> "高优先级提醒"
    "urgent" -> "紧急提醒"
    else -> "未知"
}

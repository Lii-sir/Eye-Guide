package com.eyeguide.android.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import com.eyeguide.android.session.AssistLifecycle
import com.eyeguide.android.session.AssistUiState

@Composable
fun EyeGuideScreen(
    state: AssistUiState,
    serverUrl: String,
    accessToken: String,
    onServerUrlChange: (String) -> Unit,
    onAccessTokenChange: (String) -> Unit,
    onSaveConfig: () -> Unit,
    onStartClick: () -> Unit,
    onStopClick: () -> Unit,
    onToggleMute: () -> Unit,
) {
    val isActive = state.lifecycle == AssistLifecycle.STARTING || state.lifecycle == AssistLifecycle.RUNNING

    Scaffold { innerPadding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(innerPadding)
                .padding(20.dp),
            verticalArrangement = Arrangement.spacedBy(16.dp),
        ) {
            Text(
                text = "EyeGuide 辅助导航（V2 P2 联调）",
                style = MaterialTheme.typography.headlineSmall,
            )

            // 重要状态使用 liveRegion，确保 TalkBack 屏幕阅读器主动播报变化，不只依赖颜色。
            Card(
                modifier = Modifier
                    .fillMaxWidth()
                    .semantics {
                        liveRegion = LiveRegionMode.Polite
                        contentDescription = "当前状态：${state.lastStatusText}，连接：${state.cloudConnection}"
                    },
            ) {
                Column(
                    modifier = Modifier.padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Text(
                        text = state.lastStatusText,
                        style = MaterialTheme.typography.titleMedium,
                    )
                    Text(
                        text = "生命周期：${state.lifecycle} | 云端：${state.cloudConnection}",
                        style = MaterialTheme.typography.bodyMedium,
                    )
                    Text(
                        text = "最近风险等级：${state.lastHazardLevel}",
                        style = MaterialTheme.typography.bodyMedium,
                    )
                    Text(
                        text = "已上传帧：${state.framesSent} | 已收结果：${state.framesReceivedResults} | 过期丢弃：${state.framesExpiredDropped}",
                        style = MaterialTheme.typography.bodySmall,
                    )
                    if (state.lastErrorMessage != null) {
                        Text(
                            text = "错误详情：${state.lastErrorMessage}",
                            color = MaterialTheme.colorScheme.error,
                            style = MaterialTheme.typography.bodySmall,
                        )
                    }
                }
            }

            if (!isActive) {
                OutlinedTextField(
                    value = serverUrl,
                    onValueChange = onServerUrlChange,
                    label = { Text("后端地址（如 https://api.example.com）") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                OutlinedTextField(
                    value = accessToken,
                    onValueChange = onAccessTokenChange,
                    label = { Text("Bearer Access Token（开发联调）") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                OutlinedButton(
                    onClick = onSaveConfig,
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Text("应用配置并就绪")
                }
            }

            Spacer(modifier = Modifier.weight(1f))

            // 大尺寸主操作按钮，便于视障用户定位
            if (!isActive) {
                Button(
                    onClick = onStartClick,
                    enabled = state.lifecycle != AssistLifecycle.SIGNED_OUT,
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(68.dp),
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
                        modifier = Modifier
                            .weight(1f)
                            .height(68.dp),
                    ) {
                        Text(if (state.isMuted) "取消静音" else "静音")
                    }
                    Button(
                        onClick = onStopClick,
                        colors = ButtonDefaults.buttonColors(
                            containerColor = MaterialTheme.colorScheme.error,
                        ),
                        modifier = Modifier
                            .weight(1f)
                            .height(68.dp),
                    ) {
                        Text("停止辅助", style = MaterialTheme.typography.titleMedium)
                    }
                }
            }
        }
    }
}

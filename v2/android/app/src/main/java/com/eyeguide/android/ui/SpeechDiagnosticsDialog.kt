package com.eyeguide.android.ui

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.eyeguide.android.speech.*
import java.util.Locale

/** 仅Debug设置入口使用；不改变三个主标签布局，不请求相机/定位或调整系统音量。 */
@Composable fun SpeechDiagnosticsDialog(speech: SpeechArbiter, allowProbe: Boolean,
    onSave: (SpeechDiagnosticSnapshot) -> Boolean, onClose: () -> Unit) {
    val snapshot by speech.diagnostics.state.collectAsStateWithLifecycle()
    var message by remember { mutableStateOf<String?>(null) }
    DisposableEffect(speech) { onDispose { speech.stopControlled() } }
    LaunchedEffect(allowProbe) { if (!allowProbe) speech.stopControlled() }
    fun ms(value: Double?) = value?.let { String.format(Locale.ROOT, "%.1f ms", it) } ?: "尚未测得"
    AlertDialog(
        onDismissRequest = onClose,
        title = { Text("语音检查与时间戳", Modifier.semantics { heading() }) },
        text = {
            Column(Modifier.heightIn(max = 480.dp).verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text("CameraX分析帧入口 → 同帧结果接收 → TTS开始回调。回调发生在音频播放前，不是声学测量。")
                Text("最近结果接收：${ms(snapshot.lastCaptureToResultMs)}")
                Text("最近播报同帧：接收 ${ms(snapshot.lastSpokenFrameToResultMs)}；TTS回调 ${ms(snapshot.lastCaptureToTtsStartMs)}")
                Text("该帧结果到TTS回调：${ms(snapshot.lastResultToTtsStartMs)}")
                Text("模型播报开始 ${snapshot.modelStarts}；开始前拒绝/抑制 ${snapshot.suppressed}")
                if (snapshot.simulatedResults > 0 || snapshot.simulatedStarts > 0)
                    Text("模拟或未知后端：${snapshot.simulatedResults} 结果、${snapshot.simulatedStarts} 播报；不计入真实模型指标")
                Text("模型紧急抢占导航：${snapshot.modelUrgentPreemptions}；请求到回调：${ms(snapshot.lastModelUrgentRequestToStartMs?.toDouble())}")
                HorizontalDivider()
                Text("受控测试（不是模型告警）", style = MaterialTheme.typography.titleMedium)
                Text("先播放测试导航，听到后再点测试抢占。测试不含采集时刻，不计入模型时延。请先停止实际避障与路线。")
                OutlinedButton(enabled = allowProbe, onClick = {
                    message = if (speech.startControlledNavigation()) "测试导航已提交，等待TTS开始" else "请检查静音、语音引擎或未结束的播报"
                }, modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp)) { Text("播放测试导航") }
                OutlinedButton(enabled = allowProbe && speech.controlledNavigationStarted, onClick = {
                    message = if (speech.triggerControlledUrgent()) "已请求受控抢占" else "请先播放测试导航并等待开始"
                }, modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp)) { Text("测试抢占") }
                OutlinedButton(onClick = { speech.stopControlled(); message = "测试语音已停止" },
                    modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp)) { Text("停止测试语音") }
                Text("受控抢占回调次数 ${snapshot.controlledUrgentPreemptions}；请求到回调：${ms(snapshot.lastControlledUrgentRequestToStartMs?.toDouble())}")
                Text("当前播放器实例累计，最近32事件；不含图像、位置、令牌、会话标识或播报文本。")
                TextButton(onClick = { message = if (onSave(snapshot)) "脱敏诊断已保存到应用内部" else "保存未完成" }) { Text("保存脱敏诊断") }
                message?.let { Text(it, Modifier.semantics { liveRegion = LiveRegionMode.Polite }) }
            }
        },
        confirmButton = { TextButton(onClick = onClose) { Text("关闭并停止测试") } },
    )
}

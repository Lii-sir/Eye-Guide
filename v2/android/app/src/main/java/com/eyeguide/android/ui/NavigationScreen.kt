package com.eyeguide.android.ui

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.*
import androidx.compose.ui.unit.dp
import com.eyeguide.android.navigation.NavigationUiState
import com.eyeguide.android.protocol.MapPlace

/** 无地图图片依赖：候选、预览和当前步骤均可直接被TalkBack逐项读取。 */
@Composable
fun NavigationScreen(
    state: NavigationUiState, muted: Boolean, assistStatus: String, assistRunning: Boolean,
    onCity: (String) -> Unit, onQuery: (Boolean, String) -> Unit,
    onSearch: (Boolean) -> Unit, onSelect: (Boolean, MapPlace) -> Unit,
    onUseLocation: () -> Unit, onManualOrigin: () -> Unit, onRefreshLocation: () -> Unit,
    onLocationSettings: () -> Unit, onAppSettings: () -> Unit,
    onPlan: () -> Unit, onAction: (String) -> Unit, onRetry: () -> Unit, onReplan: () -> Unit,
    onCancel: () -> Unit, onBack: () -> Unit, onStopAll: () -> Unit,
    onStartAssist: () -> Unit, onMute: () -> Unit,
    onAutomatic: (Boolean) -> Unit,
) {
    var showAutomaticConsent by remember { mutableStateOf(false) }
    if (showAutomaticConsent) AlertDialog(onDismissRequest = { showAutomaticConsent = false },
        title = { Text("选择保守定位推进（未实地验证）") },
        text = { Text("仅前台获取新定位并发送给你的服务器，最多每2秒一次；不保存位置轨迹，不逐点发送给地图商。证据不足、断网或离开页面会暂停。仅推进步骤，不判断道路安全或实际到达，最后一步仍需手动确认。") },
        confirmButton = { TextButton(onClick = { showAutomaticConsent = false; onAutomatic(true) }) { Text("同意数据使用并选择") } },
        dismissButton = { TextButton(onClick = { showAutomaticConsent = false }) { Text("继续手动") } })
    BackHandler(onBack = onBack)
    Scaffold(modifier = Modifier.imePadding(), bottomBar = {
        Column(Modifier.fillMaxWidth().navigationBarsPadding().padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            when {
                state.needsSync -> Button(onClick = onRetry, enabled = !state.busy,
                    modifier = Modifier.fillMaxWidth().heightIn(min = 64.dp)) { Text("恢复后同步路线，不重复推进") }
                state.resumeRequired -> Button(onClick = { onAction("confirm") }, enabled = !state.busy,
                    modifier = Modifier.fillMaxWidth().heightIn(min = 64.dp)) { Text("确认继续这条路线") }
                state.active -> Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(onClick = { onAction("advance") }, enabled = !state.busy,
                        modifier = Modifier.weight(1f).heightIn(min = 64.dp)) { Text("我已完成当前步") }
                    OutlinedButton(onClick = { onAction("repeat") }, enabled = !state.busy,
                        modifier = Modifier.weight(1f).heightIn(min = 64.dp)) { Text("重复当前指令") }
                }
                state.preview -> Button(onClick = { onAction("confirm") }, enabled = !state.busy &&
                    state.route?.locationState in setOf("manual", "fresh"),
                    modifier = Modifier.fillMaxWidth().heightIn(min = 64.dp)) { Text("确认起终点，开始手动导航") }
                state.route == null -> Button(onClick = onPlan, enabled = state.canPlan && !state.busy,
                    modifier = Modifier.fillMaxWidth().heightIn(min = 64.dp)) { Text("预览步行路线") }
                else -> Button(onClick = onReplan, modifier = Modifier.fillMaxWidth().heightIn(min = 56.dp)) { Text("重新规划") }
            }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedButton(onClick = onMute, modifier = Modifier.weight(1f).heightIn(min = 56.dp).semantics {
                    stateDescription = if (muted) "全部提示已静音" else "声音已开启"
                }) { Text(if (muted) "取消静音" else "静音全部提示") }
                OutlinedButton(onClick = onCancel, modifier = Modifier.weight(1f).heightIn(min = 56.dp)) {
                    Text(if (state.busy) "取消当前操作" else "结束导航")
                }
            }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                TextButton(onClick = onBack, modifier = Modifier.weight(1f).heightIn(min = 48.dp)) {
                    Text(if (state.active || state.preview) "结束导航并返回辅助" else "返回辅助")
                }
                Button(onClick = onStopAll, colors = ButtonDefaults.buttonColors(containerColor = MaterialTheme.colorScheme.error),
                    modifier = Modifier.weight(1f).heightIn(min = 56.dp)) { Text("停止全部辅助") }
            }
        }
    }) { padding ->
        Column(Modifier.fillMaxSize().padding(padding).imePadding().verticalScroll(rememberScrollState()).padding(20.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp)) {
            Text("路线导航", style = MaterialTheme.typography.headlineMedium, modifier = Modifier.semantics { heading() })
            Text("路线仅供辅助，不代表可以通行；默认手动确认步骤，最后一步始终由你核对。")
            if (state.status?.isDemo == true) Text("演示模式：地点和路线为模拟内容，不能用于实际出行", color = MaterialTheme.colorScheme.error)
            Text(state.message, modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite })
            state.error?.let { Text(it, color = MaterialTheme.colorScheme.error, modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite }) }
            if (state.error != null) OutlinedButton(onClick = onRetry, enabled = !state.busy,
                modifier = Modifier.fillMaxWidth().heightIn(min = 56.dp)) { Text(if (state.needsSync) "同步当前路线" else "重试") }
            if (state.busy) Text("正在处理，请稍候；仍可取消或停止全部辅助。")
            Text("避障辅助：$assistStatus")
            if (!assistRunning) OutlinedButton(onClick = onStartAssist,
                modifier = Modifier.fillMaxWidth().heightIn(min = 56.dp)) { Text("同时开启避障辅助") }

            val route = state.route
            if (route == null) LocationCard(state, onRefreshLocation, onLocationSettings, onAppSettings)

            if (route == null) {
                OutlinedTextField(value = state.city, onValueChange = onCity, enabled = !state.busy,
                    label = { Text("城市或城市代码") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                if (state.useDeviceOrigin) {
                    Text("起点：设备定位（规划时发送WGS84、采集时间和精度）")
                    OutlinedButton(onClick = onManualOrigin, modifier = Modifier.fillMaxWidth().heightIn(min = 56.dp)) { Text("改用手动起点") }
                } else {
                    Text(state.origin?.let { "已选起点：${it.name}" } ?: "尚未选择起点")
                    SearchField(true, state.originQuery, state.originCandidates, state.busy, onQuery, onSearch, onSelect)
                    OutlinedButton(onClick = onUseLocation, enabled = state.status?.isDemo == false && !state.busy,
                        modifier = Modifier.fillMaxWidth().heightIn(min = 56.dp)) { Text("使用当前位置为起点") }
                }
                Text(state.destination?.let { "已选目的地：${it.name}" } ?: "尚未选择目的地")
                SearchField(false, state.destinationQuery, state.destinationCandidates, state.busy, onQuery, onSearch, onSelect)
            } else {
                Card(Modifier.fillMaxWidth()) {
                    Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                        Text("${route.originLabel} → ${route.destinationLabel}", style = MaterialTheme.typography.titleLarge)
                        Text("路线来源：" + when (route.provider) { "amap" -> "高德地图"; "demo" -> "演示数据"; else -> route.provider })
                        Text("地图估算约${route.distanceMeters.toInt()}米，约${(route.durationSeconds/60).toInt()}分钟，共${route.steps.size}步")
                        if (state.active) Text("第${route.currentStepIndex+1}步，共${route.steps.size}步")
                        // 不设置自动liveRegion，避免与单一TTS仲裁重复播报；可由TalkBack聚焦读取。
                        Text(route.instruction, style = MaterialTheme.typography.headlineSmall, modifier = Modifier.semantics { heading() })
                        state.speechMessage?.let { Text(it) }
                        if (state.preview) {
                            var expanded by remember(route.routeId) { mutableStateOf(false) }
                            route.steps.take(if (expanded) route.steps.size else 5).forEachIndexed { index, step ->
                                Text("第${index+1}步：${step.instruction}，约${step.distanceMeters.toInt()}米")
                            }
                            if (route.steps.size > 5) TextButton(onClick = { expanded = !expanded }) { Text(if (expanded) "收起路线步骤" else "查看全部${route.steps.size}步") }
                        }
                    }
                }
                if (state.active) {
                    // 状态可由TalkBack聚焦读取；路线主动播报统一经SpeechArbiter。
                    state.automaticMessage?.let { Text(it) }
                    if (route.automaticProgressAvailable && !route.isDemo) {
                        OutlinedButton(onClick = {
                            if (state.automaticRunning) onAutomatic(false) else showAutomaticConsent = true
                        }, enabled = !state.busy && !state.needsSync && !state.resumeRequired,
                            modifier = Modifier.fillMaxWidth().heightIn(min = 56.dp)) {
                            Text(if (state.automaticRunning) "关闭定位推进，改为手动" else "选择保守定位推进（未实地验证）")
                        }
                    } else Text(when (route.automaticProgressBlocker) {
                        "manual_finish_required" -> "最后一步始终由你手动确认，请自行核对目的地，不自动判断到达。"
                        "map_unavailable" -> "地图暂不可用，定位推进未开启；可结束后重新规划。"
                        else -> "本段缺少可靠的定位推进条件（同系几何或道路证据），请继续手动。"
                    })
                }
                if (state.preview || state.active) OutlinedButton(onClick = onReplan, enabled = !state.busy,
                    modifier = Modifier.fillMaxWidth().heightIn(min = 56.dp)) { Text("结束当前路线并重新预览") }
                LocationCard(state, onRefreshLocation, onLocationSettings, onAppSettings)
            }
        }
    }
}

@Composable private fun SearchField(origin: Boolean, query: String, candidates: List<MapPlace>, busy: Boolean,
    onQuery: (Boolean, String) -> Unit, onSearch: (Boolean) -> Unit, onSelect: (Boolean, MapPlace) -> Unit) {
    val name = if (origin) "起点" else "目的地"
    OutlinedTextField(value = query, onValueChange = { onQuery(origin, it) }, enabled = !busy,
        label = { Text("${name}关键词") }, singleLine = true, modifier = Modifier.fillMaxWidth())
    OutlinedButton(onClick = { onSearch(origin) }, enabled = !busy && query.isNotBlank(),
        modifier = Modifier.fillMaxWidth().heightIn(min = 56.dp)) { Text("搜索$name") }
    candidates.forEach { place ->
        OutlinedButton(onClick = { onSelect(origin, place) }, enabled = !busy,
            modifier = Modifier.fillMaxWidth().heightIn(min = 64.dp).semantics(mergeDescendants = true) {}) {
            Column { Text("选择$name：${place.name}"); Text(place.address, style = MaterialTheme.typography.bodyMedium) }
        }
    }
}

@Composable private fun LocationCard(state: NavigationUiState, onRefreshLocation: () -> Unit,
    onLocationSettings: () -> Unit, onAppSettings: () -> Unit) {
    Card(Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text("本机定位", style = MaterialTheme.typography.titleMedium, modifier = Modifier.semantics { heading() })
            val locationText = when (state.locationStatus) {
                "fresh" -> "有效定位，WGS84，精度约${state.fix?.accuracyMeters?.toInt()}米，${state.locationAgeSeconds ?: 0}秒前采集"
                "locating" -> "正在获取定位，最长约20秒"
                "stale" -> "定位已过期，请刷新"
                "inaccurate" -> "定位精度不足，请刷新或改用手动起点"
                "permission_required" -> "未获得定位权限，可重新授权或手动选点"
                "disabled" -> "系统定位已关闭，可开启后刷新"
                else -> "定位不可用，可刷新或手动选点"
            }
            Text(locationText)
            if (state.status?.isDemo == true) Text("演示路线只用演示起点；刷新定位仅在本机显示，不会上传。")
            OutlinedButton(onClick = onRefreshLocation,
                modifier = Modifier.fillMaxWidth().heightIn(min = 56.dp)) { Text("授权并刷新定位") }
            if (state.locationStatus == "disabled") TextButton(onClick = onLocationSettings) { Text("打开系统定位设置") }
            if (state.locationStatus == "permission_required") TextButton(onClick = onAppSettings) { Text("打开应用权限设置") }
        }
    }
}

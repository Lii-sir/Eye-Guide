package com.eyeguide.android.ui

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.platform.LocalSoftwareKeyboardController
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import com.eyeguide.android.navigation.NavigationUiState
import com.eyeguide.android.protocol.MapPlace
import com.eyeguide.android.ui.components.EyeGuideCard

/** 搜索结果单独滚动，不再把起终点表单挤到主页面下方；选中后仍须核对地点身份。 */
@Composable
internal fun PlacePickerDialog(
    origin: Boolean,
    state: NavigationUiState,
    onCity: (String) -> Unit,
    onQuery: (Boolean, String) -> Unit,
    onSearch: (Boolean) -> Unit,
    onConfirm: (MapPlace) -> Unit,
    onClose: () -> Unit,
) {
    val name = if (origin) "起点" else "目的地"
    val query = if (origin) state.originQuery else state.destinationQuery
    val candidates = if (origin) state.originCandidates else state.destinationCandidates
    var selected by remember(origin) { mutableStateOf<MapPlace?>(null) }
    Dialog(onDismissRequest = { if (selected != null) selected = null else onClose() },
        properties = DialogProperties(usePlatformDefaultWidth = false, decorFitsSystemWindows = false)) {
        // 使用弹窗自身的焦点/键盘控制器，搜索后确实收起这一窗口的输入法。
        val focus = LocalFocusManager.current
        val keyboard = LocalSoftwareKeyboardController.current
        fun search() {
            if (state.busy || query.isBlank() || state.city.isBlank()) return
            focus.clearFocus(); keyboard?.hide()
            onSearch(origin)
        }
        fun close() { focus.clearFocus(); keyboard?.hide(); onClose() }
        Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
            Column(Modifier.fillMaxSize().safeDrawingPadding().imePadding().padding(16.dp),
                verticalArrangement = Arrangement.spacedBy(12.dp)) {
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                    Text(if (selected == null) "选择$name" else "核对$name",
                        Modifier.weight(1f).semantics { heading() }, style = MaterialTheme.typography.headlineSmall)
                    TextButton(onClick = ::close) { Text("关闭") }
                }
                val place = selected
                if (place == null) {
                    OutlinedTextField(state.city, onCity, enabled = !state.busy,
                        label = { Text("搜索城市") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                    OutlinedTextField(query, { onQuery(origin, it) }, enabled = !state.busy,
                        label = { Text("${name}名称或地址") }, singleLine = true,
                        keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
                        keyboardActions = KeyboardActions(onSearch = { search() }), modifier = Modifier.fillMaxWidth())
                    Button(onClick = ::search, enabled = !state.busy && query.isNotBlank() && state.city.isNotBlank(),
                        modifier = Modifier.fillMaxWidth().heightIn(min = 52.dp)) { Text("搜索$name") }
                    if (state.busy) LinearProgressIndicator(Modifier.fillMaxWidth())
                    state.error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
                    // 搜索和关闭始终在屏幕上，候选列表有独立的有界滚动区域。
                    LazyColumn(Modifier.weight(1f).fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                        if (candidates.isEmpty() && !state.busy) item {
                            Text(if (state.message.contains("没有找到")) state.message else
                                "填写城市和关键词后搜索，再核对类型与地址；不会自动选择首项。")
                        }
                        itemsIndexed(candidates, key = { index, item -> "$index:${item.provider}:${item.placeId}" }) { _, item ->
                            OutlinedButton(onClick = { keyboard?.hide(); selected = item }, enabled = !state.busy,
                                modifier = Modifier.fillMaxWidth().heightIn(min = 72.dp).semantics(mergeDescendants = true) {}) {
                                Column(Modifier.fillMaxWidth().padding(vertical = 6.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                                    Text(item.name, style = MaterialTheme.typography.titleMedium)
                                    Text(item.details, style = MaterialTheme.typography.bodyMedium)
                                }
                            }
                        }
                    }
                } else {
                    Column(Modifier.weight(1f).verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                        EyeGuideCard {
                            Text(place.name, Modifier.semantics { heading() }, style = MaterialTheme.typography.headlineSmall)
                            Text("类型：${place.typeLabel}")
                            Text("地区：${place.areaLabel}")
                            Text("地址：${place.address.ifBlank { "详细地址未提供，请核对" }}")
                            Text("来源：${place.sourceLabel}")
                        }
                        Text("请确认这是你要选的具体地点，名称相似不代表同一地点。")
                        if (place !in candidates) Text("候选已更新，请返回列表重新选择。", color = MaterialTheme.colorScheme.error)
                    }
                    // 固定确认区，大字和长地址不会把确认按钮推到屏幕外。
                    Button(onClick = { focus.clearFocus(); keyboard?.hide(); onConfirm(place) },
                        enabled = !state.busy && place in candidates,
                        modifier = Modifier.fillMaxWidth().heightIn(min = 56.dp)) {
                        Text(if (origin && state.destination == null) "确认起点，继续选目的地" else "确认$name")
                    }
                    OutlinedButton(onClick = { selected = null }, modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp)) {
                        Text("返回候选列表")
                    }
                }
            }
        }
    }
}

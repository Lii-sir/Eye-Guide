package com.eyeguide.android.auth

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.*
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.*
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp

/** 只有服务地址，没有用户名/密码输入；身份凭据由外部系统浏览器交给IdP。 */
@Composable fun LoginPanel(state: LoginUiState, backend: String, issuer: String, error: String?,
    onBackend: (String) -> Unit, onIssuer: (String) -> Unit, onLogin: () -> Unit, onLogout: () -> Unit, onCancel: () -> Unit) {
    Card(Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Text("登录与授权", style = MaterialTheme.typography.titleLarge, modifier = Modifier.semantics { heading() })
            Text(state.message, modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite })
            error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
            if (state.signedIn) {
                Button(onClick = onLogout, modifier = Modifier.fillMaxWidth().heightIn(min = 56.dp)) { Text("停止辅助并退出登录") }
            } else {
                val busy = state.status == "signing_in"
                OutlinedTextField(backend, onBackend, enabled = !busy, label = { Text("HTTPS辅助服务地址") },
                    // URL使用专用键盘，避免中文输入法把冒号/斜线和域名转换成中文候选。
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri),
                    singleLine = true, modifier = Modifier.fillMaxWidth())
                OutlinedTextField(issuer, onIssuer, enabled = !busy, label = { Text("身份服务地址（由维护者提供）") },
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri),
                    singleLine = true, modifier = Modifier.fillMaxWidth())
                Text("将打开系统浏览器登录。App不收集账号密码；退出后请在浏览器确认身份服务退出。")
                Button(onClick = if (busy) onCancel else onLogin,
                    modifier = Modifier.fillMaxWidth().heightIn(min = 56.dp)) { Text(if (busy) "取消本次登录" else "通过浏览器登录") }
            }
        }
    }
}

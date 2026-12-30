package com.eyeguide.android.auth

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import com.eyeguide.android.ui.components.BannerNotice
import com.eyeguide.android.ui.components.EyeGuideCard
import com.eyeguide.android.ui.components.StatusPill
import com.eyeguide.android.ui.components.StatusTone
import com.eyeguide.android.ui.theme.EyeGuideTheme

/** 只有服务地址，没有用户名/密码输入；身份凭据由外部系统浏览器交给IdP。 */
@Composable
fun LoginPanel(
    state: LoginUiState,
    backend: String,
    issuer: String,
    error: String?,
    onBackend: (String) -> Unit,
    onIssuer: (String) -> Unit,
    onLogin: () -> Unit,
    onLogout: () -> Unit,
    onCancel: () -> Unit,
) {
    val busy = state.status == "signing_in"
    val pillLabel = when {
        state.signedIn -> "已登录"
        busy -> "授权中"
        else -> "未登录"
    }
    val pillTone = when {
        state.signedIn -> StatusTone.SAFE
        busy -> StatusTone.CAUTION
        else -> StatusTone.NEUTRAL
    }

    EyeGuideCard {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(
                text = "登录与授权",
                style = MaterialTheme.typography.titleLarge,
                modifier = Modifier.semantics { heading() },
            )
            StatusPill(label = pillLabel, tone = pillTone, pulsing = busy)
        }

        Text(
            text = state.message,
            style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite },
        )

        if (busy) {
            LinearProgressIndicator(
                modifier = Modifier.fillMaxWidth(),
                color = MaterialTheme.colorScheme.primary,
            )
        }

        error?.let {
            BannerNotice(text = it, tone = StatusTone.DANGER, politeLiveRegion = true)
        }

        if (state.signedIn) {
            OutlinedButton(
                onClick = onLogout,
                shape = MaterialTheme.shapes.medium,
                border = BorderStroke(1.dp, EyeGuideTheme.colors.danger.copy(alpha = 0.55f)),
                colors = ButtonDefaults.outlinedButtonColors(contentColor = EyeGuideTheme.colors.danger),
                modifier = Modifier
                    .fillMaxWidth()
                    .heightIn(min = 56.dp),
            ) {
                Text("停止辅助并退出登录", style = MaterialTheme.typography.labelLarge)
            }
        } else {
            OutlinedTextField(
                value = backend,
                onValueChange = onBackend,
                enabled = !busy,
                label = { Text("HTTPS 辅助服务地址") },
                // URL使用专用键盘，避免中文输入法把冒号/斜线和域名转换成中文候选。
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri),
                singleLine = true,
                shape = RoundedCornerShape(14.dp),
                modifier = Modifier.fillMaxWidth(),
            )
            OutlinedTextField(
                value = issuer,
                onValueChange = onIssuer,
                enabled = !busy,
                label = { Text("身份服务地址（由维护者提供）") },
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri),
                singleLine = true,
                shape = RoundedCornerShape(14.dp),
                modifier = Modifier.fillMaxWidth(),
            )
            Surface(
                shape = RoundedCornerShape(12.dp),
                color = MaterialTheme.colorScheme.surfaceVariant.copy(alpha = 0.65f),
                modifier = Modifier.fillMaxWidth(),
            ) {
                Text(
                    text = "将打开系统浏览器完成 OIDC 授权。App 不收集账号密码；退出后请在浏览器确认身份服务已登出。",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.padding(12.dp),
                )
            }
            if (busy) {
                OutlinedButton(
                    onClick = onCancel,
                    shape = MaterialTheme.shapes.medium,
                    modifier = Modifier
                        .fillMaxWidth()
                        .heightIn(min = 56.dp),
                ) {
                    Text("取消本次登录", style = MaterialTheme.typography.labelLarge)
                }
            } else {
                Button(
                    onClick = onLogin,
                    shape = MaterialTheme.shapes.medium,
                    modifier = Modifier
                        .fillMaxWidth()
                        .heightIn(min = 56.dp),
                ) {
                    Text("通过浏览器登录", style = MaterialTheme.typography.labelLarge)
                }
            }
        }
    }
}

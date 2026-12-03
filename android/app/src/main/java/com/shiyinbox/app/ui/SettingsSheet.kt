package com.shiyinbox.app.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.unit.dp
import com.shiyinbox.app.model.Platform

@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun SettingsSheet(
    cookies: Map<String, String>,
    darkTheme: Boolean,
    onSaveCookies: (Map<String, String>) -> Unit,
    onDarkTheme: (Boolean) -> Unit,
    onDismiss: () -> Unit,
) {
    // Keep credentials out of the Activity saved-instance-state bundle.
    var edits by remember { mutableStateOf(emptyMap<String, String>()) }
    val hasChanges = edits.any { (platform, value) -> value.trim() != cookies[platform].orEmpty() }
    ModalBottomSheet(
        onDismissRequest = onDismiss,
        sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true),
        containerColor = MaterialTheme.colorScheme.surface,
    ) {
        Column(Modifier.fillMaxWidth().imePadding()) {
            SheetHeading("设置", onDismiss)
            Column(
                modifier = Modifier.fillMaxWidth().weight(1f, fill = false)
                    .verticalScroll(rememberScrollState()).padding(horizontal = 20.dp, vertical = 8.dp),
                verticalArrangement = Arrangement.spacedBy(20.dp),
            ) {
                Surface(
                    color = MaterialTheme.colorScheme.surfaceVariant,
                    shape = RoundedCornerShape(16.dp),
                ) {
                    Row(
                        Modifier.fillMaxWidth()
                            .toggleable(value = darkTheme, role = Role.Switch, onValueChange = onDarkTheme)
                            .padding(horizontal = 16.dp, vertical = 12.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.SpaceBetween,
                    ) {
                        Text("深色模式", style = MaterialTheme.typography.titleSmall)
                        Switch(checked = darkTheme, onCheckedChange = null)
                    }
                }
                Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    SectionHeading("平台 Cookie")
                    SupportingText("Cookie 保存在本机，供对应平台解析使用。清空后点「保存 Cookie」即可移除。")
                }
                Platform.entries.forEach { platform ->
                    key(platform) {
                        CookieField(
                            platform = platform.label,
                            value = edits[platform.id] ?: cookies[platform.id].orEmpty(),
                            onChange = { edits = edits + (platform.id to it) },
                        )
                    }
                }
                Surface(
                    shape = RoundedCornerShape(16.dp),
                    color = MaterialTheme.colorScheme.surfaceVariant.copy(alpha = 0.55f),
                ) {
                    Column(
                        Modifier.fillMaxWidth().padding(16.dp),
                        verticalArrangement = Arrangement.spacedBy(6.dp),
                    ) {
                        SectionHeading("关于拾音盒")
                        SupportingText("从分享链接提取音轨，在手机上试听、裁剪并导出。")
                        Text("开源组件", style = MaterialTheme.typography.labelLarge)
                        SupportingText("界面使用 AndroidX Jetpack Compose，在线播放使用 AndroidX Media3 ExoPlayer 和 OkHttp。这些组件采用 Apache License 2.0。")
                    }
                }
            }
            Button(
                onClick = {
                    onSaveCookies(cookies + edits.mapValues { it.value.trim() })
                    onDismiss()
                },
                enabled = hasChanges,
                modifier = Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 12.dp),
            ) { Text("保存 Cookie") }
        }
    }
}

@Composable
private fun CookieField(platform: String, value: String, onChange: (String) -> Unit) {
    var visible by remember { mutableStateOf(false) }
    OutlinedTextField(
        value = value,
        onValueChange = onChange,
        modifier = Modifier.fillMaxWidth(),
        label = { Text(platform) },
        placeholder = { Text("粘贴 Cookie") },
        singleLine = true,
        shape = RoundedCornerShape(12.dp),
        visualTransformation = if (visible) VisualTransformation.None else PasswordVisualTransformation(),
        keyboardOptions = KeyboardOptions(
            keyboardType = KeyboardType.Password,
            imeAction = ImeAction.Done,
        ),
        trailingIcon = {
            Row {
                TextButton(onClick = { visible = !visible }) { Text(if (visible) "隐藏" else "显示") }
                if (value.isNotEmpty()) {
                    TextButton(onClick = { onChange("") }) { Text("清空") }
                }
            }
        },
    )
}

@Composable
internal fun SheetHeading(title: String, onDismiss: () -> Unit) {
    Row(
        Modifier.fillMaxWidth().padding(start = 20.dp, end = 8.dp, bottom = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.SpaceBetween,
    ) {
        Text(
            title, modifier = Modifier.weight(1f).semantics { heading() },
            style = MaterialTheme.typography.headlineSmall, fontWeight = FontWeight.SemiBold,
        )
        TextButton(onClick = onDismiss) { Text("关闭") }
    }
}

@Composable
private fun SectionHeading(title: String) {
    Text(
        title, modifier = Modifier.semantics { heading() }, style = MaterialTheme.typography.titleMedium,
        fontWeight = FontWeight.SemiBold,
    )
}

@Composable
private fun SupportingText(text: String) {
    Text(text, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
}

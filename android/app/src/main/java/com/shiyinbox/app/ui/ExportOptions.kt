package com.shiyinbox.app.ui

import android.content.ContentResolver
import android.content.Intent
import android.net.Uri
import android.provider.DocumentsContract
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.shiyinbox.app.R
import com.shiyinbox.app.model.AppConfig
import com.shiyinbox.app.model.AudioFormat

internal fun ContentResolver.persistFolder(uri: Uri): String {
    takePersistableUriPermission(uri, Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION)
    val id = DocumentsContract.getTreeDocumentId(uri)
    if (uri.authority == "com.android.externalstorage.documents" && id.startsWith("primary:")) {
        return id.substringAfter(':').ifBlank { "内部存储" }
    }
    val name = DocumentsContract.Document.COLUMN_DISPLAY_NAME
    val document = DocumentsContract.buildDocumentUriUsingTree(uri, id)
    val label = try {
        query(document, arrayOf(name), null, null, null)?.use { if (it.moveToFirst()) it.getString(0) else null }
    } catch (_: RuntimeException) { null }
    return label?.takeIf(String::isNotBlank) ?: id.substringAfter(':').ifBlank { id }
}

@Composable
internal fun ExportBar(
    folder: String, format: AudioFormat, group: Boolean, count: Int,
    enabled: Boolean, onOptions: () -> Unit, onExport: () -> Unit
) {
    Surface(color = MaterialTheme.colorScheme.surface, shadowElevation = 2.dp) {
        Row(Modifier.fillMaxWidth().padding(start = 8.dp, end = 12.dp, top = 6.dp, bottom = 6.dp),
            verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            Row(Modifier.weight(1f).clickable(role = Role.Button, onClickLabel = "打开导出设置", onClick = onOptions)
                .padding(8.dp), verticalAlignment = Alignment.CenterVertically) {
                Icon(painterResource(R.drawable.ic_folder), null, Modifier.size(20.dp), tint = MaterialTheme.colorScheme.primary)
                Column(Modifier.weight(1f).padding(start = 8.dp)) {
                    Text(folder, maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.titleSmall)
                    Text(format.label + if (group) " · 按合集存放" else " · 导出设置",
                        style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                        maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
                AppIcon(AppGlyph.ChevronDown, modifier = Modifier.size(16.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            Button(enabled = enabled && count > 0, onClick = onExport, contentPadding = PaddingValues(horizontal = 14.dp)) {
                Icon(painterResource(R.drawable.ic_download), null, Modifier.size(17.dp))
                Spacer(Modifier.width(5.dp))
                Text(if (count > 0) "下载选中 ($count)" else "下载选中")
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun ExportOptionsSheet(
    config: AppConfig, format: AudioFormat,
    onFormat: (AudioFormat) -> Unit, onGroup: (Boolean) -> Unit,
    onPick: () -> Unit, onDefault: () -> Unit, onDismiss: () -> Unit
) {
    ModalBottomSheet(onDismissRequest = onDismiss, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true),
        containerColor = MaterialTheme.colorScheme.surface) {
        Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(bottom = 18.dp)) {
            SheetHeading("导出设置", onDismiss)
            Column(Modifier.fillMaxWidth().padding(horizontal = 20.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text("保存目录", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold)
                Text(config.saveFolderLabel, color = MaterialTheme.colorScheme.onSurfaceVariant)
                Row(verticalAlignment = Alignment.CenterVertically) {
                    OutlinedButton(onClick = onPick) { Text("选择系统目录") }
                    if (config.saveFolderUri.isNotEmpty()) TextButton(onClick = onDefault) { Text("恢复默认目录") }
                }
                Row(Modifier.fillMaxWidth().toggleable(config.groupByCollection, role = Role.Switch, onValueChange = onGroup)
                    .padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text("按合集建子文件夹", Modifier.weight(1f))
                    Switch(checked = config.groupByCollection, onCheckedChange = null)
                }
                Text("音频格式", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold)
                Column(Modifier.fillMaxWidth().selectableGroup()) {
                    AudioFormat.entries.forEach { option ->
                        Row(Modifier.fillMaxWidth().selectable(selected = option == format, role = Role.RadioButton,
                            onClick = { onFormat(option) }).padding(vertical = 10.dp), verticalAlignment = Alignment.CenterVertically) {
                            RadioButton(selected = option == format, onClick = null)
                            Text(option.label, Modifier.padding(start = 12.dp))
                        }
                    }
                }
            }
        }
    }
}

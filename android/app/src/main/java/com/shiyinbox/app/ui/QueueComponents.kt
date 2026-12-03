package com.shiyinbox.app.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Checkbox
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.rotate
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.luminance
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.shiyinbox.app.model.Platform
import java.util.Locale
import kotlin.math.roundToLong
import kotlinx.coroutines.delay

internal fun LazyListScope.queueItems(
    tracks: List<UiTrack>,
    issues: List<UiIssue>,
    playingKey: String?,
    onSelectAll: () -> Unit,
    onInvert: () -> Unit,
    onClear: () -> Unit,
    onSelect: (String) -> Unit,
    onChapter: (String, Int) -> Unit,
    onRename: (String, String) -> Unit,
    onPreview: (UiTrack) -> Unit,
    onTrim: (UiTrack) -> Unit
) {
    item(key = "queue:header") {
        Column(Modifier.fillMaxWidth()) {
            Row(
                Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween
            ) {
                Text("解析队列", style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.Bold)
                if (tracks.isNotEmpty() || issues.isNotEmpty()) {
                    TextButton(onClick = onClear) {
                        AppIcon(AppGlyph.Trash, modifier = Modifier.size(16.dp))
                        Text("清空队列", Modifier.padding(start = 5.dp))
                    }
                }
            }
            if (tracks.isNotEmpty()) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        "已选 ${tracks.count { it.selected }} / ${tracks.size} 首",
                        Modifier.weight(1f),
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                    TextButton(onClick = onSelectAll) { Text("全选") }
                    TextButton(onClick = onInvert) { Text("反选") }
                }
            }
        }
    }
    if (tracks.isEmpty() && issues.isEmpty()) {
        item(key = "queue:empty") {
            QueueSurface {
                Row(
                    Modifier.fillMaxWidth().padding(18.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(14.dp)
                ) {
                    Box(
                        Modifier.size(42.dp).background(MaterialTheme.colorScheme.primaryContainer, CircleShape),
                        contentAlignment = Alignment.Center
                    ) {
                        AppIcon(AppGlyph.Music, tint = MaterialTheme.colorScheme.onPrimaryContainer)
                    }
                    Column(verticalArrangement = Arrangement.spacedBy(3.dp)) {
                        Text("队列为空", style = MaterialTheme.typography.titleSmall)
                        Text(
                            "解析链接后，音轨会出现在这里。",
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant
                        )
                    }
                }
            }
        }
    }
    val groups = tracks.groupBy { track ->
        track.collection.takeIf { it.isNotBlank() }?.let { track.platform to it }
    }
    groups.forEach { (collection, group) ->
        if (collection != null || groups.size > 1) {
            item(key = "queue:group:${collection?.first?.name.orEmpty()}:${collection?.second.orEmpty()}") {
                Row(
                    Modifier.fillMaxWidth().padding(vertical = 2.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(7.dp)
                ) {
                    AppIcon(AppGlyph.Folder, modifier = Modifier.size(16.dp), tint = MaterialTheme.colorScheme.primary)
                    Text(
                        collection?.second ?: "单条音轨",
                        Modifier.weight(1f),
                        fontWeight = FontWeight.SemiBold,
                        style = MaterialTheme.typography.labelLarge,
                        maxLines = 2,
                        overflow = TextOverflow.Ellipsis
                    )
                    Text("${group.size} 首", style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
            }
        }
        items(group, key = { "queue:track:${it.key}" }) { track ->
            TrackCard(
                track = track,
                playing = track.key == playingKey,
                onSelect = { onSelect(track.key) },
                onChapter = { onChapter(track.key, it) },
                onRename = { onRename(track.key, it) },
                onPreview = { onPreview(track) },
                onTrim = { onTrim(track) }
            )
        }
    }
    items(issues, key = { "queue:issue:${it.key}" }) { IssueCard(it) }
}

@Composable
private fun QueueSurface(content: @Composable () -> Unit) {
    Surface(
        modifier = Modifier.fillMaxWidth(),
        shape = MaterialTheme.shapes.medium,
        color = MaterialTheme.colorScheme.surface,
        border = BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant),
        content = content
    )
}

@Composable
private fun TrackCard(
    track: UiTrack,
    playing: Boolean,
    onSelect: () -> Unit,
    onChapter: (Int) -> Unit,
    onRename: (String) -> Unit,
    onPreview: () -> Unit,
    onTrim: () -> Unit
) {
    var expanded by rememberSaveable(track.key) { mutableStateOf(false) }
    var renaming by rememberSaveable(track.key) { mutableStateOf(false) }
    val colors = MaterialTheme.colorScheme
    QueueSurface {
        Column(Modifier.padding(horizontal = 14.dp, vertical = 6.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                PlatformBadge(track.platform)
                Text(
                    if (track.durationSeconds > 0.0) queueTime(track.durationSeconds) else "时长未知",
                    modifier = Modifier.weight(1f).padding(start = 9.dp),
                    style = MaterialTheme.typography.labelMedium,
                    color = colors.onSurfaceVariant
                )
                Checkbox(
                    checked = track.selected,
                    onCheckedChange = { onSelect() },
                    modifier = Modifier.semantics { contentDescription = "选择音轨，${track.title}" }
                )
            }
            Text(
                track.title,
                style = MaterialTheme.typography.titleMedium,
                fontWeight = FontWeight.SemiBold,
                maxLines = 3,
                overflow = TextOverflow.Ellipsis
            )
            if (track.author.isNotBlank()) {
                Text(
                    track.author, Modifier.padding(top = 2.dp), style = MaterialTheme.typography.bodySmall,
                    color = colors.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis
                )
            }
            Row(
                Modifier.fillMaxWidth().clickable(
                    role = Role.Button,
                    onClickLabel = "修改导出文件名",
                    onClick = { renaming = true }
                ).heightIn(min = 48.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp)
            ) {
                AppIcon(AppGlyph.Pencil, modifier = Modifier.size(15.dp), tint = colors.primary)
                Text(
                    "文件名 · ${track.exportName}",
                    style = MaterialTheme.typography.bodySmall,
                    color = colors.onSurfaceVariant,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis
                )
            }
            HorizontalDivider(color = colors.outlineVariant)
            Row(verticalAlignment = Alignment.CenterVertically) {
                TrackAction(if (playing) AppGlyph.Pause else AppGlyph.Play, if (playing) "暂停" else "试听", onPreview)
                TrackAction(AppGlyph.Scissors, "裁剪", onTrim)
                if (track.clip.startSeconds > 0.0 || track.clip.endSeconds != null) {
                    Text(
                        "${queueTime(track.clip.startSeconds, precise = true)} – ${track.clip.endSeconds?.let { queueTime(it, precise = true) } ?: "结尾"}",
                        modifier = Modifier.weight(1f).padding(start = 4.dp),
                        style = MaterialTheme.typography.labelSmall,
                        color = colors.primary
                    )
                }
            }
            if (track.chapters.isNotEmpty()) {
                HorizontalDivider(color = colors.outlineVariant)
                Row(
                    Modifier.fillMaxWidth().clickable(
                        role = Role.Button,
                        onClickLabel = if (expanded) "收起章节" else "展开章节",
                        onClick = { expanded = !expanded }
                    ).heightIn(min = 48.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(6.dp)
                ) {
                    Text("按章节拆分", style = MaterialTheme.typography.labelLarge)
                    Text(
                        if (!track.selected || track.selectedChapters.isEmpty()) "${track.chapters.size} 章" else "已选 ${track.selectedChapters.size} / ${track.chapters.size} 章",
                        Modifier.weight(1f),
                        style = MaterialTheme.typography.labelMedium,
                        color = colors.onSurfaceVariant
                    )
                    AppIcon(AppGlyph.ChevronDown, modifier = Modifier.size(18.dp).rotate(if (expanded) 180f else 0f))
                }
                if (expanded) {
                    TrackChapters(track, onChapter)
                }
            }
        }
    }
    if (renaming) {
        RenameDialog(
            initial = track.exportName,
            onDismiss = { renaming = false },
            onSave = { newName ->
                onRename(newName)
                renaming = false
            }
        )
    }
}

@Composable
private fun TrackAction(glyph: AppGlyph, label: String, action: () -> Unit) {
    TextButton(onClick = action, contentPadding = PaddingValues(horizontal = 8.dp)) {
        AppIcon(glyph, modifier = Modifier.size(16.dp))
        Text(label, Modifier.padding(start = 5.dp))
    }
}

@Composable
private fun TrackChapters(track: UiTrack, onChapter: (Int) -> Unit) {
    val colors = MaterialTheme.colorScheme
    Column(
        Modifier.fillMaxWidth().padding(bottom = 8.dp)
            .background(colors.surfaceVariant.copy(alpha = 0.55f), MaterialTheme.shapes.small)
            .padding(horizontal = 10.dp, vertical = 3.dp)
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(
                if (track.selectedChapters.isEmpty() && track.selected) "当前导出整首" else "每个选中章节单独导出",
                modifier = Modifier.weight(1f), color = colors.onSurfaceVariant,
                style = MaterialTheme.typography.bodySmall
            )
            TextButton(onClick = { onChapter(-1) }, enabled = !track.selected || track.selectedChapters.isNotEmpty()) {
                Text("选整轨")
            }
        }
        track.chapters.forEachIndexed { index, chapter ->
            val inRange = chapter.bounds(track.clip) != null
            val selected = track.selected && index in track.selectedChapters
            Row(
                Modifier.fillMaxWidth().toggleable(
                    value = selected, enabled = inRange, role = Role.Checkbox, onValueChange = { onChapter(index) }
                ).heightIn(min = 48.dp).padding(vertical = 4.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(10.dp)
            ) {
                Checkbox(checked = selected, onCheckedChange = null, enabled = inRange)
                Column {
                    Text(
                        chapter.title.ifBlank { "章节 ${index + 1}" },
                        style = MaterialTheme.typography.bodyMedium,
                        color = if (inRange) colors.onSurface else colors.onSurfaceVariant,
                        maxLines = 2, overflow = TextOverflow.Ellipsis
                    )
                    Text(
                        "${queueTime(chapter.startSeconds)} – ${chapter.endSeconds?.let { queueTime(it) } ?: "结尾"}" +
                            if (inRange) "" else " · 在裁剪范围外",
                        style = MaterialTheme.typography.labelSmall, color = colors.onSurfaceVariant
                    )
                }
            }
        }
    }
}

@Composable
private fun RenameDialog(initial: String, onDismiss: () -> Unit, onSave: (String) -> Unit) {
    var value by rememberSaveable(initial) { mutableStateOf(initial) }
    val save = { if (value.isNotBlank()) onSave(value.trim()) }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("修改导出文件名") },
        text = {
            OutlinedTextField(
                value = value, onValueChange = { value = it }, label = { Text("文件名") },
                modifier = Modifier.fillMaxWidth(), singleLine = true,
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Done),
                keyboardActions = KeyboardActions(onDone = { save() })
            )
        },
        confirmButton = { TextButton(onClick = save, enabled = value.isNotBlank()) { Text("保存") } },
        dismissButton = { TextButton(onClick = onDismiss) { Text("取消") } }
    )
}

@Composable
private fun PlatformBadge(platform: Platform) {
    val dark = MaterialTheme.colorScheme.surface.luminance() < 0.4f
    val (background, foreground, accent) = when (platform) {
        Platform.BILIBILI -> if (dark) Triple(Color(0xFF482936), Color(0xFFFFC5D9), Color(0xFF8AD6ED))
            else Triple(Color(0xFFFFE5EF), Color(0xFF84274B), Color(0xFF2384A0))
        Platform.DOUYIN -> Triple(Color(0xFF17272A), Color(0xFFE7FEFA), Color(0xFF73E5DA))
        Platform.XIAOHONGSHU -> if (dark) Triple(Color(0xFF512C2C), Color(0xFFFFCEC2), Color(0xFFFF8B7F))
            else Triple(Color(0xFFFFE7DF), Color(0xFF903B31), Color(0xFFCD5748))
    }
    Row(
        Modifier.background(background, RoundedCornerShape(6.dp)).padding(horizontal = 8.dp, vertical = 3.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(5.dp)
    ) {
        Box(Modifier.size(5.dp).background(accent, CircleShape))
        Text(platform.label, color = foreground, style = MaterialTheme.typography.labelMedium, fontWeight = FontWeight.SemiBold)
    }
}

@Composable
private fun IssueCard(issue: UiIssue) {
    var expanded by rememberSaveable(issue.key) { mutableStateOf(false) }
    var copied by remember(issue) { mutableStateOf(false) }
    val clipboard = LocalClipboardManager.current
    val colors = MaterialTheme.colorScheme
    LaunchedEffect(copied) {
        if (copied) {
            delay(1800)
            copied = false
        }
    }
    QueueSurface {
        Column(Modifier.padding(horizontal = 16.dp, vertical = 12.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                AppIcon(AppGlyph.Alert, modifier = Modifier.size(17.dp), tint = colors.error)
                Text("解析失败", style = MaterialTheme.typography.labelLarge, color = colors.error)
            }
            Text(issue.message, Modifier.padding(top = 6.dp), style = MaterialTheme.typography.bodyMedium)
            if (issue.source.isNotBlank()) {
                Text(
                    issue.source, Modifier.padding(top = 3.dp), color = colors.onSurfaceVariant,
                    style = MaterialTheme.typography.bodySmall, maxLines = 2, overflow = TextOverflow.Ellipsis
                )
            }
            Row(verticalAlignment = Alignment.CenterVertically) {
                TextButton(onClick = { expanded = !expanded }) {
                    AppIcon(AppGlyph.ChevronDown, modifier = Modifier.size(16.dp).rotate(if (expanded) 180f else 0f))
                    Text(if (expanded) "收起详情" else "展开详情", Modifier.padding(start = 4.dp))
                }
                TrackAction(AppGlyph.Copy, if (copied) "已复制" else "复制错误") {
                    val report = listOf(issue.source, issue.message, issue.detail).filter { it.isNotBlank() }.joinToString("\n")
                    clipboard.setText(AnnotatedString(report))
                    copied = true
                }
            }
            if (expanded) {
                Surface(modifier = Modifier.fillMaxWidth(), shape = MaterialTheme.shapes.small, color = colors.surfaceVariant) {
                    SelectionContainer {
                        Text(
                            issue.detail.ifBlank { "没有额外诊断日志。" },
                            Modifier.padding(12.dp), style = MaterialTheme.typography.bodySmall,
                            fontFamily = FontFamily.Monospace, color = colors.onSurfaceVariant
                        )
                    }
                }
            }
        }
    }
}

private fun queueTime(seconds: Double, precise: Boolean = false): String {
    if (!seconds.isFinite() || seconds < 0) return "—"
    val millis = (seconds * 1000).roundToLong()
    val whole = millis / 1000
    val clock = if (whole >= 3600) {
        String.format(Locale.ROOT, "%d:%02d:%02d", whole / 3600, whole / 60 % 60, whole % 60)
    } else {
        String.format(Locale.ROOT, "%d:%02d", whole / 60, whole % 60)
    }
    return if (precise && millis % 1000 != 0L) {
        clock + "." + (millis % 1000).toString().padStart(3, '0').trimEnd('0')
    } else clock
}

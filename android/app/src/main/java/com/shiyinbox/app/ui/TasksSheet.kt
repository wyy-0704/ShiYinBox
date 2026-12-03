package com.shiyinbox.app.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Surface
import androidx.compose.material3.Tab
import androidx.compose.material3.TabRow
import androidx.compose.material3.Text
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.shiyinbox.app.R
import kotlin.math.roundToInt

@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun TasksSheet(tasks: List<UiTask>, history: List<UiTask>, onDismiss: () -> Unit) {
    var showHistory by rememberSaveable { mutableStateOf(false) }
    val displayed = if (showHistory) history else tasks
    ModalBottomSheet(
        onDismissRequest = onDismiss,
        sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true),
        containerColor = MaterialTheme.colorScheme.surface,
    ) {
        Column(Modifier.fillMaxWidth().fillMaxHeight(.8f)) {
            SheetHeading("下载任务与历史", onDismiss)
            TabRow(
                selectedTabIndex = if (showHistory) 1 else 0,
                containerColor = MaterialTheme.colorScheme.surface,
                contentColor = MaterialTheme.colorScheme.primary,
            ) {
                Tab(selected = !showHistory, onClick = { showHistory = false }, text = {
                    Text("当前任务 · ${tasks.size}")
                })
                Tab(selected = showHistory, onClick = { showHistory = true }, text = {
                    Text("历史记录 · ${history.size}")
                })
            }
            if (displayed.isEmpty()) {
                TasksEmpty(showHistory)
            } else {
                key(showHistory) {
                    LazyColumn(
                        contentPadding = PaddingValues(16.dp),
                        verticalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        items(displayed, key = { it.key }) { task -> DownloadTaskCard(task) }
                    }
                }
            }
        }
    }
}

@Composable
private fun TasksEmpty(history: Boolean) {
    Box(Modifier.fillMaxSize().padding(24.dp), contentAlignment = Alignment.Center) {
        Column(
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Surface(
                shape = RoundedCornerShape(16.dp),
                color = MaterialTheme.colorScheme.primaryContainer,
                contentColor = MaterialTheme.colorScheme.onPrimaryContainer,
            ) {
                Icon(
                    painterResource(if (history) R.drawable.ic_folder else R.drawable.ic_tasks),
                    contentDescription = null, modifier = Modifier.padding(14.dp).size(24.dp),
                )
            }
            Text(if (history) "暂无历史记录" else "暂无下载任务", style = MaterialTheme.typography.titleMedium)
            Text(
                if (history) "完成导出后，可在这里查看保存位置。" else "在解析队列选中音轨后，点「下载选中」。",
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
}

@Suppress("DEPRECATION")
@Composable
private fun DownloadTaskCard(task: UiTask) {
    val colors = MaterialTheme.colorScheme
    val failed = task.status == "失败"
    val finished = task.status == "已完成"
    val active = task.status == "下载中" || task.status == "处理中"
    val progress = task.progress?.takeIf { it.isFinite() }?.coerceIn(0f, 1f)
    val badgeColor = when {
        failed -> colors.errorContainer
        finished -> colors.primaryContainer
        else -> colors.secondaryContainer
    }
    val badgeText = when {
        failed -> colors.onErrorContainer
        finished -> colors.onPrimaryContainer
        else -> colors.onSecondaryContainer
    }
    Surface(
        modifier = Modifier.fillMaxWidth(),
        color = colors.surfaceVariant.copy(alpha = 0.48f),
        shape = RoundedCornerShape(16.dp),
    ) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Row(horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(
                    task.title, Modifier.weight(1f), style = MaterialTheme.typography.titleSmall,
                    fontWeight = FontWeight.SemiBold,
                )
                Surface(shape = RoundedCornerShape(8.dp), color = badgeColor, contentColor = badgeText) {
                    Text(
                        task.status, Modifier.padding(horizontal = 8.dp, vertical = 4.dp),
                        style = MaterialTheme.typography.labelSmall,
                    )
                }
            }
            if (!failed && !finished) {
                if (progress != null) {
                    Row(
                        horizontalArrangement = Arrangement.spacedBy(12.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        LinearProgressIndicator(progress = progress, modifier = Modifier.weight(1f))
                        Text("${(progress * 100).roundToInt()}%", style = MaterialTheme.typography.labelMedium)
                    }
                } else if (active) {
                    LinearProgressIndicator(Modifier.fillMaxWidth())
                }
            }
            if (failed || !task.error.isNullOrBlank()) {
                SelectionContainer {
                    Text(
                        task.error?.takeIf { it.isNotBlank() } ?: "未提供具体失败原因。",
                        style = MaterialTheme.typography.bodySmall, color = colors.error,
                    )
                }
            }
            task.location?.takeIf { it.isNotBlank() }?.let { location ->
                SelectionContainer {
                    Text(location, style = MaterialTheme.typography.bodySmall, color = colors.onSurfaceVariant)
                }
            }
        }
    }
}

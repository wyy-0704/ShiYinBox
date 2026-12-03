package com.shiyinbox.app.ui

import android.Manifest
import android.content.ClipboardManager
import android.content.Context
import android.net.Uri
import android.widget.Toast
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.consumeWindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.material3.Button
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarDuration
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.shiyinbox.app.R
import com.shiyinbox.app.model.AppConfig
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.flow.collect

private enum class Panel { Export, Settings, Tasks }

@Composable
internal fun HomeScreen(model: MainViewModel, config: AppConfig, dark: Boolean) {
    val context = LocalContext.current
    val focus = LocalFocusManager.current
    val player = rememberPreviewPlayer()
    val listState = rememberLazyListState()
    val snackbar = remember { SnackbarHostState() }
    var panel by rememberSaveable { mutableStateOf<Panel?>(null) }
    var trimKey by rememberSaveable { mutableStateOf<String?>(null) }
    var lastShare by rememberSaveable { mutableStateOf(0) }
    val exportCount = remember(model.tracks) { model.tracks.sumOf { it.exportCount } }
    val selectFolder = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocumentTree()) { uri ->
        if (uri != null) model.setFolder(uri)
    }
    val requestPermission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission(),
        model::finishStoragePermission)
    LaunchedEffect(model) {
        model.messages.collectLatest {
            if (panel == null) snackbar.showSnackbar(it, duration = SnackbarDuration.Short)
            else Toast.makeText(context, it, Toast.LENGTH_SHORT).show()
        }
    }
    LaunchedEffect(model, requestPermission) {
        model.exportEvents.collect { event ->
            when (event) {
                ExportEvent.ShowTasks -> panel = Panel.Tasks
                ExportEvent.ChooseFolder -> panel = Panel.Export
                ExportEvent.RequestStoragePermission -> requestPermission.launch(Manifest.permission.WRITE_EXTERNAL_STORAGE)
            }
        }
    }
    LaunchedEffect(model.shareSequence) {
        if (lastShare != model.shareSequence) {
            lastShare = model.shareSequence
            panel = null
            trimKey = null
            focus.clearFocus()
            listState.scrollToItem(0)
        }
    }
    fun openPanel(next: Panel) {
        focus.clearFocus()
        panel = next
    }
    Scaffold(
        modifier = Modifier.fillMaxSize().background(MaterialTheme.colorScheme.background)
            .windowInsetsPadding(WindowInsets.safeDrawing),
        containerColor = MaterialTheme.colorScheme.background,
        contentWindowInsets = WindowInsets(0, 0, 0, 0),
        topBar = { HomeHeader({ openPanel(Panel.Tasks) }, { openPanel(Panel.Settings) }) },
        snackbarHost = { SnackbarHost(snackbar) },
        bottomBar = {
            Column {
                MiniPlayerBar(player = player, onTrim = { focus.clearFocus(); trimKey = it.key })
                ExportBar(config.saveFolderLabel, model.format, config.groupByCollection, exportCount,
                    enabled = !model.enqueueing, onOptions = { openPanel(Panel.Export) }, onExport = {
                        focus.clearFocus()
                        model.export()
                    })
            }
        }
    ) { insets ->
        LazyColumn(
            state = listState,
            modifier = Modifier.fillMaxSize().padding(insets).consumeWindowInsets(insets),
            contentPadding = PaddingValues(start = 16.dp, end = 16.dp, top = 8.dp, bottom = 20.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp)
        ) {
            item(key = "share-input") {
                ShareInput(input = model.input, pending = model.pendingCount,
                    onChange = { model.input = it },
                    onPaste = {
                        val manager = context.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
                        val clip = try { manager.primaryClip } catch (_: SecurityException) { null }
                        val text = clip?.let { data ->
                            (0 until data.itemCount).mapNotNull { index ->
                                data.getItemAt(index).let { it.text?.toString() ?: it.uri?.toString() }
                            }.joinToString("\n")
                        }
                        if (text.isNullOrBlank()) model.notifyUser("剪贴板中没有分享文本")
                        else { focus.clearFocus(); model.parse(text) }
                    },
                    onParse = { focus.clearFocus(); model.parse() })
            }
            queueItems(
                tracks = model.tracks, issues = model.issues, playingKey = player.playingKey,
                onSelectAll = model::selectAll, onInvert = model::invertSelection,
                onClear = { player.clear(); model.clearQueue() },
                onSelect = model::toggleTrack, onChapter = model::toggleChapter, onRename = model::rename,
                onPreview = player::toggle, onTrim = { focus.clearFocus(); trimKey = it.key }
            )
        }
    }
    when (panel) {
        Panel.Tasks -> {
            val tasks by model.tasks.collectAsState()
            val history by model.history.collectAsState()
            TasksSheet(remember(tasks) { tasks.map { it.toUiTask() } },
                remember(history) { history.map { it.toUiTask() } }) { panel = null }
        }
        Panel.Settings -> SettingsSheet(config.cookiesByPlatform(), dark, model::saveCookies,
            onDarkTheme = { value -> model.saveConfig { it.copy(darkTheme = value) } }, onDismiss = { panel = null })
        Panel.Export -> ExportOptionsSheet(config, model.format,
            onFormat = { model.format = it },
            onGroup = { enabled -> model.saveConfig { it.copy(groupByCollection = enabled) } },
            onPick = {
                try {
                    selectFolder.launch(config.saveFolderUri.takeIf(String::isNotEmpty)?.let(Uri::parse))
                } catch (_: android.content.ActivityNotFoundException) {
                    model.notifyUser("此设备未提供系统目录选择器")
                }
            },
            onDefault = { model.saveConfig { it.copy(saveFolderUri = "", saveFolderLabel = AppConfig().saveFolderLabel) } },
            onDismiss = { panel = null })
        null -> Unit
    }
    model.tracks.firstOrNull { it.key == trimKey }?.let { track ->
        TrimDialog(track, track.clip, player, onDismiss = { trimKey = null }, onApply = { range ->
            model.trim(track.key, range)
            trimKey = null
        })
    }
}

@Composable
private fun HomeHeader(onTasks: () -> Unit, onSettings: () -> Unit) {
    Row(Modifier.fillMaxWidth().padding(start = 16.dp, end = 8.dp, top = 6.dp, bottom = 4.dp),
        verticalAlignment = Alignment.CenterVertically) {
        Box(Modifier.size(36.dp).background(MaterialTheme.colorScheme.primary, MaterialTheme.shapes.small),
            contentAlignment = Alignment.Center) {
            Icon(painterResource(R.drawable.ic_waveform), null, Modifier.size(24.dp), tint = MaterialTheme.colorScheme.onPrimary)
        }
        Text("拾音盒", Modifier.weight(1f).padding(start = 10.dp), style = MaterialTheme.typography.titleLarge,
            fontWeight = FontWeight.Bold)
        IconButton(onClick = onTasks) { Icon(painterResource(R.drawable.ic_tasks), "下载任务与历史") }
        IconButton(onClick = onSettings) { Icon(painterResource(R.drawable.ic_settings), "设置") }
    }
}

@Composable
private fun ShareInput(input: String, pending: Int, onChange: (String) -> Unit, onPaste: () -> Unit, onParse: () -> Unit) {
    Surface(shape = MaterialTheme.shapes.large, color = MaterialTheme.colorScheme.surface) {
        Column(Modifier.fillMaxWidth().padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(painterResource(R.drawable.ic_link), null, Modifier.size(18.dp), tint = MaterialTheme.colorScheme.primary)
                Text("分享链接", Modifier.weight(1f).padding(start = 7.dp), style = MaterialTheme.typography.titleMedium,
                    fontWeight = FontWeight.Bold)
                TextButton(onClick = { onChange("") }, enabled = input.isNotEmpty()) { Text("清空") }
            }
            OutlinedTextField(value = input, onValueChange = onChange,
                modifier = Modifier.fillMaxWidth().semantics { contentDescription = "分享口令或多行链接" },
                minLines = 3, maxLines = 6,
                placeholder = { Text("粘贴哔哩哔哩、抖音或小红书的分享口令，可输入多条链接。") },
                shape = MaterialTheme.shapes.medium)
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                FilledTonalButton(onClick = onPaste, modifier = Modifier.weight(1f), contentPadding = PaddingValues(horizontal = 4.dp)) {
                    Icon(painterResource(R.drawable.ic_clipboard), null, Modifier.size(16.dp))
                    Spacer(Modifier.width(5.dp))
                    Text("粘贴并解析")
                }
                Button(onClick = onParse, enabled = input.isNotBlank(), modifier = Modifier.weight(1f),
                    contentPadding = PaddingValues(horizontal = 4.dp)) { Text("开始解析") }
            }
            if (pending > 0) {
                Text("正在解析 $pending 个链接…", style = MaterialTheme.typography.labelMedium,
                    maxLines = 1, overflow = TextOverflow.Ellipsis, color = MaterialTheme.colorScheme.primary)
                LinearProgressIndicator(Modifier.fillMaxWidth())
            }
        }
    }
}

package com.shiyinbox.app.ui

import android.Manifest
import android.app.Application
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.shiyinbox.app.data.ConfigRepository
import com.shiyinbox.app.data.MediaDownloadManager
import com.shiyinbox.app.model.AppConfig
import com.shiyinbox.app.model.AudioFormat
import com.shiyinbox.app.model.DownloadRequest
import com.shiyinbox.app.model.ParseResult
import com.shiyinbox.app.parser.ParserRegistry
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext

internal enum class ExportEvent { RequestStoragePermission, ShowTasks, ChooseFolder }
private data class PendingExport(val requests: List<DownloadRequest>, val config: AppConfig)

internal class MainViewModel(application: Application) : AndroidViewModel(application) {
    private val repository = ConfigRepository(application)
    private val downloads = MediaDownloadManager(application)
    private val settingsLock = Mutex()
    val config = repository.configFlow.stateIn(viewModelScope, SharingStarted.Eagerly, AppConfig())
    val tasks = downloads.tasksFlow
    val history = downloads.historyFlow

    var input by mutableStateOf("")
    var tracks by mutableStateOf(emptyList<UiTrack>())
        private set
    var issues by mutableStateOf(emptyList<UiIssue>())
        private set
    var pendingCount by mutableStateOf(0)
        private set
    var format by mutableStateOf(AudioFormat.MP3)
    var shareSequence by mutableStateOf(0)
        private set
    var enqueueing by mutableStateOf(false)
        private set
    private val jobs = mutableMapOf<String, Job>()
    private var launchHandled = false
    private val notifications = Channel<String>(Channel.BUFFERED)
    val messages = notifications.receiveAsFlow()
    private val exportActions = Channel<ExportEvent>(Channel.BUFFERED)
    val exportEvents = exportActions.receiveAsFlow()
    private var pendingExport: PendingExport? = null

    fun notifyUser(text: String) { notifications.trySend(text) }

    fun receiveShare(text: String?, newIntent: Boolean) {
        if (!newIntent && launchHandled) return
        launchHandled = true
        if (!text.isNullOrBlank()) {
            shareSequence++
            parse(text)
        }
    }

    fun parse(raw: String = input) {
        input = raw
        val urls = ParserRegistry.extractUrls(raw).distinct()
        if (urls.isEmpty()) {
            if (raw.isNotBlank()) {
                issues = issues.filterNot { it.key == "input" } +
                    UiIssue("input", "", "未识别到支持的分享链接", "[提取链接] 已读取分享文本\n[平台识别] 未找到哔哩哔哩、抖音、小红书链接或 BV 号")
            }
            notifyUser("未找到可解析的链接，请粘贴分享口令或 BV 号")
            return
        }
        val fresh = urls.filterNot(jobs::containsKey)
        if (fresh.isEmpty()) {
            notifyUser("这些链接正在解析")
            return
        }
        val job = viewModelScope.launch(start = CoroutineStart.LAZY) {
            try {
                val cookies = settingsLock.withLock { repository.configFlow.first().cookiesByPlatform() }
                val result = withContext(Dispatchers.IO) {
                    ParserRegistry.parseText(if (fresh.size == urls.size) raw else fresh.joinToString("\n"), cookies)
                }
                merge(fresh, result)
                val feedback = buildList {
                    if (result.items.isNotEmpty()) add("解析到 ${result.items.size} 首")
                    if (result.errors.isNotEmpty()) add("${result.errors.size} 个链接解析失败")
                }
                notifyUser(feedback.joinToString("，").ifEmpty { "未找到可导出的音轨" })
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                val failures = fresh.map { url ->
                    UiIssue(url, url, "解析未完成，请重试", "已识别分享链接\n解析中断 · ${e.javaClass.simpleName}")
                }
                issues = issues.filterNot { it.source in fresh } + failures
                notifyUser("解析中断，可在队列中查看详情")
            } finally {
                val owner = coroutineContext[Job]
                fresh.forEach { if (jobs[it] === owner) jobs.remove(it) }
                pendingCount = jobs.size
            }
        }
        fresh.forEach { jobs[it] = job }
        pendingCount = jobs.size
        job.start()
    }

    private fun merge(sources: List<String>, result: ParseResult) {
        val byKey = tracks.associateByTo(linkedMapOf()) { it.key }
        result.items.forEach { item ->
            val key = "${item.platform.id}/${item.id}"
            byKey[key] = byKey[key]?.refreshed(item) ?: UiTrack(item)
        }
        tracks = byKey.values.toList()
        val failures = result.errors.mapIndexed { index, error ->
            val source = error.url.ifBlank { sources.first() }
            UiIssue("$source#$index", source, error.message, error.detail.ifBlank { error.message })
        }
        val touched = (sources + result.items.map { it.sourceUrl } + failures.map { it.source }).toSet()
        issues = issues.filterNot { it.key == "input" || it.source in touched } + failures
    }

    fun clearQueue() {
        jobs.values.toSet().forEach { it.cancel() }
        jobs.clear()
        pendingCount = 0
        tracks = emptyList()
        issues = emptyList()
    }

    private fun edit(key: String, change: (UiTrack) -> UiTrack) {
        tracks = tracks.map { if (it.key == key) change(it) else it }
    }

    fun selectAll() { tracks = tracks.map { it.copy(selected = true) } }
    fun invertSelection() { tracks = tracks.map { it.copy(selected = !it.selected) } }
    fun toggleTrack(key: String) = edit(key) { it.copy(selected = !it.selected) }
    fun toggleChapter(key: String, index: Int) = edit(key) { it.toggleChapter(index) }
    fun rename(key: String, name: String) = edit(key) { it.copy(exportName = name.trim().ifBlank { it.title }) }
    fun trim(key: String, range: ClipRange) = edit(key) { it.withClip(range) }

    fun saveConfig(change: (AppConfig) -> AppConfig) {
        viewModelScope.launch {
            try {
                settingsLock.withLock { repository.updateConfig(change) }
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                notifyUser("设置保存失败，请重试")
            }
        }
    }

    fun saveCookies(values: Map<String, String>) = saveConfig {
        it.copy(bilibiliCookie = values["bilibili"].orEmpty().trim(),
            douyinCookie = values["douyin"].orEmpty().trim(),
            xiaohongshuCookie = values["xiaohongshu"].orEmpty().trim())
    }

    fun setFolder(uri: Uri) {
        viewModelScope.launch {
            try {
                settingsLock.withLock {
                    val resolver = getApplication<Application>().contentResolver
                    val label = withContext(Dispatchers.IO) { resolver.persistFolder(uri) }
                    repository.updateConfig { it.copy(saveFolderUri = uri.toString(), saveFolderLabel = label) }
                }
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                notifyUser("无法保存此目录的写入授权，请重新选择")
            }
        }
    }

    fun export() {
        if (enqueueing) return
        val selection = tracks.filter { it.selected }
        if (selection.isEmpty()) return
        val audioFormat = format
        enqueueing = true
        viewModelScope.launch {
            try {
                val settings = settingsLock.withLock { repository.configFlow.first() }
                val requests = selection.flatMap { it.requests(audioFormat, settings.groupByCollection) }
                val app = getApplication<Application>()
                val needsPermission = Build.VERSION.SDK_INT <= Build.VERSION_CODES.P &&
                    settings.saveFolderUri.isBlank() &&
                    app.checkSelfPermission(Manifest.permission.WRITE_EXTERNAL_STORAGE) != PackageManager.PERMISSION_GRANTED
                if (needsPermission) {
                    pendingExport = PendingExport(requests, settings)
                    exportActions.send(ExportEvent.RequestStoragePermission)
                } else submit(requests, settings)
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                notifyUser("加入下载队列失败，请重试")
            } finally {
                enqueueing = pendingExport != null
            }
        }
    }

    fun finishStoragePermission(granted: Boolean) {
        val pending = pendingExport ?: return
        pendingExport = null
        enqueueing = false
        if (granted) submit(pending.requests, pending.config)
        else {
            exportActions.trySend(ExportEvent.ChooseFolder)
            notifyUser("写入系统音乐目录需要存储权限，也可以选择自定义目录")
        }
    }

    private fun submit(requests: List<DownloadRequest>, settings: AppConfig) {
        if (requests.isEmpty()) return
        try {
            downloads.enqueue(requests, settings)
            exportActions.trySend(ExportEvent.ShowTasks)
        } catch (_: Exception) {
            notifyUser("加入下载队列失败，请重试")
        }
    }
}

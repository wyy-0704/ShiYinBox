package com.shiyinbox.app.data

import android.content.ContentValues
import android.content.Context
import android.database.SQLException
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import android.util.Log
import com.shiyinbox.app.model.AppConfig
import com.shiyinbox.app.model.AudioFormat
import com.shiyinbox.app.model.DownloadRequest
import com.shiyinbox.app.model.DownloadTaskState
import com.shiyinbox.app.model.TaskStatus
import com.shiyinbox.app.parser.ParserRegistry
import java.io.IOException
import java.util.UUID
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

class MediaDownloadManager(context: Context) {
    private val queue = synchronized(Companion) {
        sharedQueue ?: DownloadQueue(context.applicationContext).also { sharedQueue = it }
    }

    val tasksFlow: StateFlow<List<DownloadTaskState>> = queue.tasks.asStateFlow()
    val historyFlow: StateFlow<List<DownloadTaskState>> = queue.history.asStateFlow()

    fun enqueue(requests: List<DownloadRequest>, config: AppConfig) = queue.enqueue(requests, config)

    private companion object {
        var sharedQueue: DownloadQueue? = null
    }
}

private data class QueuedDownload(
    val initial: DownloadTaskState,
    val request: DownloadRequest,
    val config: AppConfig
)

private class DownloadQueue(context: Context) {
    val tasks = MutableStateFlow<List<DownloadTaskState>>(emptyList())
    val history = MutableStateFlow<List<DownloadTaskState>>(emptyList())
    private val historyStore = DownloadHistory(context)
    private val historyLock = Mutex()
    private val processor = AudioProcessor(context)
    private val channel = Channel<QueuedDownload>(Channel.UNLIMITED)
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    init {
        scope.launch {
            historyLock.withLock {
                try {
                    history.value = historyStore.readAll()
                } catch (e: SQLException) {
                    Log.e("MediaDownloadManager", "无法读取下载历史", e)
                }
            }
        }
        repeat(2) {
            scope.launch { for (job in channel) runDownload(job) }
        }
    }

    @Synchronized
    fun enqueue(requests: List<DownloadRequest>, config: AppConfig) {
        if (requests.isEmpty()) return
        val jobs = requests.map { request ->
            val track = request.track
            val title = request.exportTitle.ifBlank { track.title.ifBlank { track.id } }
            val folder = request.subfolder.ifBlank { if (config.groupByCollection) track.groupTitle else "" }
            val initial = DownloadTaskState(
                taskId = UUID.randomUUID().toString(),
                title = title,
                author = track.author,
                format = request.format,
                status = TaskStatus.QUEUED,
                progress = 0
            )
            QueuedDownload(initial, request.copy(exportTitle = title, subfolder = folder), config)
        }
        tasks.update { it + jobs.map(QueuedDownload::initial) }
        jobs.forEach { channel.trySend(it).getOrThrow() }
    }

    private fun updateTask(id: String, transform: (DownloadTaskState) -> DownloadTaskState) {
        tasks.update { items -> items.map { if (it.taskId == id) transform(it) else it } }
    }

    private suspend fun runDownload(job: QueuedDownload) {
        val (initial, request, config) = job
        val report: (TaskStatus, Int) -> Unit = { status, progress ->
            updateTask(initial.taskId) { it.copy(status = status, progress = progress.coerceIn(0, 99)) }
        }
        try {
            report(TaskStatus.DOWNLOADING, 0)
            val output = try {
                processor.process(request, config, report)
            } catch (expired: AudioProcessor.StreamExpiredException) {
                val original = request.track
                val result = ParserRegistry.parseSingle(original.sourceUrl, config.cookiesByPlatform())
                val refreshed = result.items.firstOrNull { it.platform == original.platform && it.id == original.id }
                    ?: throw IOException(result.errors.firstOrNull()?.message ?: "刷新直链时未找到原音轨", expired)
                report(TaskStatus.DOWNLOADING, 0)
                processor.process(request.copy(track = refreshed), config, report)
            }
            var done = initial.copy(status = TaskStatus.DONE, progress = 100, outputPath = output)
            try {
                historyLock.withLock {
                    historyStore.insert(done)
                    history.value = listOf(done) + history.value
                }
            } catch (e: SQLException) {
                done = done.copy(error = "音频已保存，写入下载历史失败：${e.localizedMessage}")
            }
            updateTask(initial.taskId) { done }
        } catch (e: Exception) {
            currentCoroutineContext().ensureActive()
            updateTask(initial.taskId) { it.copy(status = TaskStatus.ERROR, error = e.localizedMessage ?: "下载失败") }
        }
    }
}

/** Only completed exports are stored. rowid keeps completion order across process restarts. */
private class DownloadHistory(context: Context) : SQLiteOpenHelper(context, "download_history.db", null, 1) {
    override fun onCreate(db: SQLiteDatabase) {
        db.execSQL(
            """CREATE TABLE downloads (
                task_id TEXT PRIMARY KEY NOT NULL,
                title TEXT NOT NULL,
                author TEXT NOT NULL,
                format TEXT NOT NULL,
                output_path TEXT NOT NULL
            )"""
        )
    }

    override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) {
        error("未支持的下载历史版本：$oldVersion → $newVersion")
    }

    fun insert(row: DownloadTaskState) {
        val values = ContentValues().apply {
            put("task_id", row.taskId)
            put("title", row.title)
            put("author", row.author)
            put("format", row.format.name)
            put("output_path", row.outputPath)
        }
        writableDatabase.insertOrThrow("downloads", null, values)
    }

    fun readAll(): List<DownloadTaskState> {
        val columns = arrayOf("task_id", "title", "author", "format", "output_path")
        return readableDatabase.query("downloads", columns, null, null, null, null, "rowid DESC").use { cursor ->
            buildList {
                while (cursor.moveToNext()) {
                    add(
                        DownloadTaskState(
                            taskId = cursor.getString(0),
                            title = cursor.getString(1),
                            author = cursor.getString(2),
                            format = AudioFormat.valueOf(cursor.getString(3)),
                            status = TaskStatus.DONE,
                            progress = 100,
                            outputPath = cursor.getString(4)
                        )
                    )
                }
            }
        }
    }
}

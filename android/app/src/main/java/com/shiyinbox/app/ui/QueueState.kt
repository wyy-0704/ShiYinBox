package com.shiyinbox.app.ui

import com.shiyinbox.app.model.AudioFormat
import com.shiyinbox.app.model.DownloadRequest
import com.shiyinbox.app.model.DownloadTaskState
import com.shiyinbox.app.model.TaskStatus
import com.shiyinbox.app.model.TrackItem

internal data class ClipRange(val startSeconds: Double = 0.0, val endSeconds: Double? = null)

internal data class UiChapter(val title: String, val startSeconds: Double, val endSeconds: Double?) {
    fun bounds(clip: ClipRange): ClipRange? {
        val start = maxOf(startSeconds, clip.startSeconds)
        val end = listOfNotNull(endSeconds, clip.endSeconds).minOrNull()
        return if (end == null || end > start) ClipRange(start, end) else null
    }
}

private fun TrackItem.validChapters(): List<UiChapter> {
    val duration = durationSec.takeIf { it.isFinite() && it > 0.0 }
    val sorted = chapters.filter {
        it.startSec.isFinite() && it.startSec >= 0 && (duration == null || it.startSec < duration)
    }.sortedBy { it.startSec }.distinctBy { it.startSec }
    return sorted.mapIndexed { index, chapter ->
        val end = listOfNotNull(
            chapter.endSec.takeIf { it.isFinite() && it > chapter.startSec },
            sorted.getOrNull(index + 1)?.startSec,
            duration
        ).minOrNull()
        UiChapter(chapter.title.ifBlank { "章节 ${index + 1}" }, chapter.startSec, end)
    }
}

internal data class UiTrack(
    val backing: TrackItem,
    val exportName: String = backing.title.ifBlank { "未命名音轨" },
    val chapters: List<UiChapter> = backing.validChapters(),
    val selected: Boolean = true,
    val selectedChapters: Set<Int> = emptySet(),
    val clip: ClipRange = ClipRange()
) {
    val key get() = "${backing.platform.id}/${backing.id}"
    val title get() = backing.title.ifBlank { "未命名音轨" }
    val platform get() = backing.platform
    val collection get() = backing.groupTitle
    val author get() = backing.author
    val mediaUrl get() = backing.streamUrl
    val headers get() = backing.headers
    val durationSeconds get() = backing.durationSec.takeIf { it.isFinite() && it > 0 } ?: 0.0
    val exportCount get() = if (!selected) 0 else selectedChapters.size.coerceAtLeast(1)

    fun withClip(range: ClipRange): UiTrack {
        val remaining = selectedChapters.filterTo(mutableSetOf()) { chapters[it].bounds(range) != null }
        return copy(clip = range, selectedChapters = remaining,
            selected = selected && (remaining.isNotEmpty() || selectedChapters.isEmpty()))
    }

    fun toggleChapter(index: Int): UiTrack {
        if (index == -1) return copy(selected = true, selectedChapters = emptySet())
        if (chapters.getOrNull(index)?.bounds(clip) == null) return this
        val current = if (selected) selectedChapters else emptySet()
        val next = if (index in current) current - index else current + index
        return copy(selected = next.isNotEmpty(), selectedChapters = next)
    }

    fun refreshed(item: TrackItem): UiTrack {
        val next = UiTrack(item, exportName = exportName)
        val duration = next.durationSeconds
        if (duration > 0 && clip.startSeconds >= duration) return next.copy(selected = false)
        val selectedStarts = selectedChapters.mapTo(mutableSetOf()) { chapters[it].startSeconds }
        val indices = next.chapters.indices.filterTo(mutableSetOf()) { next.chapters[it].startSeconds in selectedStarts }
        val updatedClip = when {
            duration <= 0 -> clip
            else -> clip.copy(endSeconds = clip.endSeconds?.coerceAtMost(duration))
        }
        return next.copy(selectedChapters = indices,
            selected = selected && (indices.isNotEmpty() || selectedChapters.isEmpty())).withClip(updatedClip)
    }

    fun requests(format: AudioFormat, groupByCollection: Boolean): List<DownloadRequest> {
        if (!selected) return emptyList()
        val folder = if (groupByCollection) collection else ""
        fun request(name: String, range: ClipRange) =
            DownloadRequest(backing, name, format, range.startSeconds, range.endSeconds, folder)
        if (selectedChapters.isEmpty()) return listOf(request(exportName, clip))
        return selectedChapters.sorted().mapNotNull { index ->
            val chapter = chapters[index]
            chapter.bounds(clip)?.let { range ->
                val number = (index + 1).toString().padStart(2, '0')
                request("$exportName - $number ${chapter.title}", range)
            }
        }
    }
}

internal data class UiIssue(val key: String, val source: String, val message: String, val detail: String)

internal data class UiTask(
    val key: String, val title: String, val status: String, val progress: Float?,
    val error: String?, val location: String?
)

internal fun DownloadTaskState.toUiTask() = UiTask(
    key = taskId,
    title = title,
    status = when (status) {
        TaskStatus.QUEUED -> "等待中"
        TaskStatus.DOWNLOADING -> "下载中"
        TaskStatus.CONVERTING -> "处理中"
        TaskStatus.DONE -> "已完成"
        TaskStatus.ERROR -> "失败"
    },
    progress = progress.takeIf { it in 0..100 }?.div(100f),
    error = error.takeIf { it.isNotBlank() },
    location = outputPath.takeIf { it.isNotBlank() }
)

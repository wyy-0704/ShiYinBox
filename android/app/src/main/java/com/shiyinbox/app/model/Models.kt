package com.shiyinbox.app.model

enum class Platform(val id: String, val label: String) {
    BILIBILI("bilibili", "哔哩哔哩"),
    DOUYIN("douyin", "抖音"),
    XIAOHONGSHU("xiaohongshu", "小红书")
}

enum class AudioFormat(val ext: String, val label: String) {
    MP3("mp3", "MP3 320k"),
    M4A("m4a", "M4A 原流")
}

data class ChapterItem(val title: String, val startSec: Double, val endSec: Double)

data class TrackItem(
    val id: String,
    val platform: Platform,
    val title: String,
    val author: String,
    val coverUrl: String,
    val durationSec: Double,
    val sourceUrl: String,
    val streamUrl: String,
    val streamBackups: List<String> = emptyList(),
    val headers: Map<String, String> = emptyMap(),
    val groupTitle: String = "",
    val chapters: List<ChapterItem> = emptyList()
)

data class ParseError(val url: String, val platform: String, val message: String, val detail: String = "")

data class ParseResult(val items: List<TrackItem>, val errors: List<ParseError>)

enum class TaskStatus { QUEUED, DOWNLOADING, CONVERTING, DONE, ERROR }

data class DownloadRequest(
    val track: TrackItem,
    val exportTitle: String,
    val format: AudioFormat,
    val startSec: Double = 0.0,
    val endSec: Double? = null,
    val subfolder: String = ""
)

data class DownloadTaskState(
    val taskId: String,
    val title: String,
    val author: String,
    val format: AudioFormat,
    val status: TaskStatus,
    val progress: Int,
    val outputPath: String = "",
    val error: String = ""
)

data class AppConfig(
    val saveFolderUri: String = "",
    val saveFolderLabel: String = "Music/拾音盒",
    val bilibiliCookie: String = "",
    val douyinCookie: String = "",
    val xiaohongshuCookie: String = "",
    val groupByCollection: Boolean = false,
    val darkTheme: Boolean? = null
) {
    fun cookieFor(platform: Platform): String = when (platform) {
        Platform.BILIBILI -> bilibiliCookie
        Platform.DOUYIN -> douyinCookie
        Platform.XIAOHONGSHU -> xiaohongshuCookie
    }

    fun cookiesByPlatform(): Map<String, String> =
        Platform.entries.associate { platform -> platform.id to cookieFor(platform) }
}

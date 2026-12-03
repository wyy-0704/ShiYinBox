package com.shiyinbox.app.parser

import com.shiyinbox.app.model.*
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import org.json.JSONArray
import org.json.JSONObject
import java.util.Locale

internal class XiaohongshuParser(http: CommonHttp) : SocialParser(http, Platform.XIAOHONGSHU, "小红书", "xiaohongshu.com") {
    private val notePath = Regex("""^/(?:explore|discovery/item|user/profile/[A-Za-z0-9]+)/([A-Za-z0-9]+)/?$""")
    private val audioGroups = setOf("audio", "aac", "mp3", "m4a", "opus", "flac")
    private val audioExtensions = setOf("mp3", "m4a", "aac", "opus", "flac")

    override fun postId(url: HttpUrl): String? = notePath.matchEntire(url.encodedPath)?.groupValues?.get(1)

    override fun readPost(url: HttpUrl, id: String, html: SocialHtml): SocialPost {
        val note = findNote(html, id) ?: return SocialPost()
        val video = note.optJSONObject("video")
        val media = video?.optJSONObject("media")
        val streams = mutableListOf<Format>()
        val groups = media?.optJSONObject("stream")
        if (groups != null) {
            for (group in groups.keys()) addFormats(streams, group, groups.opt(group))
        }
        addFormats(streams, "audio", media?.opt("audio") ?: note.opt("audio"))
        val best = streams.maxWithOrNull(compareBy<Format>({ it.audioOnly }, { it.audioBitrate }, { it.bitrate }))
        val videoDuration = video?.optJSONObject("capa").number("duration") // seconds in player metadata
        val seconds = best?.seconds?.takeIf { it > 0 }
            ?: streams.firstOrNull { it.seconds > 0 }?.seconds ?: videoDuration
        val cover = note.optJSONArray("imageList").objectList().asSequence().flatMap { img ->
            (img.urls("urlDefault", "urlPre", "url") +
                img.optJSONArray("infoList").objectList().flatMap { it.urls("url") }).asSequence()
        }.firstOrNull().orEmpty()
        return SocialPost(
            streams = best?.urls.orEmpty(),
            title = note.string("title").ifEmpty { html.meta("og:title") }.ifEmpty {
                note.string("desc").lineSequence().firstOrNull().orEmpty()
            },
            author = note.optJSONObject("user").string("nickname", "nickName"),
            cover = cover, seconds = seconds,
            missingStream = if (note.string("type") == "normal") "这是一篇图文笔记，未找到可播放的音视频" else "",
        )
    }

    private fun findNote(html: SocialHtml, id: String): JSONObject? {
        for (obj in html.objects()) {
            val entry = obj.optJSONObject("noteDetailMap")?.optJSONObject(id)?.optJSONObject("note")
            if (entry != null && entry.string("noteId", "id").ifEmpty { id } == id) return entry
            val mobile = obj.optJSONObject("noteData")?.optJSONObject("data")?.optJSONObject("noteData")
            if (mobile != null && mobile.string("noteId", "id").ifEmpty { id } == id) return mobile
            if (obj.string("noteId", "id") == id && (obj.has("video") || obj.has("imageList") || obj.has("audio"))) return obj
        }
        return null
    }

    private data class Format(
        val urls: List<String>, val audioOnly: Boolean, val audioBitrate: Double,
        val bitrate: Double, val seconds: Double,
    )

    private fun addFormats(out: MutableList<Format>, group: String, formats: Any?) {
        if (formats is JSONArray) {
            for (i in 0 until formats.length()) addFormats(out, group, formats.opt(i))
            return
        }
        val fmt = formats as? JSONObject
        if (fmt.string("audioCodec").equals("none", true)) return
        val urls = mediaUrls(formats)
        if (urls.isEmpty()) return
        val extension = urls.first().toHttpUrlOrNull()?.encodedPath?.substringAfterLast('.')?.lowercase(Locale.ROOT)
        val audioOnly = group.lowercase(Locale.ROOT) in audioGroups ||
            fmt.string("videoCodec").equals("none", true) || extension in audioExtensions
        val bitrate = fmt.number("avgBitrate", "videoBitrate", "bitrate")
        val audioBitrate = fmt.number("audioBitrate").takeIf { it > 0 } ?: if (audioOnly) bitrate else 0.0
        out += Format(urls, audioOnly, audioBitrate, bitrate, fmt.number("duration") / 1000.0)
    }
}

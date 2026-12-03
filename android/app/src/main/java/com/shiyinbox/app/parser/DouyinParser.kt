package com.shiyinbox.app.parser

import com.shiyinbox.app.model.*
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import org.json.JSONArray
import org.json.JSONObject
import org.json.JSONTokener
import java.io.IOException
import java.net.URLDecoder
import java.util.ArrayDeque
import java.util.Locale

internal class DouyinParser(http: CommonHttp) : SocialParser(http, Platform.DOUYIN, "抖音", "douyin.com") {
    private val postPath = Regex("""^/(?:share/)?(video|note|slides)/(\d+)(?:/|$)""")

    override fun postId(url: HttpUrl): String? =
        postPath.find(url.encodedPath)?.groupValues?.get(2) ?:
        listOf("modal_id", "aweme_id", "item_id").firstNotNullOfOrNull { key ->
            url.queryParameter(key)?.takeIf { it.isNotEmpty() && it.all { c -> c in '0'..'9' } }
        }

    override fun readPost(url: HttpUrl, id: String, html: SocialHtml): SocialPost {
        var note = postPath.find(url.encodedPath)?.groupValues?.get(1) in setOf("note", "slides")
        var metadata = SocialPost()
        for (post in html.objects()) {
            if (post.string("aweme_id", "awemeId", "id") != id ||
                !(post.has("video") || post.has("music") || post.has("images"))) continue
            val video = post.optJSONObject("video")
            val music = post.optJSONObject("music")
            val photos = post.optJSONArray("images")
            note = note || (photos?.length() ?: 0) > 0
            val audio = (video?.optJSONArray("bit_rate_audio") ?: video?.optJSONArray("bitRateAudio"))
                .objectList().map { it.optJSONObject("audio_meta") ?: it.optJSONObject("audioMeta") ?: it }
                .sortedByDescending { it.number("bitrate", "bitRate") }
                .map { mediaUrls(it) }.firstOrNull { it.isNotEmpty() }.orEmpty()
            val streams = audio.ifEmpty {
                video.firstUrls("play_addr_audio", "playAddrAudio", "audio_play_addr", "audioPlayAddr", "audio")
            }.ifEmpty {
                video.firstUrls("play_addr", "playAddr", "play_addr_h264", "playAddrH264")
            }.ifEmpty {
                val variants = video?.optJSONArray("bit_rate") ?: video?.optJSONArray("bitRate") ?: video?.optJSONArray("bitrateInfo")
                variants.objectList().sortedByDescending { it.number("bit_rate", "bitRate", "bitrate") }
                    .firstNotNullOfOrNull { mediaUrls(it).takeIf(List<String>::isNotEmpty) }.orEmpty()
            }
            // A video's music field is often just its backing song, without narration.
            val useMusic = note && streams.isEmpty()
            val author = post.optJSONObject("author") ?: post.optJSONObject("authorInfo")
            metadata = SocialPost(
                streams = if (useMusic) music.urls("play_url", "playUrl") else streams,
                title = post.string("desc", "title"),
                author = author.string("nickname", "nickName"),
                cover = video.urls("cover", "origin_cover", "originCover").firstOrNull()
                    ?: mediaUrls(photos?.opt(0)).firstOrNull() ?: music.urls("cover_medium").firstOrNull().orEmpty(),
                seconds = if (useMusic && music.number("duration") > 0) music.number("duration")
                    else (video.number("duration").takeIf { it > 0 } ?: post.number("duration")) / 1000.0,
            )
            if (metadata.streams.isNotEmpty()) break
        }
        return metadata.copy(source = "https://www.douyin.com/" + (if (note) "note/" else "video/") + id)
    }
}

internal data class SocialPost(
    val streams: List<String> = emptyList(),
    val title: String = "",
    val author: String = "",
    val cover: String = "",
    val seconds: Double = 0.0,
    val source: String = "",
    val missingStream: String = "",
)

internal abstract class SocialParser(
    private val http: CommonHttp,
    private val platform: Platform,
    private val name: String,
    private val domain: String,
) {
    protected abstract fun postId(url: HttpUrl): String?
    protected abstract fun readPost(url: HttpUrl, id: String, html: SocialHtml): SocialPost

    suspend fun parse(url: String, cookie: String): ParseResult {
        val steps = mutableListOf("[链接校验] 已识别${name}分享链接")
        fun fail(message: String, step: String) =
            ParseResult(emptyList(), listOf(http.failure(url, platform, message, steps + step, cookie)))
        val riskMessage = "触发${name}风控，请在客户端完成访问验证，或在设置中更新浏览器 Cookie 后重试"
        val response = try {
            http.get(url, mapOf("Referer" to "https://www.$domain/", "User-Agent" to SOCIAL_UA, "Cookie" to cookie))
        } catch (e: IOException) {
            return fail("读取${name}分享页失败，请检查链接和网络后重试", "[分享网页] 请求失败（${e.javaClass.simpleName}）")
        }
        steps += "[分享网页] HTTP ${response.code}"
        val target = response.url.toHttpUrlOrNull() ?: return fail("分享页地址无效", "[链接跳转] 无法识别目标")
        if (response.code in setOf(401, 403, 412, 429, 451, 461, 471) || riskPath.containsMatchIn(target.encodedPath)) {
            return fail(riskMessage, "[访问验证] 平台限制访问")
        }
        if (response.code == 404 || response.code == 410) return fail("${name}作品不存在或已删除", "[分享网页] 作品不可用")
        if (response.code !in 200..299) return fail("${name}分享页暂时无法读取", "[分享网页] 未返回作品页面")
        val html = SocialHtml(response.body)
        val id = postId(target)
        if (id == null) {
            if (html.restricted()) return fail(riskMessage, "[访问验证] 返回登录或验证码页面")
            return fail("请提供${name}作品分享链接", "[链接跳转] 缺少作品编号")
        }
        val originalId = url.toHttpUrlOrNull()?.let(::postId)
        if (originalId != null && originalId != id) return fail("分享链接跳转到了其他作品", "[链接跳转] 作品编号不一致")
        val post = readPost(target, id, html)
        // Verification pages can carry the site's generic OG video, even though the post is inaccessible.
        if (post.streams.isEmpty() && html.restricted()) return fail(riskMessage, "[访问验证] 返回登录或验证码页面")
        val streams = post.streams.ifEmpty { html.ogStreams() }
        if (streams.isEmpty()) {
            steps += "[页面播放器] 未找到可播放的媒体地址"
            return fail(post.missingStream.ifEmpty { "${name}作品中未找到可播放的无水印音视频" },
                "[网页标签] 缺少可用的 Open Graph 音视频地址")
        }
        val source = post.source.ifEmpty { target.toString() }
        val stream = streams.first()
        val scopedCookie = streamCookie(stream, cookie)
        val headers = mutableMapOf("Referer" to source, "User-Agent" to SOCIAL_UA)
        if (scopedCookie.isNotEmpty()) headers["Cookie"] = scopedCookie
        val item = TrackItem(
            id = "${platform.id}-$id", platform = platform,
            title = post.title.ifEmpty { html.meta("og:title").ifEmpty { html.title }.ifEmpty { "${name}作品 $id" } },
            author = post.author.ifEmpty { html.meta("author", "og:author", "article:author") },
            coverUrl = post.cover.ifEmpty { mediaUrls(html.meta("og:image:secure_url", "og:image", "og:image:url")).firstOrNull().orEmpty() },
            durationSec = post.seconds.takeIf { it > 0 } ?: html.meta("og:video:duration", "og:audio:duration").positiveNumber(),
            sourceUrl = source, streamUrl = stream,
            streamBackups = streams.drop(1).filter { streamCookie(it, cookie) == scopedCookie }.distinct(),
            headers = headers, groupTitle = "", chapters = emptyList(),
        )
        return ParseResult(listOf(item), emptyList())
    }

    private fun streamCookie(address: String, cookie: String): String {
        val uri = address.toHttpUrlOrNull() ?: return ""
        if (!uri.isHttps) return ""
        if (uri.host == domain || uri.host.endsWith(".$domain")) return cookie
        if (platform == Platform.DOUYIN && (uri.host == "douyinvod.com" || uri.host.endsWith(".douyinvod.com"))) {
            return cookie.split(';').map { it.trim() }.filter { it.startsWith("sid_tt=") }.joinToString("; ")
        }
        return ""
    }

    companion object {
        private val riskPath = Regex("""/(?:website-login|login|captcha|verify(?:center)?|risk(?:-control)?)(?:[/.]|$)""", RegexOption.IGNORE_CASE)
        private const val SOCIAL_UA = "Mozilla/5.0 (Linux; Android 13; Mobile) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36"
    }
}

internal fun JSONObject?.string(vararg keys: String): String {
    for (key in keys) {
        val value = this?.opt(key)
        if (value is String && value.isNotBlank()) return value.trim()
        if (value is Number) return value.toString()
    }
    return ""
}

private fun String.positiveNumber() = toDoubleOrNull()?.takeIf { it.isFinite() && it > 0.0 } ?: 0.0
internal fun JSONObject?.number(vararg keys: String): Double =
    keys.asSequence().map { string(it).positiveNumber() }.firstOrNull { it > 0 } ?: 0.0

internal fun JSONArray?.objectList(): List<JSONObject> =
    if (this == null) emptyList() else (0 until length()).mapNotNull { optJSONObject(it) }

private val addressKeys = listOf("url_list", "urlList", "UrlList", "masterUrl", "main_url", "mainUrl", "url",
    "play_addr", "playAddr", "PlayAddr", "play_url", "playUrl", "src", "backupUrls", "backup_url", "backupUrl", "fallback_url")

internal fun JSONObject?.urls(vararg keys: String): List<String> =
    keys.flatMap { key -> mediaUrls(this?.opt(key)) }.distinct()

private fun JSONObject?.firstUrls(vararg keys: String): List<String> =
    keys.firstNotNullOfOrNull { key -> mediaUrls(this?.opt(key)).takeIf(List<String>::isNotEmpty) }.orEmpty()

internal fun mediaUrls(value: Any?): List<String> {
    val found = linkedSetOf<String>()
    fun visit(candidate: Any?, depth: Int) {
        if (depth > 16) return
        when (candidate) {
            is JSONArray -> for (i in 0 until candidate.length()) visit(candidate.opt(i), depth + 1)
            is JSONObject -> for (key in addressKeys) visit(candidate.opt(key), depth + 1)
            is String -> {
                val raw = candidate.trim().let { if (it.startsWith("//")) "https:$it" else it }
                val uri = raw.toHttpUrlOrNull() ?: return
                if (uri.username.isNotEmpty() || uri.password.isNotEmpty() || uri.pathSegments.any { it.equals("playwm", true) }) return
                val watermarked = uri.queryParameterNames.any { key ->
                    (key.equals("wm", true) || key.equals("watermark", true)) &&
                        uri.queryParameterValues(key).any { it == "1" || it.equals("true", true) }
                }
                if (!watermarked) found += raw
            }
        }
    }
    visit(value, 0)
    return found.toList()
}

/** Reads embedded JSON as data only. Covers encoded RENDER_DATA and JS-assigned router state. */
internal class SocialHtml(private val source: String) {
    private val markup by lazy { script.replace(source, " ") }
    private val tags by lazy {
        val tags = mutableMapOf<String, String>()
        for (match in metaTag.findAll(markup)) {
            val attrs = attributes(match.groupValues[1])
            val key = (attrs["property"] ?: attrs["name"])?.lowercase(Locale.ROOT) ?: continue
            val value = attrs["content"]?.takeIf { it.isNotBlank() } ?: continue
            if (key !in tags) tags[key] = value
        }
        tags
    }
    val title: String by lazy { unescape(titleTag.find(markup)?.groupValues?.get(1).orEmpty()).trim() }
    fun meta(vararg keys: String): String = keys.firstNotNullOfOrNull { tags[it] }.orEmpty()
    fun ogStreams(): List<String> =
        listOf("og:audio:secure_url", "og:audio", "og:audio:url", "og:video:secure_url", "og:video:url", "og:video")
            .firstNotNullOfOrNull { mediaUrls(tags[it]).takeIf { urls -> urls.isNotEmpty() } }.orEmpty()

    fun restricted(): Boolean {
        val visible = unescape(tag.replace(style.replace(comment.replace(markup, " "), " "), " ")).trim()
        if (riskText.containsMatchIn(visible) || riskText.containsMatchIn(meta("og:title")) || source.contains("__ac_signature")) return true
        val ogTitle = meta("og:title")
        val challengeShell = (visible.isBlank() || genericTitle.matches(visible)) &&
            (ogTitle.isBlank() || genericTitle.matches(ogTitle))
        return challengeShell && script.findAll(source).any { match ->
            val src = attributes(match.groupValues[1])["src"].orEmpty()
            src.contains("captcha", true) || src.contains("verifycenter", true)
        }
    }

    fun objects(): Sequence<JSONObject> = sequence {
        for (match in script.findAll(source)) {
            val attrs = attributes(match.groupValues[1])
            val code = match.groupValues[2]
            if (attrs["id"] in stateNames || attrs["type"].equals("application/json", true)) {
                decodeState(code, 0)?.let { yieldAll(descendants(it)) }
            }
            for (assignment in stateAssignment.findAll(code)) {
                decodeState(code, assignment.range.last + 1)?.let { yieldAll(descendants(it)) }
            }
        }
    }

    companion object {
        private val script = Regex("""(?is)<script\b([^>]*)>(.*?)</script\s*>""")
        private val style = Regex("""(?is)<style\b[^>]*>.*?</style\s*>""")
        private val comment = Regex("""(?s)<!--.*?-->""")
        private val tag = Regex("""<[^>]*>""")
        private val titleTag = Regex("""(?is)<title\b[^>]*>(.*?)</title\s*>""")
        private val metaTag = Regex("""(?is)<meta\b((?:[^>\x22']++|\x22[^\x22]*\x22|'[^']*')*)>""")
        private val attribute = Regex("""([^\s=<>'\x22/]+)\s*=\s*(?:\x22([^\x22]*)\x22|'([^']*)'|([^\s>'\x22]+))""")
        private val entity = Regex("""&(#x[\da-fA-F]+|#\d+|amp|quot|apos|lt|gt|nbsp);""", RegexOption.IGNORE_CASE)
        private val riskText = Regex("""验证码|安全验证|滑块验证|访问受限|访问(?:过于)?频繁|请先登录|登录后(?:可)?查看|captcha|verifycenter|security verification""", RegexOption.IGNORE_CASE)
        private val genericTitle = Regex("""(?:抖音|小红书|rednote)(?:\s*[-–—_·]\s*(?:记录美好生活|你的生活指南))?""", RegexOption.IGNORE_CASE)
        private val stateNames = setOf("RENDER_DATA", "__NEXT_DATA__", "__INITIAL_STATE__", "__INITIAL_DATA__",
            "__INIT_PROPS__", "_ROUTER_DATA", "__MODERN_ROUTER_DATA__", "SIGI_STATE")
        private val stateAssignment = Regex("""\b(?:${stateNames.joinToString("|")})\s*=\s*""")
        private val jsToken = Regex("""\x22(?:\\.|[^\x22\\])*+\x22|\bundefined\b""")

        private fun attributes(text: String) = attribute.findAll(text).associate { match ->
            match.groupValues[1].lowercase(Locale.ROOT) to unescape(match.groupValues.drop(2).firstOrNull { it.isNotEmpty() }.orEmpty())
        }

        private fun unescape(text: String) = entity.replace(text) { match ->
            val name = match.groupValues[1].lowercase(Locale.ROOT)
            when (name) {
                "amp" -> "&"
                "quot" -> "\""
                "lt" -> "<"
                "gt" -> ">"
                "apos" -> "'"
                "nbsp" -> " "
                else -> {
                    val code = if (name.startsWith("#x")) name.drop(2).toIntOrNull(16) else name.drop(1).toIntOrNull()
                    code?.takeIf { Character.isValidCodePoint(it) }?.let { String(Character.toChars(it)) } ?: match.value
                }
            }
        }

        private fun decodeState(code: String, offset: Int): Any? {
            var text = code.substring(offset).trimStart()
            if (text.startsWith("%")) {
                text = try { URLDecoder.decode(text.replace("+", "%2B"), "UTF-8") } catch (_: IllegalArgumentException) { return null }
            }
            if (!text.startsWith('{') && !text.startsWith('[')) return null
            if ("undefined" in text) text = jsToken.replace(text) { if (it.value == "undefined") "null" else it.value }
            return try { JSONTokener(text).nextValue() } catch (_: org.json.JSONException) { null }
        }

        private fun descendants(root: Any): Sequence<JSONObject> = sequence {
            val pending = ArrayDeque<Any>()
            pending.addLast(root)
            while (pending.isNotEmpty()) {
                when (val obj = pending.removeFirst()) {
                    is JSONObject -> {
                        yield(obj)
                        for (key in obj.keys()) {
                            val child = obj.opt(key)
                            if (child is JSONObject || child is JSONArray) pending.addLast(child)
                        }
                    }
                    is JSONArray -> for (i in 0 until obj.length()) {
                        val child = obj.opt(i)
                        if (child is JSONObject || child is JSONArray) pending.addLast(child)
                    }
                }
            }
        }
    }
}

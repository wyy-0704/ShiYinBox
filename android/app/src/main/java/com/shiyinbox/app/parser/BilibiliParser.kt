package com.shiyinbox.app.parser

import com.shiyinbox.app.model.*
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import org.json.JSONArray
import org.json.JSONObject
import org.json.JSONTokener

private const val BILI_HOME = "https://www.bilibili.com"
private const val BILI_API = "https://api.bilibili.com"
private const val BILI_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
private const val LIST_PAGE_SIZE = 20
private const val MAX_LIST_PAGES = 3
private val videoId = Regex("""BV[0-9A-Za-z]{10}|av[1-9]\d*""")
private val numericId = Regex("""[1-9]\d*""")
private val languagePrefix = Regex("""^/[a-z]{2}(?:-[a-z0-9]{2,8})*(?=/)""", RegexOption.IGNORE_CASE)
private val biliScript = Regex("""(?is)<script\b[^>]*>(.*?)</script\s*>""")
private val stateAssignment = Regex("""(?:^|[;\s])(?:window\.)?(__INITIAL_STATE__|__playinfo__)\s*=\s*""")
private val cookieOctet = Regex("""[\x21\x23-\x2b\x2d-\x3a\x3c-\x5b\x5d-\x7e]+""")
private val chapterLine = Regex(
    """^\s*(?:[-•*]\s*|\d{1,3}[.)、]\s*)?[\[【(（]?\s*(\d{1,4}:\d{2}(?::\d{2})?)(?![\d:])""" +
        """\s*[\]】)）]?\s*(?:[-–—|丨、]\s*)?(\S.*?)\s*$"""
)

internal fun parseChapters(description: String, duration: Double): List<ChapterItem> {
    val starts = sortedMapOf<Int, String>()
    val lines = description.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
        .replace("&nbsp;", " ").replace("：", ":").split(Regex("""<br\s*/?>|\r\n?|\n""", RegexOption.IGNORE_CASE))
    for (line in lines) {
        val match = chapterLine.matchEntire(line) ?: continue
        val parts = match.groupValues[1].split(':').map { it.toInt() }
        if (parts.drop(1).any { it >= 60 }) continue
        val start = parts.fold(0) { total, value -> total * 60 + value }
        val title = match.groupValues[2].trim(' ', '\t', '-', '–', '—', '|', '丨', '、')
        if (title.isNotEmpty() && (duration <= 0 || start < duration) && start !in starts) starts[start] = title
    }
    val stamps = starts.keys.toList()
    return stamps.mapIndexedNotNull { index, stamp ->
        val start = stamp.toDouble()
        val end = stamps.getOrNull(index + 1)?.toDouble() ?: duration
        if (end > start) ChapterItem(title = starts.getValue(stamp), startSec = start, endSec = end) else null
    }
}

private fun mediaUrl(value: String): String? {
    val url = if (value.startsWith("//")) "https:$value" else value
    val parsed = url.toHttpUrlOrNull() ?: return null
    return url.takeIf { parsed.username.isEmpty() && parsed.password.isEmpty() }
}

private fun mirrors(source: JSONObject): List<String> {
    val urls = linkedSetOf<String>()
    listOf("baseUrl", "base_url", "url").firstNotNullOfOrNull { mediaUrl(source.string(it)) }?.let(urls::add)
    for (key in listOf("backupUrl", "backup_url")) {
        val backups = source.optJSONArray(key) ?: continue
        for (i in 0 until backups.length()) mediaUrl(backups.optString(i, ""))?.let(urls::add)
    }
    return urls.toList()
}

private val nominalRates = mapOf(30216 to 64000, 30232 to 132000, 30280 to 192000, 30250 to 384000, 30251 to 1000000)

private fun streams(play: JSONObject): List<String> {
    val dash = play.optJSONObject("dash")
    val audio = dash?.optJSONArray("audio").objectList().toMutableList()
    for (key in listOf("flac", "dolby")) {
        val extra = dash?.optJSONObject(key)?.opt("audio")
        if (extra is JSONObject) audio.add(extra)
        if (extra is JSONArray) audio.addAll(extra.objectList())
    }
    val best = audio.mapNotNull { source ->
        val urls = mirrors(source)
        val rate = source.optLong("bandwidth", 0).takeIf { it > 0 } ?: nominalRates[source.optInt("id")]?.toLong() ?: 0
        if (urls.isEmpty()) null else rate to urls
    }.maxByOrNull { it.first }
    if (best != null) return best.second
    // durl entries are consecutive segments. Only a single entry represents a complete track.
    val segments = play.optJSONArray("durl") ?: return emptyList()
    return if (segments.length() == 1) segments.optJSONObject(0)?.let(::mirrors).orEmpty() else emptyList()
}

private sealed class BiliRef {
    data class Video(val id: String) : BiliRef()
    data class Listing(val kind: Kind, val id: String, val mid: String = "") : BiliRef()
    enum class Kind(val label: String) { FAVORITE("收藏夹"), SEASON("合集"), SERIES("视频列表") }
}

private fun reference(address: String): BiliRef? {
    if (videoId.matches(address)) return BiliRef.Video(address)
    val url = address.toHttpUrlOrNull() ?: return null
    if (url.host != "bilibili.com" && !url.host.endsWith(".bilibili.com")) return null
    val path = url.encodedPath.replaceFirst(languagePrefix, "").trimEnd('/')
    fun param(key: String) = url.queryParameter(key).orEmpty()
    fun idParam(key: String) = param(key).takeIf(numericId::matches)
    Regex("""/(?:medialist/(?:play|detail)|list)/ml(\d+)""").matchEntire(path)?.let {
        return BiliRef.Listing(BiliRef.Kind.FAVORITE, it.groupValues[1])
    }
    if (path.endsWith("/favlist")) idParam("fid")?.let { return BiliRef.Listing(BiliRef.Kind.FAVORITE, it) }
    Regex("""/(\d+)/(?:lists/(\d+)|channel/(collectiondetail|seriesdetail))""").matchEntire(path)?.let {
        val id = it.groupValues[2].ifEmpty { idParam("sid").orEmpty() }
        if (id.isNotEmpty()) {
            val series = it.groupValues[3] == "seriesdetail" || param("type") == "series"
            return BiliRef.Listing(if (series) BiliRef.Kind.SERIES else BiliRef.Kind.SEASON, id, it.groupValues[1])
        }
    }
    Regex("""/(?:list|medialist/play)/(\d+)""").matchEntire(path)?.let { match ->
        if (param("business") == "collection") idParam("business_id")?.let { return BiliRef.Listing(BiliRef.Kind.FAVORITE, it) }
        (idParam("sid") ?: idParam("business_id"))?.let {
            val season = param("business") == "space_collection" || param("type") == "season"
            return BiliRef.Listing(if (season) BiliRef.Kind.SEASON else BiliRef.Kind.SERIES, it, match.groupValues[1])
        }
    }
    val pathId = path.removePrefix("/video/").takeIf { path.startsWith("/video/") && videoId.matches(it) }
    val bvid = param("bvid").takeIf { it.startsWith("BV1") && videoId.matches(it) }
    val aid = param("aid").removePrefix("av").takeIf(numericId::matches)?.let { "av$it" }
    return (pathId ?: bvid ?: aid)?.let { BiliRef.Video(it) }
}

private class BiliFailure(override val message: String, val limited: Boolean = false) : Exception(message)

// Only locally generated messages reach diagnostics. A server can echo request credentials.
private fun Exception.summary(): String = when (this) {
    is CancellationException -> throw this
    is BiliFailure -> message
    else -> "读取失败（${javaClass.simpleName}）"
}

private data class BiliSession(val transport: CommonHttp, val supplied: String, val effective: String, val guest: Boolean)
private data class Playback(val urls: List<String>, val data: JSONObject)
private data class ListPage(val entries: List<JSONObject>, val title: String, val more: Boolean)

internal class BilibiliParser(private val http: CommonHttp) {
    private val guestLock = Mutex()
    private var guestTicket: String? = null

    private fun headers(referer: String, cookie: String = "") = buildMap {
        put("Referer", referer)
        put("User-Agent", BILI_UA)
        if (cookie.isNotEmpty()) put("Cookie", cookie)
    }

    private fun checkStatus(code: Int) {
        if (code == 412 || code == 429) throw BiliFailure("B站限制访问（HTTP $code），请稍后重试", true)
        if (code !in 200..299) throw BiliFailure("B站请求失败（HTTP $code）")
    }

    private suspend fun api(path: String, params: Map<String, String>, referer: String, session: BiliSession? = null): JSONObject {
        val target = requireNotNull((BILI_API + path).toHttpUrlOrNull()).newBuilder()
        params.forEach { (key, value) -> target.addQueryParameter(key, value) }
        val response = (session?.transport ?: http).get(target.build().toString(), headers(referer, session?.effective.orEmpty()))
        checkStatus(response.code)
        val json = JSONObject(response.body)
        val code = json.optInt("code", 0)
        if (code == -352 || code == -412 || code == -799) throw BiliFailure("B站限制访问（$code），请稍后重试", true)
        if (code != 0) throw BiliFailure("B站接口返回 $code")
        return json.optJSONObject("data") ?: throw BiliFailure("B站接口缺少数据")
    }

    private suspend fun withGuest(session: BiliSession, steps: MutableList<String>): BiliSession {
        val parts = session.supplied.split(';').map(String::trim).filter { it.isNotEmpty() }
        if (parts.any { it.substringBefore('=') == "buvid3" && it.substringAfter('=', "").isNotBlank() }) {
            steps += "SPI 已具备设备票据"
            return session
        }
        val guest = try {
            guestLock.withLock {
                guestTicket ?: run {
                    val data = api("/x/frontend/finger/spi", emptyMap(), "$BILI_HOME/")
                    val b3 = data.opt("b_3") as? String
                    val b4 = data.opt("b_4") as? String
                    if (b3 == null || b4 == null || !cookieOctet.matches(b3) || !cookieOctet.matches(b4))
                        throw BiliFailure("SPI 未返回有效游客票据")
                    "buvid3=$b3; buvid4=$b4; CURRENT_FNVAL=4048".also { guestTicket = it }
                }
            }
        } catch (e: Exception) {
            steps += "SPI 游客票据：${e.summary()}"
            return session
        }
        steps += "SPI 使用匿名游客票据"
        val keep = parts.filter { it.substringBefore('=') !in setOf("buvid3", "buvid4", "CURRENT_FNVAL") }
        return session.copy(effective = (keep + guest).joinToString("; "), guest = true)
    }

    private suspend fun webpage(url: String, session: BiliSession): Pair<JSONObject?, JSONObject?> {
        val response = session.transport.get(url, headers(url, session.effective))
        checkStatus(response.code)
        val part = url.toHttpUrlOrNull()?.queryParameter("p")
        if (part != null && part != "1" && response.url.toHttpUrlOrNull()?.queryParameter("p") != part)
            throw BiliFailure("网页未打开请求的分集")
        var view: JSONObject? = null
        var play: JSONObject? = null
        for (script in biliScript.findAll(response.body)) {
            val code = script.groupValues[1]
            for (match in stateAssignment.findAll(code)) {
                val state = try {
                    JSONTokener(code.substring(match.range.last + 1)).nextValue() as? JSONObject
                } catch (_: org.json.JSONException) { null } ?: continue
                if (match.groupValues[1] == "__INITIAL_STATE__")
                    view = state.optJSONObject("videoData") ?: state.optJSONObject("videoInfo")
                else play = state.optJSONObject("data")
                if (view != null && play != null) return view to play
            }
        }
        if (view == null && play == null && SocialHtml(response.body).restricted())
            throw BiliFailure("B站要求访问验证，请稍后重试", true)
        return view to play
    }

    private suspend fun playback(
        url: String, session: BiliSession, identity: Map<String, String>, cid: String,
        embedded: JSONObject?, alreadyRead: Boolean, steps: MutableList<String>
    ): Playback {
        fun choose(play: JSONObject?) = play?.let { data -> streams(data).takeIf { it.isNotEmpty() }?.let { Playback(it, data) } }
        choose(embedded)?.let { return it }
        val params = identity + mapOf("cid" to cid, "fnval" to "4048", "fourk" to "1", "qn" to "127")
        var limit: BiliFailure? = null
        for (html5 in listOf(false, true)) {
            val name = if (html5) "playurl HTML5" else "playurl"
            try {
                val query = if (html5) params + mapOf("fnval" to "0", "qn" to "64", "platform" to "html5") else params
                choose(api("/x/player/playurl", query, url, session))?.let { return it }
                steps += "$name 未提供完整音轨"
            } catch (e: Exception) {
                steps += "$name：${e.summary()}"
                limit = (e as? BiliFailure)?.takeIf { it.limited }
                break
            }
        }
        if (!alreadyRead) {
            steps += "读取分集网页播放器"
            try {
                choose(webpage(url, session).second)?.let { return it }
            } catch (e: Exception) {
                steps += "网页播放器：${e.summary()}"
                throw limit ?: e
            }
        }
        throw limit ?: BiliFailure("B站未返回该分集的完整音轨")
    }

    private fun error(url: String, message: String, session: BiliSession, steps: List<String>) =
        http.failure(url, Platform.BILIBILI, message, steps, session.supplied, session.guest)

    private suspend fun video(
        id: String, session: BiliSession, initialSteps: List<String>, listTitle: String,
        items: MutableList<TrackItem>, errors: MutableList<ParseError>
    ): Boolean {
        val source = "$BILI_HOME/video/$id/"
        val steps = initialSteps.toMutableList()
        val identity = if (id.startsWith("av")) mapOf("aid" to id.drop(2)) else mapOf("bvid" to id)
        var firstPlay: JSONObject? = null
        var readFirst = false
        var viewLimit: BiliFailure? = null
        fun hasCid(data: JSONObject?) = data != null && (data.optLong("cid") > 0 ||
            data.optJSONArray("pages").objectList().any { it.optLong("cid") > 0 })
        val view = try {
            api("/x/web-interface/view", identity, source, session).also {
                if (!hasCid(it)) throw BiliFailure("view 接口缺少 cid")
                steps += "view 接口已读取视频信息"
            }
        } catch (e: Exception) {
            steps += "view 接口：${e.summary()}"
            viewLimit = (e as? BiliFailure)?.takeIf { it.limited }
            steps += "读取视频网页播放器"
            val (metadata, player) = try { webpage(source, session) } catch (pageError: Exception) {
                steps += "网页播放器：${pageError.summary()}"
                val limit = viewLimit ?: (pageError as? BiliFailure)?.takeIf { it.limited }
                errors += error(source, limit?.message ?: "B站视频信息读取失败", session, steps)
                return limit == null
            }
            if (metadata == null || !hasCid(metadata)) {
                errors += error(source, viewLimit?.message ?: "B站网页缺少视频信息", session, steps)
                return viewLimit == null
            }
            firstPlay = player
            readFirst = true
            metadata
        }
        val bvid = view.string("bvid").takeIf(videoId::matches) ?: id
        val title = view.string("title").ifBlank { bvid }
        val pages = view.optJSONArray("pages").objectList().ifEmpty { listOf(view) }
        val multi = pages.size > 1
        for ((index, page) in pages.withIndex()) {
            val part = page.optInt("page", index + 1)
            val pageUrl = "$BILI_HOME/video/$bvid/" + if (multi) "?p=$part" else ""
            val attempt = steps.toMutableList()
            if (multi) attempt += "分集 P$part"
            try {
                val cid = page.string("cid").ifBlank { if (!multi) view.string("cid") else "" }
                if (!numericId.matches(cid)) throw BiliFailure("缺少分集 cid")
                val play = playback(pageUrl, session, identity, cid, firstPlay.takeIf { index == 0 }, readFirst && index == 0, attempt)
                val duration = (play.data.number("timelength") / 1000).takeIf { it > 0 }
                    ?: page.number("duration").takeIf { it > 0 } ?: if (multi) 0.0 else view.number("duration")
                val desc = page.string("desc").ifBlank { if (index == 0) view.string("desc") else "" }
                val shareCookie = play.urls.all {
                    val target = it.toHttpUrlOrNull()
                    target != null && target.isHttps && (target.host == "bilibili.com" || target.host.endsWith(".bilibili.com"))
                }
                items += TrackItem(
                    id = "$bvid-$cid", platform = Platform.BILIBILI, title = if (multi) page.string("part").ifBlank { "P$part" } else title,
                    author = view.optJSONObject("owner")?.string("name").orEmpty(), coverUrl = mediaUrl(view.string("pic")).orEmpty(),
                    durationSec = duration, sourceUrl = pageUrl, streamUrl = play.urls.first(), streamBackups = play.urls.drop(1),
                    headers = headers(pageUrl, if (shareCookie) session.effective else ""),
                    groupTitle = listTitle.ifBlank { if (multi) title else "" }, chapters = parseChapters(desc, duration)
                )
            } catch (e: Exception) {
                attempt += "分集解析：${e.summary()}"
                val limit = (e as? BiliFailure)?.takeIf { it.limited } ?: viewLimit.takeIf { index == 0 }
                errors += error(pageUrl, limit?.message ?: (e as? BiliFailure)?.message ?: "B站分集读取失败", session, attempt)
                if (limit != null) return false
            }
        }
        return true
    }

    private suspend fun listPage(ref: BiliRef.Listing, pn: Int, url: String, session: BiliSession): ListPage {
        val params = mapOf("pn" to pn.toString(), "ps" to LIST_PAGE_SIZE.toString())
        if (ref.kind == BiliRef.Kind.FAVORITE) {
            val data = api("/x/v3/fav/resource/list", params + ("media_id" to ref.id), url, session)
            val entries = data.optJSONArray("medias").objectList()
            val info = data.optJSONObject("info")
            val more = when {
                !data.isNull("has_more") -> data.optBoolean("has_more", data.optInt("has_more") == 1)
                info != null && !info.isNull("media_count") -> pn * LIST_PAGE_SIZE < info.optLong("media_count")
                else -> entries.size == LIST_PAGE_SIZE
            }
            return ListPage(entries, info?.string("title").orEmpty(), more)
        }
        val data = if (ref.kind == BiliRef.Kind.SERIES)
            api("/x/series/archives", params + mapOf("mid" to ref.mid, "series_id" to ref.id), url, session)
        else api("/x/polymer/web-space/seasons_archives_list", mapOf("mid" to ref.mid, "season_id" to ref.id,
            "page_num" to pn.toString(), "page_size" to LIST_PAGE_SIZE.toString()), url, session)
        val entries = data.optJSONArray("archives").objectList()
        val paging = data.optJSONObject("page")
        val size = paging?.optInt("page_size")?.takeIf { it > 0 } ?: paging?.optInt("size")?.takeIf { it > 0 } ?: LIST_PAGE_SIZE
        val more = if (paging != null && !paging.isNull("total")) pn.toLong() * size < paging.optLong("total") else entries.size == size
        return ListPage(entries, data.optJSONObject("meta")?.string("name").orEmpty(), more)
    }

    private suspend fun listing(
        url: String, ref: BiliRef.Listing, session: BiliSession, steps: MutableList<String>,
        items: MutableList<TrackItem>, errors: MutableList<ParseError>
    ) {
        val label = ref.kind.label
        var group = "$label ${ref.id}"
        if (ref.kind == BiliRef.Kind.SERIES) {
            try {
                val meta = api("/x/series/series", mapOf("series_id" to ref.id), url, session)
                group = meta.optJSONObject("meta")?.string("name").orEmpty().ifBlank { group }
            } catch (e: Exception) {
                steps += "视频列表元数据：${e.summary()}"
                if (e is BiliFailure && e.limited) throw e
            }
        }
        val seen = mutableSetOf<String>()
        for (pn in 1..MAX_LIST_PAGES) {
            steps += "$label 第 $pn 页"
            val page = try { listPage(ref, pn, url, session) } catch (e: Exception) {
                steps += e.summary()
                if (e is BiliFailure && e.limited) throw e
                errors += error(url, "$label 第 $pn 页读取失败", session, steps)
                return
            }
            group = page.title.ifBlank { group }
            for (entry in page.entries) {
                if (ref.kind == BiliRef.Kind.FAVORITE && entry.optInt("type", 2) != 2) continue
                val aid = entry.string("aid").ifBlank { entry.string("id") }
                val id = entry.string("bvid").ifBlank { entry.string("bv_id") }.ifBlank { "av$aid" }
                if (videoId.matches(id) && seen.add(id) && !video(id, session, steps, group, items, errors)) return
            }
            if (!page.more || page.entries.isEmpty()) break
            if (pn == MAX_LIST_PAGES) errors += error(url, "本次仅解析${label}前 $MAX_LIST_PAGES 页", session, steps)
        }
        if (items.isEmpty() && errors.isEmpty()) errors += error(url, "${label}中没有可解析的公开视频", session, steps)
    }

    suspend fun parse(url: String, cookie: String): ParseResult {
        val items = mutableListOf<TrackItem>()
        val errors = mutableListOf<ParseError>()
        val steps = mutableListOf<String>()
        var session = BiliSession(http.session(), cookie, cookie, false)
        try {
            val host = url.toHttpUrlOrNull()?.host.orEmpty()
            val short = listOf("b23.tv", "bili2233.cn").any { host == it || host.endsWith(".$it") }
            val address = if (short) {
                steps += "解析 B站短链接"
                http.resolve(url, headers("$BILI_HOME/"), stopAt = { reference(it) != null })
            } else url
            val ref = reference(address) ?: throw BiliFailure("无法识别 B站视频、合集或公开收藏夹链接")
            session = withGuest(session, steps)
            when (ref) {
                is BiliRef.Video -> video(ref.id, session, steps, "", items, errors)
                is BiliRef.Listing -> listing(address, ref, session, steps, items, errors)
            }
        } catch (e: Exception) {
            steps += e.summary()
            errors += error(url, (e as? BiliFailure)?.message ?: "B站链接读取失败", session, steps)
        }
        return ParseResult(items, errors)
    }
}

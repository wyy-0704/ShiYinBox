package com.shiyinbox.app.parser

import com.shiyinbox.app.model.*
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull

private val domains = mapOf(
    Platform.BILIBILI to listOf("bilibili.com", "b23.tv", "bili2233.cn"),
    Platform.DOUYIN to listOf("douyin.com", "iesdouyin.com"),
    Platform.XIAOHONGSHU to listOf("xiaohongshu.com", "xhslink.com", "xhs.cn", "rednote.com")
)

internal fun platformOfHost(host: String): Platform? {
    val name = host.lowercase()
    return domains.entries.firstOrNull { (_, suffixes) ->
        suffixes.any { name == it || name.endsWith(".$it") }
    }?.key
}

internal object UrlExtractor {
    private const val BV = "BV1[0-9A-Za-z]{9}"
    private const val URI_CHARS = "[A-Za-z0-9%._~:/?#@!$&*+=-]"
    private const val BOUNDARY = "(?<![A-Za-z0-9_./@-])"
    private val hostSuffix = domains.values.flatten().joinToString("|") { Regex.escape(it) }
    // Consume unrecognised absolute URLs as a whole, including any BV number inside them.
    private val token = Regex(
        """${BOUNDARY}(?:[a-z][a-z0-9+.-]*+://$URI_CHARS+|(?:[a-z0-9-]{1,63}\.){0,125}(?:$hostSuffix)/$URI_CHARS*|$BV(?![A-Za-z0-9_]))""",
        RegexOption.IGNORE_CASE
    )
    private val bareBv = Regex(BV, RegexOption.IGNORE_CASE)
    private val biliVideo = Regex("""(?:/[a-z]{2}(?:-[a-z0-9]+)*)?/video/($BV)/?""", RegexOption.IGNORE_CASE)
    private val douyinVideo = Regex("""/(?:share/)?(?:video|note|slides)/(\d+)/?""")
    private val xhsNote = Regex("""/(?:explore|discovery/item)/([a-zA-Z0-9]+)/?""")
    private val escapedAmp = Regex("""&(?:amp|#0*38|#x0*26);""", RegexOption.IGNORE_CASE)

    private fun normalize(raw: String): HttpUrl? {
        if (bareBv.matches(raw)) {
            return "https://www.bilibili.com/video/BV${raw.substring(2)}".toHttpUrlOrNull()
        }
        val tokenUrl = raw.trimEnd('.', '!', '?')
        val absolute = if ("://" in tokenUrl) tokenUrl else "https://$tokenUrl"
        val url = absolute.toHttpUrlOrNull() ?: return null
        if (platformOfHost(url.host) == null || url.port != HttpUrl.defaultPort(url.scheme)) return null
        if ('@' in absolute.substringAfter("://").takeWhile { it !in "/?#" }) return null
        if (url.encodedPath.trim('/').isEmpty() && url.encodedQuery.isNullOrEmpty()) return null
        return url.newBuilder().scheme("https").port(443).fragment(null).build()
    }

    private fun identity(url: HttpUrl): String {
        val platform = requireNotNull(platformOfHost(url.host))
        val path = url.encodedPath
        val id = when (platform) {
            Platform.BILIBILI -> biliVideo.matchEntire(path)?.groupValues?.get(1)?.let { "BV" + it.substring(2) }
            Platform.DOUYIN -> douyinVideo.matchEntire(path)?.groupValues?.get(1)
            Platform.XIAOHONGSHU -> xhsNote.matchEntire(path)?.groupValues?.get(1)
        }
        return if (id != null) "${platform.id}/$id"
        else url.newBuilder().encodedPath(path.trimEnd('/').ifEmpty { "/" }).build().toString()
    }

    fun extract(rawText: String): List<String> {
        val found = linkedMapOf<String, HttpUrl>()
        for (match in token.findAll(escapedAmp.replace(rawText, "&"))) {
            val url = normalize(match.value) ?: continue
            val key = identity(url)
            val previous = found[key]
            if (previous == null || (platformOfHost(url.host) == Platform.XIAOHONGSHU &&
                    previous.queryParameter("xsec_token").isNullOrEmpty() &&
                    !url.queryParameter("xsec_token").isNullOrEmpty())) {
                found[key] = url
            }
        }
        return found.values.map(HttpUrl::toString)
    }
}

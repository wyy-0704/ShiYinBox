package com.shiyinbox.app.parser

import com.shiyinbox.app.model.*
import kotlinx.coroutines.suspendCancellableCoroutine
import okhttp3.Call
import okhttp3.Callback
import okhttp3.Cookie
import okhttp3.CookieJar
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import java.io.ByteArrayOutputStream
import java.io.EOFException
import java.io.IOException
import java.io.InputStream
import java.net.Proxy
import java.net.SocketTimeoutException
import java.net.URLDecoder
import java.net.URLEncoder
import java.security.cert.CertificateException
import java.util.concurrent.TimeUnit
import java.util.zip.DataFormatException
import java.util.zip.GZIPInputStream
import java.util.zip.Inflater
import javax.net.ssl.SSLPeerUnverifiedException
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException

internal data class HttpPage(val url: String, val body: String, val code: Int)

private const val USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) " +
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
private const val MAX_PAGE_BYTES = 12 * 1024 * 1024
private const val TOO_LARGE = "平台页面超过读取上限"
private val defaultClient by lazy {
    OkHttpClient.Builder().proxy(Proxy.NO_PROXY)
        .connectTimeout(12, TimeUnit.SECONDS)
        .readTimeout(12, TimeUnit.SECONDS)
        .build()
}

private fun HttpUrl.platform(): Platform? {
    if (username.isNotEmpty() || password.isNotEmpty() || port != HttpUrl.defaultPort(scheme)) return null
    return platformOfHost(host)
}

private fun HttpUrl.allowsAccountHeaders(platform: Platform): Boolean {
    val domain = when (platform) {
        Platform.BILIBILI -> "bilibili.com"
        Platform.DOUYIN -> "douyin.com"
        Platform.XIAOHONGSHU -> "xiaohongshu.com"
    }
    return isHttps && (host == domain || host.endsWith(".$domain"))
}

// A session belongs to one parse. Cookie.matches evaluates the real origin even in fixtures.
private class PageCookies {
    private val cookies = mutableMapOf<Triple<String, String, String>, Cookie>()

    @Synchronized
    fun save(url: HttpUrl, response: Response) {
        for (cookie in Cookie.parseAll(url, response.headers)) {
            val key = Triple(cookie.name, cookie.domain, cookie.path)
            if (cookie.expiresAt <= System.currentTimeMillis()) cookies.remove(key) else cookies[key] = cookie
        }
    }

    @Synchronized
    fun header(url: HttpUrl, account: String): String {
        val now = System.currentTimeMillis()
        val matching = cookies.values.filter { it.expiresAt > now && it.matches(url) }.sortedByDescending { it.path.length }
        val names = matching.map { it.name }.toSet()
        val parts = account.split(';').map { it.trim() }.filter {
            it.substringBefore('=').isNotBlank() && '=' in it && it.substringBefore('=') !in names
        }
        return (parts + matching.map { "${it.name}=${it.value}" }).joinToString("; ")
    }
}

internal class CommonHttp private constructor(
    private val transport: OkHttpClient,
    private val baseUrl: HttpUrl?,
    private val maxBodyBytes: Int,
    private val sessionCookies: PageCookies?
) {
    constructor(client: OkHttpClient = defaultClient, baseUrl: HttpUrl? = null, maxBodyBytes: Int = MAX_PAGE_BYTES) :
        this(client.newBuilder()
            .proxy(Proxy.NO_PROXY)
            .followRedirects(false)
            .followSslRedirects(false)
            .retryOnConnectionFailure(false)
            .cookieJar(CookieJar.NO_COOKIES)
            .cache(null)
            .build(), baseUrl, maxBodyBytes, null)

    fun session(): CommonHttp = CommonHttp(transport, baseUrl, maxBodyBytes, PageCookies())

    suspend fun get(url: String, headers: Map<String, String> = emptyMap()): HttpPage =
        fetch(url, headers, true) { false }

    suspend fun resolve(
        url: String,
        headers: Map<String, String> = emptyMap(),
        stopAt: (String) -> Boolean = { false }
    ): String = fetch(url, headers, false, stopAt).let {
        if (it.code !in 200..299) throw IOException("HTTP ${it.code}")
        it.url
    }

    private data class Hop(val page: HttpPage, val next: String?)

    private suspend fun fetch(
        url: String, headers: Map<String, String>, readBody: Boolean, stopAt: (String) -> Boolean
    ): HttpPage {
        var target = url.toHttpUrlOrNull() ?: throw IOException("无效的分享地址")
        val platform = target.platform() ?: throw IOException("不支持的网页地址")
        val jar = sessionCookies ?: PageCookies()
        var redirects = 0
        var retried = false
        while (true) {
            val request = request(target, platform, headers, jar)
            val hop = try {
                readHop(request, target, readBody, jar)
            } catch (e: IOException) {
                if (!retryable(e)) throw e
                if (retried) throw IOException("平台连接中断或超时（已重试一次）")
                retried = true
                continue
            }
            val location = hop.next ?: return hop.page
            target = target.resolve(location) ?: throw IOException("平台返回了无效跳转")
            if (target.platform() != platform) throw IOException("分享链接跳转到了其他站点")
            if (++redirects > 10) throw IOException("分享链接跳转次数过多")
            if (stopAt(target.toString())) return HttpPage(target.toString(), "", 200)
        }
    }

    private fun request(url: HttpUrl, platform: Platform, headers: Map<String, String>, jar: PageCookies): Request {
        val wireUrl = baseUrl?.newBuilder()
            ?.encodedPath(baseUrl.encodedPath.trimEnd('/') + url.encodedPath)
            ?.encodedQuery(url.encodedQuery)?.fragment(null)?.build() ?: url
        val credentialsAllowed = url.allowsAccountHeaders(platform)
        val builder = Request.Builder().url(wireUrl)
            .header("User-Agent", USER_AGENT)
            .header("Accept-Encoding", "gzip, deflate")
        var account = ""
        try {
            for ((key, value) in headers) {
                when {
                    key.equals("Cookie", true) -> if (credentialsAllowed) account = value
                    key.equals("Host", true) || key.equals("Proxy-Authorization", true) -> Unit
                    key.equals("Authorization", true) && !credentialsAllowed -> Unit
                    else -> builder.header(key, value)
                }
            }
            val cookie = jar.header(url, account)
            if (cookie.isNotEmpty()) builder.header("Cookie", cookie)
        } catch (_: IllegalArgumentException) {
            throw IOException("平台请求头格式无效")
        }
        return builder.build()
    }

    private suspend fun readHop(request: Request, url: HttpUrl, readBody: Boolean, jar: PageCookies): Hop =
        suspendCancellableCoroutine { continuation ->
            val call = transport.newCall(request)
            continuation.invokeOnCancellation { call.cancel() }
            call.enqueue(object : Callback {
                override fun onFailure(call: Call, e: IOException) = continuation.resumeWithException(e)

                override fun onResponse(call: Call, response: Response) {
                    try {
                        val hop = response.use {
                            jar.save(url, it)
                            val location = if (it.isRedirect) {
                                it.header("Location") ?: throw IOException("平台返回了无效跳转")
                            } else null
                            val body = if (location == null && readBody) decode(it) else ""
                            Hop(HttpPage(url.toString(), body, it.code), location)
                        }
                        continuation.resume(hop)
                    } catch (e: IOException) {
                        continuation.resumeWithException(e)
                    }
                }
            })
        }

    private fun decode(response: Response): String {
        val body = response.body ?: return ""
        if (body.contentLength() > maxBodyBytes) throw IOException(TOO_LARGE)
        var bytes = body.byteStream().readBounded(maxBodyBytes)
        val encodings = response.headers.values("Content-Encoding").flatMap { it.split(',') }
        for (encoding in encodings.asReversed()) {
            bytes = when (encoding.trim().lowercase()) {
                "", "identity" -> bytes
                "gzip", "x-gzip" -> try {
                    GZIPInputStream(bytes.inputStream()).use { it.readBounded(maxBodyBytes) }
                } catch (e: IOException) {
                    if (e.message == TOO_LARGE) throw e
                    throw IOException("平台返回的 gzip 页面无效")
                }
                "deflate" -> inflate(bytes, maxBodyBytes)
                else -> throw IOException("不支持的平台页面压缩格式")
            }
        }
        return bytes.toString(body.contentType()?.charset() ?: Charsets.UTF_8)
    }

    fun failure(
        url: String, platform: Platform?, message: String, steps: List<String>, cookie: String, anonymous: Boolean = false
    ): ParseError {
        val status = if (cookie.isBlank()) "未配置" else "已配置"
        val detail = buildString {
            append("[平台] ").append(platform?.label ?: "未识别").append(" | Cookie: ").append(status)
            if (anonymous) append("（匿名游客票据）")
            for ((index, step) in steps.withIndex()) {
                append("\n[").append(index + 1).append("] ").append(redact(step, cookie))
            }
        }
        return ParseError(redact(url, cookie), platform?.id.orEmpty(), redact(message, cookie), detail)
    }
}

private fun InputStream.readBounded(limit: Int): ByteArray {
    val output = ByteArrayOutputStream()
    val buffer = ByteArray(8192)
    while (true) {
        val count = read(buffer)
        if (count < 0) return output.toByteArray()
        if (count > limit - output.size()) throw IOException(TOO_LARGE)
        output.write(buffer, 0, count)
    }
}

private fun inflate(input: ByteArray, limit: Int): ByteArray {
    // HTTP "deflate" is used for both zlib-wrapped and raw DEFLATE on these sites.
    for (raw in listOf(false, true)) {
        val decoder = Inflater(raw)
        try {
            decoder.setInput(input)
            val output = ByteArrayOutputStream()
            val buffer = ByteArray(8192)
            while (!decoder.finished()) {
                val count = decoder.inflate(buffer)
                if (count > limit - output.size()) throw IOException(TOO_LARGE)
                if (count == 0 && !decoder.finished()) throw DataFormatException()
                output.write(buffer, 0, count)
            }
            if (decoder.remaining != 0) throw DataFormatException()
            return output.toByteArray()
        } catch (_: DataFormatException) {
            if (raw) throw IOException("平台返回的 deflate 页面无效")
        } finally {
            decoder.end()
        }
    }
    throw IOException("平台返回的 deflate 页面无效")
}

private fun retryable(error: IOException): Boolean {
    val seen = mutableSetOf<Throwable>()
    var cause: Throwable? = error
    var transient = false
    while (cause != null && seen.add(cause)) {
        if (cause is SSLPeerUnverifiedException || cause is CertificateException) return false
        val message = cause.message.orEmpty().lowercase().replace('_', ' ')
        if ("certificate verify failed" in message || "pkix path" in message) return false
        if (cause is SocketTimeoutException || cause is EOFException || cause.javaClass.simpleName == "SSLEOFError" ||
            listOf("unexpected eof", "unexpected end of stream", "eof occurred", "connection reset",
                "connection aborted", "remote host terminated the handshake", "ssl peer shut down incorrectly")
                .any { it in message }) transient = true
        cause = cause.cause
    }
    return transient
}

private val cookieHeader = Regex(
    """(?im)b?["'](?:set-cookie|cookie)["']\s*[:,：=]\s*b?(?:"(?:\\.|[^"\\\r\n])*"|'(?:\\.|[^'\\\r\n])*')""" +
        """|(?<![\w-])["']?(?:set-cookie|cookie)["']?[ \t]*[:：=][^\r\n]*"""
)
private val knownCookie = Regex(
    """(?i)(?<![\w-])(?:buvid3|buvid4|buvid_fp|SESSDATA|bili_jct|DedeUserID(?:__ckMd5)?|CURRENT_FNVAL|sid_tt|sessionid(?:_ss)?|web_session|a1)["']?\s*[:=]\s*(?:"[^"]*"|'[^']*'|[^\s;&,}]+)"""
)
private val signedQuery = Regex("""(?i)([?&]xsec_token=)[^&#\s]*""")
private val publicSyntax = Regex(
    """(?im)\bHTTP(?:/\d(?:\.\d)?)?\s+[1-5]\d{2}\b|^\[\d+[.\]]""" +
        """|\bhttps?://(?:www\.)?bilibili\.com/[a-z]{2}(?:-[a-z0-9]{2,8})*(?=/)"""
)

internal fun redact(text: String, vararg cookies: String): String {
    val hidden = "[已隐藏]"
    val scrubbed = text.replace(cookieHeader, hidden).replace(knownCookie, hidden)
        .replace(signedQuery) { it.groupValues[1] + hidden }
    val secrets = mutableSetOf<String>()
    for (cookie in cookies.filter { it.isNotBlank() }) {
        secrets += cookie
        for (part in cookie.split(';')) {
            val value = part.substringAfter('=', "").trim().trim('"')
            if (value.isEmpty()) continue
            secrets += value
            secrets += URLEncoder.encode(value, "UTF-8").replace("+", "%20")
            try {
                secrets += URLDecoder.decode(value.replace("+", "%2B"), "UTF-8")
            } catch (_: IllegalArgumentException) {
                // A cookie containing a literal percent sign is valid.
            }
        }
    }
    if (secrets.isEmpty()) return scrubbed
    val alternatives = secrets.sortedByDescending { it.length }.map { secret ->
        val literal = Regex.escape(secret)
        if (secret.length <= 3) "(?<![\\w])$literal(?![\\w])" else literal
    }
    val structuralSpans = publicSyntax.findAll(scrubbed).map { it.range }.toList()
    return Regex(alternatives.joinToString("|"), RegexOption.IGNORE_CASE).replace(scrubbed) { match ->
        if (structuralSpans.any { match.range.first >= it.first && match.range.last <= it.last }) match.value else hidden
    }
}

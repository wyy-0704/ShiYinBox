package com.shiyinbox.app.parser

import com.shiyinbox.app.model.*
import kotlinx.coroutines.runBlocking
import okhttp3.HttpUrl
import okhttp3.OkHttpClient
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.SocketPolicy
import okio.Buffer
import org.junit.After
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test
import java.io.ByteArrayOutputStream
import java.io.EOFException
import java.io.IOException
import java.net.InetSocketAddress
import java.net.ProtocolException
import java.net.Proxy
import java.net.SocketException
import java.net.SocketTimeoutException
import java.util.concurrent.atomic.AtomicInteger
import java.util.zip.Deflater
import java.util.zip.DeflaterOutputStream
import java.util.zip.GZIPOutputStream
import javax.net.ssl.SSLHandshakeException
import javax.net.ssl.SSLPeerUnverifiedException

class CommonHttpTest {
    private val page = "https://www.bilibili.com/video/BV1Y11kzrEMd/"
    private lateinit var server: MockWebServer
    private lateinit var baseUrl: HttpUrl
    private lateinit var http: CommonHttp

    @Before fun start() {
        server = MockWebServer()
        baseUrl = server.startOnIpv4Loopback()
        http = CommonHttp(baseUrl = baseUrl, maxBodyBytes = 256)
    }

    @After fun stop() = server.shutdown()

    @Test fun directConnectionScopesAccountCookieOnEachRedirect() = runBlocking {
        val client = OkHttpClient.Builder()
            .proxy(Proxy(Proxy.Type.HTTP, InetSocketAddress.createUnresolved("invalid.invalid", 1234))).build()
        val direct = CommonHttp(client, baseUrl)
        server.enqueue(MockResponse().setResponseCode(302).addHeader("Location", page))
        server.enqueue(MockResponse().setResponseCode(307).addHeader("Location", "https://m.bilibili.com/end"))
        server.enqueue(MockResponse().setBody("完成"))
        val result = direct.get("https://b23.tv/short", mapOf("cookie" to "session=fixture"))
        assertEquals(HttpPage("https://m.bilibili.com/end", "完成", 200), result)
        assertNull(server.takeRequest().getHeader("Cookie"))
        repeat(2) { assertEquals("session=fixture", server.takeRequest().getHeader("Cookie")) }
    }

    @Test fun rejectsCrossSiteUserInfoAndPortBeforeRequestOrStopPredicate() = runBlocking {
        val forbidden = listOf("https://www.douyin.com/a", "https://bilibili.com.other.test/",
            "https://name:pass@www.bilibili.com/a", "https://www.bilibili.com:2345/a")
        for (location in forbidden) {
            server.enqueue(MockResponse().setResponseCode(302).addHeader("Location", location))
            val error = expectIo { http.resolve(page) { true } }
            assertTrue(error.message.orEmpty().contains("其他站点"))
        }
        assertEquals(forbidden.size, server.requestCount)
    }

    @Test fun relativeRedirectsCanStopBeforeFetchingVideo() = runBlocking {
        server.enqueue(MockResponse().setResponseCode(302).addHeader("Location", "/next"))
        server.enqueue(MockResponse().setResponseCode(302).addHeader("Location", page))
        val result = http.resolve("https://b23.tv/start") { "/video/" in it }
        assertEquals(page, result)
        assertEquals("/start", server.takeRequest().path)
        assertEquals("/next", server.takeRequest().path)
        assertEquals(2, server.requestCount)
    }

    @Test fun responseCookiesFollowRealOriginAndOnlyTheirOwnParse() = runBlocking {
        val first = http.session()
        server.enqueue(MockResponse().addHeader("Set-Cookie", "buvid3=guest; Domain=.bilibili.com; Path=/; Secure"))
        repeat(3) { server.enqueue(MockResponse()) }
        first.get(page)
        first.get("https://api.bilibili.com/x/player/playurl")
        first.get("http://api.bilibili.com/x/player/playurl")
        http.session().get("https://api.bilibili.com/x/player/playurl")
        assertNull(server.takeRequest().getHeader("Cookie"))
        assertEquals("buvid3=guest", server.takeRequest().getHeader("Cookie"))
        repeat(2) { assertNull(server.takeRequest().getHeader("Cookie")) }
    }

    @Test fun supportsGzipWrappedDeflateRawDeflateAndNestedCodings() = runBlocking {
        val body = "繁體中文音轨".toByteArray()
        val gzip = gzip(body)
        for ((coding, bytes) in listOf("GZip" to gzip, "deflate" to deflate(body),
            "deflate" to deflate(body, true), "gzip, deflate" to deflate(gzip))) {
            server.enqueue(compressed(coding, bytes))
            assertEquals(body.toString(Charsets.UTF_8), http.get(page).body)
        }
    }

    @Test fun limitsInputAndExpandedBodyAndRejectsTruncation() = runBlocking {
        server.enqueue(MockResponse().setChunkedBody(Buffer().write(ByteArray(257)), 23))
        assertTrue(expectIo { http.get(page) }.message.orEmpty().contains("上限"))
        val input = ByteArray(4096) { 'A'.code.toByte() }
        for ((coding, bytes) in listOf("gzip" to gzip(input), "deflate" to deflate(input, true))) {
            server.enqueue(compressed(coding, bytes))
            assertTrue(expectIo { http.get(page) }.message.orEmpty().contains("上限"))
        }
        val small = "只保留部分数据".toByteArray()
        for ((coding, bytes) in listOf("gzip" to gzip(small), "deflate" to deflate(small))) {
            server.enqueue(compressed(coding, bytes.copyOf(bytes.size - 3)))
            assertTrue(expectIo { http.get(page) }.message.orEmpty().contains("无效"))
        }
        assertEquals(5, server.requestCount)
    }

    @Test fun retriesTransientConnectionFailuresOnlyOnce() = runBlocking {
        val failures = listOf(EOFException(), SocketTimeoutException(),
            ProtocolException("unexpected end of stream"), SocketException("Connection reset"),
            SSLHandshakeException("remote host terminated the handshake"))
        for (failure in failures) {
            val attempts = AtomicInteger()
            val client = OkHttpClient.Builder().addInterceptor {
                if (attempts.incrementAndGet() == 1) throw failure
                it.proceed(it.request())
            }.build()
            server.enqueue(MockResponse().setBody("新响应"))
            assertEquals("新响应", CommonHttp(client, baseUrl).get(page).body)
            assertEquals(2, attempts.get())
        }
        val attempts = AtomicInteger()
        val alwaysFails = OkHttpClient.Builder().addInterceptor {
            attempts.incrementAndGet()
            throw SocketTimeoutException()
        }.build()
        assertTrue(expectIo { CommonHttp(alwaysFails, baseUrl).get(page) }.message.orEmpty().contains("已重试一次"))
        assertEquals(2, attempts.get())
    }

    @Test fun returnsHttpStatusForParsersAndDoesNotRetryCertificateErrors() = runBlocking {
        server.enqueue(MockResponse().setResponseCode(412).setBody("访问验证"))
        assertEquals(HttpPage(page, "访问验证", 412), http.get(page))
        val attempts = AtomicInteger()
        val noTrust = OkHttpClient.Builder().addInterceptor {
            attempts.incrementAndGet()
            throw SSLPeerUnverifiedException("unexpected EOF")
        }.build()
        expectIo { CommonHttp(noTrust, baseUrl).get(page) }
        assertEquals(1, attempts.get())
        assertEquals(1, server.requestCount)
    }

    @Test fun discardsPartialResponseAndRestartsGetOnce() = runBlocking {
        server.enqueue(MockResponse().setBody("incomplete-response").setSocketPolicy(SocketPolicy.DISCONNECT_DURING_RESPONSE_BODY))
        server.enqueue(MockResponse().setBody("complete"))
        assertEquals("complete", http.get(page).body)
        assertEquals(2, server.requestCount)
    }

    @Test fun diagnosticsKeepOnlyCredentialStatusAndRedactEchoedSecrets() {
        val cookie = "custom=private%2Fvalue; SESSDATA=user-session"
        val steps = listOf("响应: private/value，HTTP 412", "Cookie: $cookie",
            "字典 'set-cookie': 'server-only=private'", "查询 private%252Fvalue")
        val error = http.failure(page, Platform.BILIBILI, "SESSDATA=user-session", steps, cookie, true)
        assertTrue(error.detail.contains("已配置（匿名游客票据）"))
        assertTrue(error.detail.contains("HTTP 412"))
        assertTrue(error.detail.contains("[4]"))
        for (secret in listOf("private", "SESSDATA", "user-session", "server-only")) {
            assertFalse(error.toString().contains(secret))
        }
        assertTrue(http.failure(page, Platform.BILIBILI, "", emptyList(), "").detail.contains("未配置"))
    }

    @Test fun redactionKeepsStatusAndLocaleWhileHidingIdenticalEchoAndShareTokens() {
        val cookie = "flag=412; lang=zh-Hans; preference=1"
        val source = "https://www.bilibili.com/zh-Hans/video/BV1Y11kzrEMd/"
        assertEquals(source, redact(source, cookie))
        assertEquals("[1. 网页] HTTP 412  | [已隐藏] / [已隐藏]",
            redact("[1. 网页] HTTP 412  | 412 / 1", cookie))
        assertEquals("{[已隐藏], 'status': 403}", redact("{'Cookie': 'new=server-only', 'status': 403}"))
        assertEquals("https://xhslink.com/a?xsec_token=[已隐藏]&a=b",
            redact("https://xhslink.com/a?xsec_token=private%2Bshare&a=b"))
    }

    private suspend fun expectIo(block: suspend () -> Unit): IOException = try {
        block()
        throw AssertionError("预期请求失败")
    } catch (exception: IOException) {
        exception
    }

    private fun compressed(coding: String, bytes: ByteArray) =
        MockResponse().addHeader("Content-Encoding", coding).setBody(Buffer().write(bytes))

    private fun gzip(input: ByteArray): ByteArray = ByteArrayOutputStream().also { out ->
        GZIPOutputStream(out).use { it.write(input) }
    }.toByteArray()

    private fun deflate(input: ByteArray, raw: Boolean = false): ByteArray {
        val compressor = Deflater(Deflater.DEFAULT_COMPRESSION, raw)
        try {
            return ByteArrayOutputStream().also { out ->
                DeflaterOutputStream(out, compressor).use { it.write(input) }
            }.toByteArray()
        } finally {
            compressor.end()
        }
    }
}

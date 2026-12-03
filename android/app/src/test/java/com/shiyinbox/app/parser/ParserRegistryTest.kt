package com.shiyinbox.app.parser

import com.shiyinbox.app.model.*
import kotlinx.coroutines.runBlocking
import okhttp3.OkHttpClient
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import org.junit.Assert.*
import org.junit.Test

class ParserRegistryTest {
    private val bv = "BV1xx411c7DL"
    private val localized = "https://www.bilibili.com/zh-Hans/video/$bv/?p=2"
    private val dy = "https://www.douyin.com/video/12345"

    @Test fun mixedChineseShareKeepsOrderAndSignedVersionOfRepeatedNote() {
        val signed = "https://www.xiaohongshu.com/explore/abc123?xsec_token=t%2B%2F%3D&copy_link=1"
        val text = "复制打开【抖音】v.douyin.com/A1b/，看现场！" +
            "小红书（rednote.com/discovery/item/abc123）。B站：${localized}中文介绍；" +
            "还有 $bv 和 b23.tv/Ab9。重复：$signed，https://v.douyin.com/A1b/。"
        assertEquals(listOf("https://v.douyin.com/A1b/", signed, localized, "https://b23.tv/Ab9"),
            ParserRegistry.extractUrls(text.replace("&copy", "&amp;copy")))
    }

    @Test fun recognisesAliasesAndDoesNotAlterEscapedQueryValues() {
        val sources = listOf("bili2233.cn/abc", "iesdouyin.com/share/video/12", "xhslink.com/o/q1",
            "rednote.com/explore/n1?xsec_token=A%2Bz+X%3D", "bilibili.com/video/$bv")
        assertEquals(sources.map { "https://$it" }, ParserRegistry.extractUrls(sources.joinToString("；")))
        assertEquals(listOf("https://www.bilibili.com/video/$bv"), ParserRegistry.extractUrls("听听$bv！"))
        assertEquals(listOf(dy), ParserRegistry.extractUrls("$dy；https://iesdouyin.com/share/video/12345"))
    }

    @Test fun rejectsDeceptiveHostsNestedLinksAndPartialNumbers() {
        val text = "https://example.com/$bv https://b23.tv.evil.example/a " +
            "https://b23.tv@evil.test/a https://evil.test@b23.tv/a b23.tv:999/abc " +
            "https://www.bilibili.com:8080/video/$bv https://evil.example/?u=$dy " +
            "notb23.tv/a ftp://b23.tv/a prefix$bv ${bv}suffix"
        assertTrue(ParserRegistry.extractUrls(text).isEmpty())
    }

    @Test fun explicitSingleAndEmptyInputErrorsDoNotMakeRequests() = runBlocking {
        MockWebServer().use { server ->
            val engine = ParserRegistry.engine(OkHttpClient(), server.startOnIpv4Loopback())
            assertTrue(engine.parseSingle("$dy；$bv", emptyMap()).errors.single().message.contains("单条"))
            assertTrue(engine.parseText("未含链接的分享", emptyMap()).errors.single().message.contains("未识别"))
            val badCookie = "sid=private-token\r\nInjected: other-private-token"
            val error = engine.parseSingle(dy, mapOf("douyin" to badCookie)).errors.single()
            assertEquals(Platform.DOUYIN.id, error.platform)
            assertFalse(error.detail.contains("private-token"))
            assertEquals(0, server.requestCount)
        }
    }

    @Test fun batchPreservesSourceOrderAndReturnsPartialSuccess() = runBlocking {
        MockWebServer().use { server ->
            server.dispatcher = object : Dispatcher() {
                override fun dispatch(request: RecordedRequest): MockResponse {
                    return when (request.path?.substringBefore('?')) {
                        "/video/12345", "/video/98765" -> MockResponse().setBody(
                            """<meta property="og:title" content="录音"><meta property="og:video" content="https://media.test/clip.mp4">"""
                        )
                        "/explore/abc" -> MockResponse().setResponseCode(403)
                        else -> MockResponse().setResponseCode(404)
                    }
                }
            }
            val engine = ParserRegistry.engine(OkHttpClient(), server.startOnIpv4Loopback())
            val notes = "https://www.xiaohongshu.com/explore/abc?xsec_token=s%2Bt"
            val dy2 = dy.replace("12345", "98765")
            val result = engine.parseText("$dy、$notes、$dy2、$dy", mapOf(
                "douyin" to "sessionid=one-fixture", "xiaohongshu" to "web_session=other-fixture"
            ))
            assertEquals(listOf(dy, dy2), result.items.map { it.sourceUrl })
            assertEquals(Platform.XIAOHONGSHU.id, result.errors.single().platform)
            assertFalse(result.errors.single().detail.contains("other-fixture"))
            val requests = List(3) { server.takeRequest() }.associate { it.path to it.getHeader("Cookie") }
            assertEquals("sessionid=one-fixture", requests["/video/12345"])
            assertEquals("web_session=other-fixture", requests["/explore/abc?xsec_token=s%2Bt"])
        }
    }
}

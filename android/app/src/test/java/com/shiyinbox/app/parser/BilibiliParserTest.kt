package com.shiyinbox.app.parser

import com.shiyinbox.app.model.*
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.runBlocking
import okhttp3.OkHttpClient
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import org.junit.After
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test
import java.util.concurrent.TimeUnit

class BilibiliParserTest {
    private val bv = "BV1ab411c7XY"
    private val second = "BV1cd411c7XY"
    private val cookie = mapOf("bilibili" to "buvid3=existing")
    private val server = MockWebServer()
    private lateinit var parser: ParserEngine

    @Before fun start() {
        val baseUrl = server.startOnIpv4Loopback()
        parser = ParserRegistry.engine(OkHttpClient.Builder().readTimeout(2, TimeUnit.SECONDS).build(), baseUrl)
    }

    @After fun stop() = server.shutdown()

    private fun enqueue(data: String) = server.enqueue(MockResponse().setBody("""{"code":0,"data":$data}"""))
    private fun view(id: String = bv) = enqueue("""{"bvid":"$id","title":"录音","duration":45,"cid":71}""")
    private fun play(url: String = "https://cdn.example/track.m4a") = enqueue("""{"dash":{"audio":[{"baseUrl":"$url"}]}}""")
    private fun requests() = (1..server.requestCount).map { requireNotNull(server.takeRequest(1, TimeUnit.SECONDS)) }

    @Test fun anonymousLocalizedVideoCachesTicketAndParsesEveryPart() = runBlocking {
        val metadata = """{"bvid":"$bv","title":"夏日音乐会","owner":{"name":"录音师"},"pic":"//i.example/cover",
            "desc":"00：00 序曲\n[00:12] 第一首\n00:12 重复\n00:99 无效\n02:00 越界",
            "pages":[{"cid":11,"page":1,"part":"上半场","duration":61},{"cid":22,"page":2,"part":"下半场","duration":30}]}"""
        val hiRes = """{"timelength":60500,"dash":{"audio":[{"id":30280,"baseUrl":"https://cdn.example/aac"}],
            "flac":{"audio":{"id":30251,"base_url":"https://cdn.example/flac",
            "backupUrl":["https://cdn.example/flac","//mirror.example/f"],"backup_url":["https://mirror.example/f","bad"]}}}}"""
        val full = """{"durl":[{"url":"https://cdn.example/whole.mp4"}]}"""
        enqueue("""{"b_3":"guest+three=","b_4":"guest/four="}""")
        repeat(2) {
            enqueue(metadata)
            enqueue(hiRes)
            enqueue(full)
        }
        val share = "【现场回放】https://www.bilibili.com/zh-Hans/video/$bv/?p=2 复制到哔哩哔哩"
        for (cookies in listOf(emptyMap(), mapOf("bilibili" to "SESSDATA=account-123; buvid4=stale"))) {
            val result = parser.parseText(share, cookies)
            assertEquals(emptyList<ParseError>(), result.errors)
            val (first, last) = result.items
            assertEquals(listOf("上半场", "下半场"), result.items.map { it.title })
            assertEquals(listOf("夏日音乐会", "夏日音乐会"), result.items.map { it.groupTitle })
            assertEquals(listOf("$bv-11", "$bv-22"), result.items.map { it.id })
            assertEquals("录音师", first.author)
            assertEquals("https://i.example/cover", first.coverUrl)
            assertEquals(Platform.BILIBILI, first.platform)
            assertEquals("https://cdn.example/flac", first.streamUrl)
            assertEquals(listOf("https://mirror.example/f"), first.streamBackups)
            assertEquals("https://cdn.example/whole.mp4", last.streamUrl)
            assertEquals(listOf(ChapterItem("序曲", 0.0, 12.0), ChapterItem("第一首", 12.0, 60.5)), first.chapters)
            assertTrue(last.chapters.isEmpty())
            assertTrue(first.sourceUrl.endsWith("?p=1"))
            assertTrue(last.sourceUrl.endsWith("?p=2"))
            assertEquals(first.sourceUrl, first.headers["Referer"])
            assertTrue(first.headers["Cookie"].isNullOrEmpty())
        }
        val calls = requests()
        assertEquals(listOf("spi","view","playurl","playurl","view","playurl","playurl"),
            calls.map { it.requestUrl!!.pathSegments.last() })
        assertNull(calls.first().getHeader("Cookie"))
        for ((i, call) in calls.drop(1).withIndex()) {
            val header = call.getHeader("Cookie").orEmpty()
            assertTrue(header.contains("buvid3=guest+three=") && header.contains("buvid4=guest/four="))
            assertTrue(header.contains("CURRENT_FNVAL=4048"))
            assertEquals(i >= 3, header.contains("SESSDATA=account-123"))
            assertFalse(header.contains("stale"))
            val url = call.requestUrl!!
            assertEquals(bv, url.queryParameter("bvid"))
            if (url.pathSegments.last() == "playurl") {
                assertEquals("4048", url.queryParameter("fnval"))
                assertEquals("127", url.queryParameter("qn"))
                assertEquals("1", url.queryParameter("fourk"))
            }
        }
    }

    @Test fun shortLinkStopsAtLocalizedVideoWithoutFetchingLandingPage() = runBlocking {
        server.enqueue(MockResponse().setResponseCode(302).addHeader("Location", "https://www.bilibili.com/zh-Hans/video/$bv/"))
        view()
        play()
        val result = parser.parseSingle("https://bili2233.cn/example", cookie)
        assertTrue(result.errors.toString(), result.errors.isEmpty())
        assertEquals("录音", result.items.single().title)
        val calls = requests()
        assertEquals(listOf("/example","/x/web-interface/view","/x/player/playurl"), calls.map { it.requestUrl!!.encodedPath })
        assertNull(calls.first().getHeader("Cookie"))
        assertEquals("buvid3=existing", calls.last().getHeader("Cookie"))
    }

    @Test fun webStateRecoversFailedViewAndSharesResponseCookieWithNextPart() = runBlocking {
        server.enqueue(MockResponse().setResponseCode(503)) // SPI fails without poisoning the cache.
        server.enqueue(MockResponse().setResponseCode(503))
        server.enqueue(MockResponse().addHeader("Set-Cookie", "buvid3=web-device; Domain=.bilibili.com; Path=/; Secure").setBody(
            """<script>window.__INITIAL_STATE__ = {"videoData":{"bvid":"$bv","title":"现场 }; 测试","pages":[
                {"cid":11,"part":"A"},{"cid":22,"part":"B"}]}};(function(){})()</script>
                <script>window.__playinfo__={"data":{"dash":{"audio":[{"baseUrl":"https://cdn.example/part1"}]}}};</script>"""
        ))
        play("https://cdn.example/part2")
        val result = parser.parseSingle(bv, emptyMap())
        assertTrue(result.errors.toString(), result.errors.isEmpty())
        assertEquals(listOf("https://cdn.example/part1", "https://cdn.example/part2"), result.items.map { it.streamUrl })
        assertEquals("现场 }; 测试", result.items[0].groupTitle)
        val calls = requests()
        assertEquals("22", calls.last().requestUrl!!.queryParameter("cid"))
        assertEquals("buvid3=web-device", calls.last().getHeader("Cookie"))
    }

    @Test fun webpageRecoversPlayurlWithoutAcceptingSegmentAsFullTrack() = runBlocking {
        view()
        repeat(2) { enqueue("""{"durl":[{"url":"https://cdn.example/fragment1"},{"url":"https://cdn.example/fragment2"}]}""") }
        server.enqueue(MockResponse().setBody(
            """<script>window.__playinfo__={"data":{"dash":{"audio":[
               {"id":30216,"baseUrl":"https://cdn.example/low"},{"id":30280,"backupUrl":["//cdn.example/high"]}]}}};</script>"""
        ))
        val result = parser.parseSingle(bv, cookie)
        assertTrue(result.errors.toString(), result.errors.isEmpty())
        assertEquals("https://cdn.example/high", result.items.single().streamUrl)
    }

    @Test fun riskErrorPreservesSuccessfulPartsAndRedactsSuppliedAndAnonymousCredentials() = runBlocking {
        enqueue("""{"b_3":"secret-device-three","b_4":"secret-device-four"}""")
        enqueue("""{"bvid":"$bv","title":"多 P","pages":[{"cid":11},{"cid":22},{"cid":33}]}""")
        play()
        server.enqueue(MockResponse().setBody("""{"code":-352,"message":"SESSDATA=private-account secret-device-three"}"""))
        server.enqueue(MockResponse().setResponseCode(412).setBody("secret-device-four"))
        val result = parser.parseSingle(bv, mapOf("bilibili" to "SESSDATA=private-account"))
        assertEquals(1, result.items.size)
        val error = result.errors.single()
        assertTrue(error.message.contains("限制访问"))
        listOf("已配置", "匿名游客票据", "P2", "playurl", "网页").forEach { assertTrue(error.detail, it in error.detail) }
        listOf("private-account", "secret-device-three", "secret-device-four").forEach { assertFalse(it in error.toString()) }
        assertEquals(5, server.requestCount)
    }

    @Test fun malformedSpiTokensAreNotCached() = runBlocking {
        enqueue("""{"b_3":"bad;header","b_4":"four"}""")
        view()
        play()
        enqueue("""{"b_3":"new-three","b_4":"new-four"}""")
        view()
        play()
        repeat(2) { assertTrue(parser.parseSingle(bv, emptyMap()).errors.isEmpty()) }
        val calls = requests()
        assertNull(calls[1].getHeader("Cookie"))
        assertTrue(calls[4].getHeader("Cookie")!!.contains("buvid3=new-three"))
    }

    @Test fun simultaneousAccountsShareOnlyTheAnonymousTicket() = runBlocking {
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                val data = when (request.requestUrl!!.encodedPath) {
                    "/x/frontend/finger/spi" -> """{"b_3":"device3","b_4":"device4"}"""
                    "/x/web-interface/view" -> """{"bvid":"$bv","cid":7,"title":"双请求"}"""
                    "/x/player/playurl" -> """{"dash":{"audio":[{"baseUrl":"https://cdn.example/track"}]}}"""
                    else -> return MockResponse().setResponseCode(404)
                }
                return MockResponse().setBody("""{"data":$data}""")
            }
        }
        val accounts = listOf("accountA", "accountB")
        val results = accounts.map { async { parser.parseSingle(bv, mapOf("bilibili" to "SESSDATA=$it")) } }.awaitAll()
        assertTrue(results.all { it.errors.isEmpty() && it.items.size == 1 })
        val calls = requests()
        assertEquals(1, calls.count { it.requestUrl!!.encodedPath.endsWith("/spi") })
        for (path in listOf("/view", "/playurl")) {
            val sent = calls.filter { it.requestUrl!!.encodedPath.endsWith(path) }.map { it.getHeader("Cookie").orEmpty() }
            assertEquals(accounts.map { "SESSDATA=$it; buvid3=device3; buvid4=device4; CURRENT_FNVAL=4048" }.toSet(), sent.toSet())
        }
    }

    @Test fun favoriteDeduplicatesPublicVideosAndKeepsPartialResults() = runBlocking {
        enqueue("""{"info":{"title":"公开歌单"},"has_more":true,"medias":[{"bvid":"$bv"},{"bvid":"$bv"},{"bvid":"$second","type":12}]}""")
        view()
        play()
        server.enqueue(MockResponse().setBody("""{"code":-404}"""))
        val result = parser.parseSingle("https://space.bilibili.com/88/favlist?fid=76", cookie)
        assertEquals("公开歌单", result.items.single().groupTitle)
        assertTrue(result.errors.single().message.contains("2"))
        val calls = requests()
        assertEquals("76", calls.first().requestUrl!!.queryParameter("media_id"))
        assertEquals("2", calls.last().requestUrl!!.queryParameter("pn"))
    }

    @Test fun seasonPaginatesAndSeriesReadsListName() = runBlocking {
        enqueue("""{"meta":{"name":"录音集"},"page":{"total":2,"page_size":1},"archives":[{"bvid":"$bv"}]}""")
        view()
        play()
        enqueue("""{"meta":{"name":"录音集"},"page":{"total":2,"page_size":1},"archives":[{"bvid":"$second"}]}""")
        view(second)
        play()
        val season = parser.parseSingle("https://space.bilibili.com/88/lists/76?type=season", cookie)
        assertTrue(season.errors.toString(), season.errors.isEmpty())
        assertEquals(listOf("录音集","录音集"), season.items.map { it.groupTitle })
        enqueue("""{"meta":{"name":"公开系列"}}""")
        enqueue("""{"page":{"total":1},"archives":[{"bvid":"$bv"}]}""")
        view()
        play()
        val series = parser.parseSingle("https://space.bilibili.com/88/channel/seriesdetail?sid=76", cookie)
        assertTrue(series.errors.toString(), series.errors.isEmpty())
        assertEquals("公开系列", series.items.single().groupTitle)
        val calls = requests()
        assertEquals("2", calls[3].requestUrl!!.queryParameter("page_num"))
        assertEquals("76", calls[7].requestUrl!!.queryParameter("series_id"))
    }

    @Test fun chaptersAcceptHoursAndRejectDuplicatesOrInvalidSeconds() {
        val desc = "简介 03:20\n【1:00:00】 安可<br>00：00 开场\n03:21 - 第二首\n03:21 重复\n1:65:00 无效\n62:00 越界"
        assertEquals(listOf(ChapterItem("开场", 0.0, 201.0), ChapterItem("第二首", 201.0, 3600.0),
            ChapterItem("安可", 3600.0, 3700.0)), parseChapters(desc, 3700.0))
    }
}

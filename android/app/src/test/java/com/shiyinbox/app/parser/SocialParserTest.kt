package com.shiyinbox.app.parser

import com.shiyinbox.app.model.*
import kotlinx.coroutines.runBlocking
import okhttp3.OkHttpClient
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test
import java.net.URLEncoder

class SocialParserTest {
    private val server = MockWebServer()
    private val client = OkHttpClient()
    private lateinit var engine: ParserEngine

    @Before fun start() {
        engine = ParserRegistry.engine(client, server.startOnIpv4Loopback())
    }
    @After fun stop() = server.shutdown()

    @Test fun douyinShortLinkFindsRequestedMixAndScopesVodCookie() = runBlocking {
        val target = "https://www.iesdouyin.com/share/video/12345/"
        server.enqueue(MockResponse().setResponseCode(302).setHeader("Location", target))
        server.enqueue(MockResponse().setBody("""
            <script>window._ROUTER_DATA = {"loaderData":{"video_(id)/page":{"videoInfoRes":{"item_list":[
              {"aweme_id":"777","video":{"play_addr":"https://vod.test/recommended.mp4"}},
              {"aweme_id":"12345","desc":"现场收音","author":{"nickname":"听风"},
               "video":{"duration":12750,"cover":{"url_list":["//img.test/cover.jpg"]},
                        "play_addr":{"url_list":["https://vod.test/full.mp4"]},
                        "bit_rate_audio":[{"audio_meta":{"bitrate":64000,"url_list":["https://v.douyinvod.com/low.m4a"]}},
                                          {"audio_meta":{"bitrate":192000,"url_list":{"main_url":"https://v.douyinvod.com/best.m4a",
                                            "backup_url":["https://v2.douyinvod.com/best.m4a","https://outside.test/best.m4a"]}}}]}}
            ]}}}};</script>
        """.trimIndent()))
        val result = engine.parseSingle("https://v.douyin.com/abc/", mapOf("douyin" to "sessionid=web; sid_tt=player"))
        assertTrue(result.errors.toString(), result.errors.isEmpty())
        val track = result.items.single()
        assertEquals(Platform.DOUYIN, track.platform)
        assertEquals("现场收音", track.title)
        assertEquals("听风", track.author)
        assertEquals("https://img.test/cover.jpg", track.coverUrl)
        assertEquals(12.75, track.durationSec, 0.0001)
        assertEquals("https://www.douyin.com/video/12345", track.sourceUrl)
        assertEquals("https://v.douyinvod.com/best.m4a", track.streamUrl)
        assertEquals(listOf("https://v2.douyinvod.com/best.m4a"), track.streamBackups)
        assertEquals("sid_tt=player", track.headers["Cookie"])
        assertEquals("/abc/", server.takeRequest().path)
        assertEquals("/share/video/12345/", server.takeRequest().path)
    }

    @Test fun douyinEncodedStateSkipsWatermarkedMirrorsAndKeepsNarration() = runBlocking {
        val json = """{"awemeDetail":{"awemeId":"12","desc":"A+B","music":{"playUrl":"https://vod.test/song.mp3"},
            "video":{"playAddr":{"urlList":["https://vod.test/playwm/clip","https://vod.test/a?wm=1",
            "https://play.douyin.com/full.mp4?token=a+b","https://vod.test/backup.mp4"]}}}}"""
        val encoded = URLEncoder.encode(json, "UTF-8").replace("+", "%20")
        server.enqueue(MockResponse().setBody("""<script id='RENDER_DATA' type='application/json'>$encoded</script>"""))
        val track = engine.parseSingle("https://www.douyin.com/video/12", mapOf("douyin" to "sessionid=web")).items.single()
        assertEquals("A+B", track.title)
        assertEquals("https://play.douyin.com/full.mp4?token=a+b", track.streamUrl)
        assertTrue(track.streamBackups.isEmpty())
        assertEquals("sessionid=web", track.headers["Cookie"])
    }

    @Test fun douyinSlidesCanUseMusicTrack() = runBlocking {
        server.enqueue(MockResponse().setBody("""
            <script type="application/json">{"aweme_id":"123","images":[{"url_list":["//img.test/i"]}],
                "music":{"play_url":{"url_list":["https://cdn.test/song.mp3"]},"duration":20}}</script>
        """.trimIndent()))
        val track = engine.parseSingle("https://www.douyin.com/slides/123", emptyMap()).items.single()
        assertEquals("https://cdn.test/song.mp3", track.streamUrl)
        assertEquals("https://www.douyin.com/note/123", track.sourceUrl)
        assertEquals("https://img.test/i", track.coverUrl)
        assertEquals(20.0, track.durationSec, 0.001)
    }

    @Test fun xhsShortLinkRetainsSignedUrlAndPrefersAudio() = runBlocking {
        val target = "https://www.xiaohongshu.com/explore/abc123?xsec_token=A%2BB"
        server.enqueue(MockResponse().setResponseCode(302).setHeader("Location", target))
        server.enqueue(MockResponse().setBody("""
            <script>window.__INITIAL_STATE__ = {"note":{"noteDetailMap":{
                "other":{"note":{"video":{"media":{"audio":{"url":"https://cdn.test/wrong"}}}}},
                "abc123":{"note":{"noteId":"abc123","title":"undefined 的钟声","user":{"nickName":"小雨"},
                  "imageList":[{"infoList":[{"url":"https://img.test/cover.jpg"}]}],
                  "video":{"media":{"stream":{
                    "h264":[{"masterUrl":"https://cdn.test/mux.mp4","avgBitrate":1000000,"duration":63900}],
                    "audio":[{"url":"https://cdn.test/silent.mp4","audioCodec":"none","avgBitrate":999999},
                             {"masterUrl":"https://cdn.test/a.m4a","backupUrls":["https://cdn2.test/a.m4a"],"audioBitrate":192000}]
                  }}}}}}},"optional":undefined};window.unrelated=true;</script>
        """.trimIndent()))
        val track = engine.parseSingle("https://xhslink.com/o/abc", mapOf("xiaohongshu" to "web_session=private")).items.single()
        assertEquals(Platform.XIAOHONGSHU, track.platform)
        assertEquals(target, track.sourceUrl)
        assertEquals("undefined 的钟声", track.title)
        assertEquals("小雨", track.author)
        assertEquals("https://img.test/cover.jpg", track.coverUrl)
        assertEquals(63.9, track.durationSec, 0.0001)
        assertEquals("https://cdn.test/a.m4a", track.streamUrl)
        assertEquals(listOf("https://cdn2.test/a.m4a"), track.streamBackups)
        assertTrue(track.headers["Cookie"].isNullOrEmpty())
        assertEquals("/o/abc", server.takeRequest().path)
        assertEquals("/explore/abc123?xsec_token=A%2BB", server.takeRequest().path)
    }

    @Test fun xhsMobileStateUsesNoteDataAndDetectsSilentPictureNotes() = runBlocking {
        val url = "https://www.rednote.com/discovery/item/abc"
        server.enqueue(MockResponse().setBody("""
            <script>window.__INITIAL_STATE__={"noteData":{"data":{"noteData":{"id":"abc","desc":"第一行\n第二行",
                "video":{"media":{"stream":{"h265":[{"masterUrl":"https://cdn.test/full.mp4"}]}}}}}}}</script>
        """.trimIndent()))
        val track = engine.parseSingle(url, emptyMap()).items.single()
        assertEquals("第一行", track.title)
        assertEquals("https://cdn.test/full.mp4", track.streamUrl)
        server.enqueue(MockResponse().setBody("""
            <script>window.__INITIAL_STATE__={"noteData":{"data":{"noteData":{"id":"abc","type":"normal"}}}}</script>
        """.trimIndent()))
        val result = engine.parseSingle(url, emptyMap())
        assertTrue(result.errors.single().message.contains("图文笔记"))
    }

    @Test fun bothPlatformsReadOpenGraphAndIgnoreDormantCaptchaCode() = runBlocking {
        val markup = """
            <script src="/captcha.js"></script>
            <meta content="鸟鸣 &amp; 雨" property="og:title"><meta name='author' content='记录者'>
            <meta property="og:image" content="//img.test/bird"><meta property="og:video:duration" content="24.5">
            <meta property="og:video" content="https://cdn.test/bird.mp4?a=1&amp;b=2">
        """.trimIndent()
        for (url in listOf("https://www.douyin.com/video/999", "https://www.xiaohongshu.com/explore/999")) {
            server.enqueue(MockResponse().setBody(markup))
            val track = engine.parseSingle(url, emptyMap()).items.single()
            assertEquals("鸟鸣 & 雨", track.title)
            assertEquals("记录者", track.author)
            assertEquals("https://img.test/bird", track.coverUrl)
            assertEquals("https://cdn.test/bird.mp4?a=1&b=2", track.streamUrl)
            assertEquals(24.5, track.durationSec, 0.001)
        }
    }

    @Test fun bothPlatformsReportChallengeWithoutReflectingSecrets() = runBlocking {
        val cookie = "sessionid=secret-session-value; token=unrelated-secret"
        for ((platform, page, status) in listOf(
            Triple("douyin", "https://www.douyin.com/video/12", 200),
            Triple("xiaohongshu", "https://www.xiaohongshu.com/explore/abc?xsec_token=share-secret", 461)
        )) {
            server.enqueue(MockResponse().setResponseCode(status).setBody("<title>访问安全验证</title><p>$cookie</p>"))
            val result = engine.parseSingle(page, mapOf(platform to cookie))
            assertTrue(result.items.isEmpty())
            val error = result.errors.single()
            assertTrue(error.message.contains("风控"))
            assertTrue(error.detail.contains("已配置"))
            assertTrue(error.detail.contains("[分享网页]"))
            assertTrue(error.detail.contains("[访问验证]"))
            for (secret in listOf("secret-session-value", "unrelated-secret", "share-secret")) {
                assertFalse(error.toString().contains(secret))
            }
        }
    }

    @Test fun challengePageWithGenericOpenGraphDoesNotReturnPromotionalVideo() = runBlocking {
        server.enqueue(MockResponse().setBody("""
            <title>小红书安全验证</title><meta property="og:title" content="小红书">
            <meta property="og:video" content="https://cdn.test/advert.mp4">
        """.trimIndent()))
        val result = engine.parseSingle("https://www.xiaohongshu.com/explore/abc", emptyMap())
        assertTrue(result.items.isEmpty())
        assertTrue(result.errors.single().message.contains("风控"))
        assertTrue(result.errors.single().detail.contains("未配置"))
    }

    @Test fun scriptOnlyChallengeIsReportedButValidPostWithWidgetStillPlays() = runBlocking {
        val url = "https://www.douyin.com/video/555"
        val widget = """<script src="https://auth.douyin.com/verifycenter/widget.js"></script>"""
        server.enqueue(MockResponse().setBody(widget))
        val blocked = engine.parseSingle(url, emptyMap())
        assertTrue(blocked.errors.single().message.contains("风控"))
        server.enqueue(MockResponse().setBody(widget + """
            <script type="application/json">{"aweme_id":"555","desc":"验证码的故事",
                "video":{"play_addr":"https://cdn.test/story.mp4"}}</script>
        """.trimIndent()))
        assertEquals("https://cdn.test/story.mp4", engine.parseSingle(url, emptyMap()).items.single().streamUrl)
    }
}

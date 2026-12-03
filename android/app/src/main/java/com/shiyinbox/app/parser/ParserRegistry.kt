package com.shiyinbox.app.parser

import com.shiyinbox.app.model.*
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.sync.Semaphore
import kotlinx.coroutines.sync.withPermit
import kotlinx.coroutines.withContext
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.OkHttpClient

object ParserRegistry {
    private val default by lazy { ParserEngine(CommonHttp()) }

    fun extractUrls(rawText: String): List<String> = UrlExtractor.extract(rawText)

    suspend fun parseText(rawText: String, cookies: Map<String, String>): ParseResult =
        default.parseText(rawText, cookies)

    suspend fun parseSingle(url: String, cookies: Map<String, String>): ParseResult =
        default.parseSingle(url, cookies)

    internal fun engine(client: OkHttpClient, baseUrl: HttpUrl? = null): ParserEngine =
        ParserEngine(CommonHttp(client, baseUrl))
}

internal class ParserEngine(private val http: CommonHttp) {
    private val bilibili = BilibiliParser(http)
    private val douyin = DouyinParser(http)
    private val xiaohongshu = XiaohongshuParser(http)
    private val slots = Semaphore(3)

    suspend fun parseText(rawText: String, cookies: Map<String, String>): ParseResult = coroutineScope {
        val urls = UrlExtractor.extract(rawText)
        if (urls.isEmpty()) return@coroutineScope inputError(false)
        val results = urls.map { url -> async { dispatch(url, cookies) } }.awaitAll()
        ParseResult(results.flatMap { it.items }, results.flatMap { it.errors })
    }

    suspend fun parseSingle(url: String, cookies: Map<String, String>): ParseResult {
        val urls = UrlExtractor.extract(url)
        return if (urls.size == 1) dispatch(urls.single(), cookies) else inputError(urls.isNotEmpty())
    }

    private fun inputError(multiple: Boolean): ParseResult {
        val message = if (multiple) "请传入单条分享链接" else "未识别到支持的分享链接或 BV 号"
        return ParseResult(emptyList(), listOf(http.failure("", null, message, listOf("[提取链接] $message"), "")))
    }

    private suspend fun dispatch(url: String, cookies: Map<String, String>): ParseResult {
        val platform = platformOfHost(url.toHttpUrl().host) ?: return inputError(false)
        val cookie = cookies[platform.id].orEmpty()
        fun fail(message: String, step: String) = ParseResult(
            emptyList(), listOf(http.failure(url, platform, message, listOf(step), cookie))
        )
        if (cookie.any { it.code !in 32..126 && it != '\t' }) {
            return fail("Cookie 格式无效，请使用单行浏览器 Cookie", "[读取设置] Cookie 含无效字符")
        }
        return slots.withPermit {
            try {
                withContext(Dispatchers.IO) {
                    when (platform) {
                        Platform.BILIBILI -> bilibili.parse(url, cookie)
                        Platform.DOUYIN -> douyin.parse(url, cookie)
                        Platform.XIAOHONGSHU -> xiaohongshu.parse(url, cookie)
                    }
                }
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (_: Exception) {
                fail("平台解析失败，请稍后重试", "[平台解析] 未能读取平台响应")
            }
        }
    }
}

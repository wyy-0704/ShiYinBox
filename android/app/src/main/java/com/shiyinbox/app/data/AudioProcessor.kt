package com.shiyinbox.app.data

import android.content.ContentValues
import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.media.MediaScannerConnection
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.provider.MediaStore
import androidx.documentfile.provider.DocumentFile
import com.arthenica.ffmpegkit.FFmpegKit
import com.arthenica.ffmpegkit.ReturnCode
import com.shiyinbox.app.model.AppConfig
import com.shiyinbox.app.model.AudioFormat
import com.shiyinbox.app.model.DownloadRequest
import com.shiyinbox.app.model.TaskStatus
import com.shiyinbox.app.model.TrackItem
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.withContext
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import java.io.File
import java.io.IOException
import java.io.RandomAccessFile
import java.math.BigDecimal
import java.math.RoundingMode
import java.net.Proxy
import java.nio.file.Files
import java.util.Locale
import java.util.concurrent.TimeUnit

class AudioProcessor(context: Context) {
    private val app = context.applicationContext
    private val resolver = app.contentResolver

    class StreamExpiredException : IOException("音轨直链已失效（HTTP 403）")
    private class HttpFailure(val status: Int) : IOException("媒体服务器返回 HTTP $status")
    private class BadRange : IOException("服务器返回的媒体分段不连续")

    suspend fun process(
        request: DownloadRequest,
        config: AppConfig,
        onProgress: (TaskStatus, Int) -> Unit = { _, _ -> },
    ): String = withContext(Dispatchers.IO) {
        val start = request.startSec
        val end = request.endSec
        require(start.isFinite() && start >= 0 && (end == null || (end.isFinite() && end > start))) {
            "裁剪时间范围无效"
        }
        val work = Files.createTempDirectory(app.cacheDir.toPath(), "audio-").toFile()
        val title = request.exportTitle.ifBlank { request.track.title }.ifBlank { "音轨" }
        try {
            val source = File(work, "source")
            var last = 0
            onProgress(TaskStatus.DOWNLOADING, last)
            downloadTrack(request.track, source) { received, total ->
                val progress = (68.0 * received / total).toInt().coerceAtMost(68)
                if (progress > last) {
                    last = progress
                    onProgress(TaskStatus.DOWNLOADING, last)
                }
            }
            onProgress(TaskStatus.CONVERTING, 70)
            val audio = File(work, "audio.${request.format.ext}")
            convert(source, audio, request, title)
            currentCoroutineContext().ensureActive()
            onProgress(TaskStatus.CONVERTING, 90)
            val cover = fetchCover(request.track, work)
            val output = if (cover == null) audio else {
                val tagged = File(work, "tagged.${request.format.ext}")
                attachCover(audio, cover, tagged, request.format)
                tagged
            }
            currentCoroutineContext().ensureActive()
            onProgress(TaskStatus.CONVERTING, 96)
            publish(output, request, title, config)
        } finally {
            work.deleteRecursively()
        }
    }

    private suspend fun downloadTrack(track: TrackItem, target: File, progress: (Long, Long) -> Unit) {
        var failure: IOException = IOException("没有可用的音轨直链")
        var expired = false
        for (url in (listOf(track.streamUrl) + track.streamBackups).distinct()) {
            val address = url.toHttpUrlOrNull() ?: continue
            try {
                // Mirrors may serve different byte representations. Resume within one mirror only.
                downloadFrom(track, address, target, progress)
                return
            } catch (e: IOException) {
                if (e is HttpFailure && e.status == 403) expired = true
                failure = e
            }
        }
        if (expired) throw StreamExpiredException()
        throw failure
    }

    private suspend fun downloadFrom(track: TrackItem, url: HttpUrl, target: File, progress: (Long, Long) -> Unit) {
        val coroutine = currentCoroutineContext()
        RandomAccessFile(target, "rw").use { file ->
            file.setLength(0)
            var expectedTotal: Long? = null
            var validator: String? = null
            var preferRange = true
            var failures = 0
            while (true) {
                coroutine.ensureActive()
                val offset = file.length()
                val range = if (offset > 0 || preferRange) "bytes=$offset-" else null
                try {
                    val finished = open(track, url, range, validator.takeIf { offset > 0 }).use { response ->
                        if (!response.isSuccessful) throw HttpFailure(response.code)
                        val body = response.body ?: throw IOException("音轨响应为空")
                        val length = body.contentLength()
                        val encoding = response.header("Content-Encoding")
                        if (encoding != null && !encoding.equals("identity", ignoreCase = true)) {
                            throw IOException("媒体服务器不支持按原始字节下载")
                        }
                        val nextValidator = response.header("ETag")?.takeUnless { it.startsWith("W/") }
                            ?: response.header("Last-Modified")
                        val partial = response.code == 206
                        val expectedEnd = if (partial) {
                            val match = CONTENT_RANGE.matchEntire(response.header("Content-Range").orEmpty().trim())
                                ?: throw BadRange()
                            val first = match.groupValues[1].toLongOrNull() ?: throw BadRange()
                            val last = match.groupValues[2].toLongOrNull() ?: throw BadRange()
                            val total = match.groupValues[3].toLongOrNull() ?: throw BadRange()
                            if (first != offset || last < first || last >= total ||
                                (length >= 0 && length != last - first + 1) ||
                                (expectedTotal != null && expectedTotal != total) ||
                                (offset > 0 && validator != null && nextValidator != null && validator != nextValidator)
                            ) throw BadRange()
                            expectedTotal = total
                            last + 1
                        } else {
                            if (response.code != 200) throw IOException("无效的音轨响应 HTTP ${response.code}")
                            // A server may ignore Range, or If-Range may identify a new representation.
                            file.setLength(0)
                            expectedTotal = length.takeIf { it >= 0 }
                            expectedTotal
                        }
                        if (!partial || offset == 0L) validator = nextValidator
                        val buffer = ByteArray(64 * 1024)
                        val input = body.byteStream()
                        while (true) {
                            coroutine.ensureActive()
                            val size = input.read(buffer)
                            if (size < 0) break
                            val position = file.filePointer + size
                            if (expectedEnd != null && position > expectedEnd) throw BadRange()
                            file.write(buffer, 0, size)
                            expectedTotal?.takeIf { it > 0 }?.let { progress(position, it) }
                        }
                        val written = file.filePointer
                        if (written == 0L || (expectedEnd != null && written != expectedEnd)) {
                            throw IOException("音轨传输中断")
                        }
                        !partial || written == expectedTotal
                    }
                    if (finished) return
                } catch (e: IOException) {
                    if (e is HttpFailure && e.status !in setOf(400, 408, 416, 429) && e.status < 500) throw e
                    if (++failures > 2) throw e
                    if (e is BadRange || (e is HttpFailure && e.status in setOf(400, 416))) {
                        file.setLength(0)
                        expectedTotal = null
                        validator = null
                        if (offset == 0L && e is HttpFailure) preferRange = false
                    }
                    delay(250L * failures)
                }
            }
        }
    }

    private fun open(
        track: TrackItem, initial: HttpUrl, range: String? = null, validator: String? = null,
        client: OkHttpClient = http,
    ): Response {
        val primary = track.streamUrl.toHttpUrlOrNull()
        var url = initial
        var scoped = primary != null && sameOrigin(primary, url)
        repeat(10) {
            val request = Request.Builder().url(url)
            track.headers.forEach { (name, value) ->
                val key = name.lowercase(Locale.ROOT)
                if (key !in MANAGED_HEADERS && (scoped || key in PUBLIC_HEADERS)) request.header(name, value)
            }
            request.header("Accept-Encoding", "identity")
            if (range != null) request.header("Range", range)
            if (validator != null) request.header("If-Range", validator)
            val response = client.newCall(request.build()).execute()
            if (!response.isRedirect) return response
            val next = response.use { it.header("Location")?.let(url::resolve) }
                ?: throw IOException("无效的媒体重定向")
            scoped = scoped && sameOrigin(url, next)
            url = next
        }
        throw IOException("媒体重定向次数过多")
    }

    private suspend fun fetchCover(track: TrackItem, work: File): File? {
        val url = track.coverUrl.toHttpUrlOrNull() ?: return null
        val raw = File(work, "cover")
        val coroutine = currentCoroutineContext()
        try {
            open(track, url, client = coverHttp).use { response ->
                val body = response.body ?: return null
                if (!response.isSuccessful || body.contentLength() > COVER_LIMIT) return null
                raw.outputStream().use { output ->
                    val input = body.byteStream()
                    val buffer = ByteArray(32 * 1024)
                    var written = 0
                    while (true) {
                        coroutine.ensureActive()
                        val size = input.read(buffer)
                        if (size < 0) break
                        written += size
                        if (written > COVER_LIMIT) return null
                        output.write(buffer, 0, size)
                    }
                }
            }
            val options = BitmapFactory.Options().apply { inJustDecodeBounds = true }
            BitmapFactory.decodeFile(raw.path, options)
            if (options.outWidth <= 0 || options.outHeight <= 0) return null
            options.inJustDecodeBounds = false
            options.inSampleSize = 1
            while (maxOf(options.outWidth, options.outHeight) / options.inSampleSize > 1600) {
                options.inSampleSize *= 2
            }
            val bitmap = BitmapFactory.decodeFile(raw.path, options) ?: return null
            val cover = File(work, "cover.jpg")
            return try {
                cover.takeIf { it.outputStream().use { out -> bitmap.compress(Bitmap.CompressFormat.JPEG, 90, out) } }
            } finally {
                bitmap.recycle()
            }
        } catch (_: IOException) {
            // An unavailable thumbnail is independent of the completed audio download.
            return null
        }
    }

    private fun convert(source: File, output: File, request: DownloadRequest, title: String) {
        val mp3 = request.format == AudioFormat.MP3
        val start = seconds(request.startSec)
        val duration = request.endSec?.let { seconds(it) - start }
        require(duration == null || duration.signum() > 0) { "裁剪范围不足一微秒" }
        val seek = listOf("-ss", start.toPlainString()).takeIf { start.signum() > 0 }.orEmpty()
        val args = buildList {
            // Input seeking is sample accurate when re-encoding. Stream copy drops packets before the cut.
            if (mp3) addAll(seek)
            addAll(listOf("-protocol_whitelist", "file", "-format_whitelist", MEDIA_FORMATS, "-i", source.path))
            if (!mp3) addAll(seek)
            duration?.let { addAll(listOf("-t", it.toPlainString())) }
            addAll(listOf("-map", "0:a:0", "-map_metadata", "-1", "-map_chapters", "-1"))
            if (mp3) addAll(listOf("-c:a", "libmp3lame", "-ar", "44100", "-ac", "2", "-b:a", "320k"))
            else addAll(listOf("-c:a", "copy"))
            addAll(listOf("-metadata", "title=$title", "-metadata", "artist=${request.track.author}"))
            addAll(muxOptions(request.format))
            add(output.path)
        }
        runFFmpeg(args, if (mp3) "MP3 转码失败" else "M4A 原流封装失败，请检查裁剪范围或选择 MP3")
    }

    private fun seconds(value: Double) = BigDecimal.valueOf(value).setScale(6, RoundingMode.HALF_UP)

    private fun attachCover(audio: File, cover: File, output: File, format: AudioFormat) {
        // Remux after trimming so that a nonzero start time cannot drop the cover's only packet.
        val args = listOf("-i", audio.path, "-i", cover.path, "-map", "0:a:0", "-map", "1:v:0",
            "-map_metadata", "0", "-c", "copy", "-disposition:v:0", "attached_pic",
            "-metadata:s:v:0", "title=Cover", "-metadata:s:v:0", "comment=Cover (Front)")
        runFFmpeg(args + muxOptions(format) + output.path, "嵌入封面失败")
    }

    private fun muxOptions(format: AudioFormat): List<String> =
        if (format == AudioFormat.MP3) listOf("-id3v2_version", "3")
        // The default iPod muxer rejects e.g. FLAC/Opus. The MP4 muxer can store their original packets.
        else listOf("-f", "mp4", "-brand", "M4A ", "-movflags", "+faststart")

    private fun runFFmpeg(arguments: List<String>, error: String) {
        val flags = listOf("-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-abort_on", "empty_output_stream")
        val session = FFmpegKit.executeWithArguments((flags + arguments).toTypedArray())
        if (!ReturnCode.isSuccess(session.returnCode)) {
            throw IOException("$error：${session.output.orEmpty().trim().takeLast(600)}")
        }
    }

    private fun publish(source: File, request: DownloadRequest, title: String, config: AppConfig): String {
        val folder = request.subfolder.takeIf { it.isNotBlank() }?.let(::safeName)
        val base = safeName(title)
        val ext = request.format.ext
        val mime = if (request.format == AudioFormat.MP3) "audio/mpeg" else "audio/mp4"
        if (config.saveFolderUri.isNotBlank()) {
            val tree = DocumentFile.fromTreeUri(app, Uri.parse(config.saveFolderUri))
                ?: throw IOException("保存目录无效，请重新选择目录")
            val file = synchronized(nameLock) {
                val directory = if (folder == null) tree else {
                    tree.findFile(folder) ?: tree.createDirectory(folder) ?: throw IOException("无法创建子目录")
                }
                if (!directory.isDirectory) throw IOException("保存位置不是目录")
                val name = nextName(base, ext) { directory.findFile(it) != null }
                directory.createFile(mime, name) ?: throw IOException("无法在所选目录创建文件")
            }
            try {
                writeToUri(source, file.uri)
                return file.uri.toString()
            } catch (e: Exception) {
                runCatching { file.delete() }
                throw e
            }
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            val relative = listOfNotNull(Environment.DIRECTORY_MUSIC, "拾音盒", folder).joinToString("/", postfix = "/")
            val values = ContentValues().apply {
                put(MediaStore.MediaColumns.DISPLAY_NAME, "$base.$ext")
                put(MediaStore.MediaColumns.MIME_TYPE, mime)
                put(MediaStore.MediaColumns.RELATIVE_PATH, relative)
                put(MediaStore.MediaColumns.IS_PENDING, 1)
                put(MediaStore.Audio.AudioColumns.TITLE, title)
                put(MediaStore.Audio.AudioColumns.ARTIST, request.track.author)
                put(MediaStore.Audio.AudioColumns.IS_MUSIC, 1)
            }
            val collection = MediaStore.Audio.Media.getContentUri(MediaStore.VOLUME_EXTERNAL_PRIMARY)
            val uri = resolver.insert(collection, values) ?: throw IOException("无法创建音乐文件")
            try {
                writeToUri(source, uri)
                values.clear()
                values.put(MediaStore.MediaColumns.IS_PENDING, 0)
                if (resolver.update(uri, values, null, null) != 1) throw IOException("无法发布音乐文件")
                return uri.toString()
            } catch (e: Exception) {
                runCatching { resolver.delete(uri, null, null) }
                throw e
            }
        }
        @Suppress("DEPRECATION")
        val music = Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_MUSIC)
        val root = File(music, "拾音盒")
        val directory = folder?.let { File(root, it) } ?: root
        if (!directory.isDirectory && !directory.mkdirs() && !directory.isDirectory) throw IOException("无法创建音乐目录")
        val staging = File.createTempFile(".audio-", ".part", directory)
        try {
            source.inputStream().use { input -> staging.outputStream().use { input.copyTo(it) } }
            val result = synchronized(nameLock) {
                val path = File(directory, nextName(base, ext) { File(directory, it).exists() })
                Files.move(staging.toPath(), path.toPath())
                path
            }
            MediaScannerConnection.scanFile(app, arrayOf(result.path), arrayOf(mime), null)
            return result.absolutePath
        } finally {
            staging.delete()
        }
    }

    private fun writeToUri(source: File, destination: Uri) {
        val output = resolver.openOutputStream(destination, "w") ?: throw IOException("无法打开输出文件")
        output.use { sink -> source.inputStream().use { it.copyTo(sink) } }
    }

    private fun nextName(base: String, extension: String, exists: (String) -> Boolean): String {
        var candidate = "$base.$extension"
        var n = 2
        while (exists(candidate)) candidate = "$base (${n++}).$extension"
        return candidate
    }

    private fun safeName(input: String): String {
        // Bound UTF-8 byte length even for Chinese and emoji names, leaving room for extension and suffix.
        val clean = input.replace(UNSAFE_NAME, "_").trim().trim('.')
        val encoded = clean.toByteArray(Charsets.UTF_8)
        var end = minOf(encoded.size, 220)
        // When cutting inside a code point, step back to its first byte.
        while (end < encoded.size && (encoded[end].toInt() and 0xC0) == 0x80) end--
        return String(encoded, 0, end, Charsets.UTF_8).trimEnd(' ', '.').ifBlank { "未命名" }
    }

    private fun sameOrigin(a: HttpUrl, b: HttpUrl) = a.scheme == b.scheme && a.host == b.host && a.port == b.port

    private companion object {
        val nameLock = Any()
        val http = OkHttpClient.Builder().proxy(Proxy.NO_PROXY).followRedirects(false)
            .connectTimeout(12, TimeUnit.SECONDS).readTimeout(30, TimeUnit.SECONDS).build()
        val coverHttp = http.newBuilder().callTimeout(15, TimeUnit.SECONDS).build()
        val CONTENT_RANGE = Regex("""bytes (\d+)-(\d+)/(\d+)""", RegexOption.IGNORE_CASE)
        val UNSAFE_NAME = Regex("""[\x00-\x1f\x7f/\\:*?"<>|]""")
        val MANAGED_HEADERS = setOf("host", "connection", "content-length", "transfer-encoding", "range", "if-range",
            "accept-encoding", "proxy-authorization", "proxy-connection", "keep-alive", "upgrade", "te", "trailer")
        val PUBLIC_HEADERS = setOf("referer", "origin", "user-agent", "accept", "accept-language")
        const val COVER_LIMIT = 12 * 1024 * 1024
        const val MEDIA_FORMATS = "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,mpegts,mpeg,flv,avi,asf,ogg,wav," +
            "aiff,caf,mp3,aac,flac,ape,wv,ac3,eac3,amr,loas"
    }
}

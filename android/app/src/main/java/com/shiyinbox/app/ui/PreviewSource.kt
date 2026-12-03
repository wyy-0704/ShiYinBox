package com.shiyinbox.app.ui

import androidx.media3.common.util.UnstableApi
import androidx.media3.datasource.okhttp.OkHttpDataSource
import com.shiyinbox.app.model.Platform
import java.net.Proxy
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.OkHttpClient

@androidx.annotation.OptIn(UnstableApi::class)
internal class PreviewSources {
    private val client = OkHttpClient.Builder().proxy(Proxy.NO_PROXY).build()

    fun forTrack(track: UiTrack): OkHttpDataSource.Factory {
        val origin = track.mediaUrl.toHttpUrl()
        val scoped = client.newBuilder().addNetworkInterceptor { chain ->
            val request = chain.request()
            val target = request.url
            val outgoing = request.newBuilder()
            if (target.host != origin.host || target.scheme != origin.scheme || target.port != origin.port) {
                outgoing.removeHeader("Cookie").removeHeader("Authorization")
            }
            // Media3 appends its seek range after source headers. Send only that final range.
            val range = request.header("Range") ?: if (track.platform == Platform.BILIBILI) "bytes=0-" else null
            if (range != null) outgoing.header("Range", range)
            chain.proceed(outgoing.build())
        }.build()
        return OkHttpDataSource.Factory(scoped).setDefaultRequestProperties(track.headers.toMap())
    }
}

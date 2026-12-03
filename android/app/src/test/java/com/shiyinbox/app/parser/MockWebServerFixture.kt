package com.shiyinbox.app.parser

import okhttp3.HttpUrl
import okhttp3.mockwebserver.MockWebServer
import java.net.InetAddress

internal fun MockWebServer.startOnIpv4Loopback(): HttpUrl {
    val host = "127.0.0.1"
    start(InetAddress.getByName(host), 0)
    // MockWebServer.url() reverse-resolves the bind address and can return localhost.
    return HttpUrl.Builder().scheme("http").host(host).port(port).build()
}

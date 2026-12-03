import gzip
import json
import ssl
import unittest
import zlib
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from http.cookiejar import CookieJar
from threading import Barrier
from unittest.mock import patch
from urllib.error import HTTPError, URLError

import httpx

from backend.parsers import bilibili, common


PAGE = "https://www.bilibili.com/video/BV1Y11kzrEMd/"


class ParserHttpTests(unittest.TestCase):
    def platform(self, handler):
        client = partial(httpx.Client, transport=httpx.MockTransport(handler))
        return patch.object(common.httpx, "Client", wraps=client)

    def read_page(self, body, coding, limit=512):
        def serve(request):
            return httpx.Response(200, headers={"Content-Encoding": coding, "Content-Type": "text/html; charset=utf-8"},
                                  stream=httpx.ByteStream(body))

        with patch.object(common, "_MAX_BODY", limit), self.platform(serve):
            return common.fetch_page(PAGE)[1]

    def test_gzip_and_both_deflate_formats(self):
        html = "<title>音轨</title>"
        body = html.encode()
        raw = zlib.compressobj(wbits=-zlib.MAX_WBITS)
        for coding, data in [
            ("GZip", gzip.compress(body)),
            ("deflate", zlib.compress(body)),
            ("deflate", raw.compress(body) + raw.flush()),
            ("gzip, deflate", zlib.compress(gzip.compress(body))),
        ]:
            with self.subTest(coding=coding, data=data):
                self.assertEqual(self.read_page(data, coding), html)

    def test_compressed_input_and_expanded_output_are_bounded(self):
        for coding, body in [
            ("gzip", gzip.compress(bytes(range(128)))),
            ("gzip", gzip.compress(b"x" * 4096)),
            ("deflate", zlib.compress(b"x" * 4096)),
            ("deflate", zlib.compress(b"x" * 4096)[2:-4]),
            ("gzip", gzip.compress(b"x" * 32) + gzip.compress(b"x" * 33)),
        ]:
            with self.subTest(coding=coding, length=len(body)), self.assertRaisesRegex(ValueError, "上限"):
                self.read_page(body, coding, limit=64)
        self.assertEqual(self.read_page(zlib.compress(b"x" * 64), "deflate", limit=64), "x" * 64)

    def test_truncated_compressed_data_is_rejected(self):
        for coding, body in [("gzip", gzip.compress(b"partial")), ("deflate", zlib.compress(b"partial"))]:
            with self.subTest(coding=coding), self.assertRaises(ValueError):
                self.read_page(body[:-3], coding)

    def test_direct_client_and_domain_scoped_cookies_on_redirect(self):
        seen = []
        def serve(request):
            seen.append((str(request.url), request.headers.get("cookie")))
            if request.url.host == "b23.tv":
                return httpx.Response(302, headers={"Location": PAGE})
            return httpx.Response(200, stream=httpx.ByteStream(b"page"))

        short = "https://b23.tv/example"
        with self.platform(serve) as client:
            self.assertEqual(common.fetch_page(short, headers={"cookie": "session=fixture"}), (PAGE, "page"))
        self.assertIs(client.call_args.kwargs["trust_env"], False)
        self.assertEqual(client.call_args.kwargs["timeout"], 12)
        self.assertEqual(seen, [(short, None), (PAGE, "session=fixture")])

    def test_disallowed_redirect_rejected_before_next_request(self):
        for location in ("https://example.org/", "https://www.douyin.com/", "https://www.bilibili.com:3306/"):
            seen = []
            def serve(request):
                seen.append(str(request.url))
                return httpx.Response(302, headers={"Location": location})

            with self.subTest(location=location), self.platform(serve), self.assertRaisesRegex(ValueError, "其他站点"):
                common.resolve_url(PAGE, stop_at=lambda url: True)
            self.assertEqual(seen, [PAGE])

    def test_shortlink_can_stop_at_a_known_video_without_fetching_the_video_page(self):
        short = "https://b23.tv/test"
        intermediate = "https://b23.tv/go"
        seen = []

        def redirect(request):
            seen.append(str(request.url))
            return httpx.Response(302, headers={"Location": intermediate if len(seen) == 1 else PAGE})

        with self.platform(redirect):
            self.assertEqual(common.resolve_url(short, stop_at=lambda url: url == PAGE), PAGE)
        self.assertEqual(seen, [short, intermediate])

    def test_multipart_parse_shares_client_but_keeps_spi_and_account_cookies_separate(self):
        bvid = "BV1BZbSzZEGT"
        calls = []
        clients = set()

        def serve(request):
            clients.add(common._PAGE_CLIENT.get())
            path = request.url.path
            calls.append((path, request.headers.get("Cookie", "")))
            if path.endswith("/spi"):
                data = {"b_3": "guest3", "b_4": "guest4"}
            elif path.endswith("/view"):
                data = {"bvid": bvid, "pages": [{"cid": 11}, {"cid": 12}]}
            elif path.endswith("/playurl"):
                data = {"dash": {"audio": [{"baseUrl": "https://cdn.example/audio"}]}}
            else:
                raise AssertionError(path)
            return httpx.Response(200, stream=httpx.ByteStream(json.dumps({"data": data}).encode()))

        with patch.dict(bilibili._GUEST_COOKIE_CACHE, clear=True), self.platform(serve) as new_client, \
                patch.object(bilibili, "ytdlp_parse", return_value=([], [])):
            for account in ("session=account1", ""):
                items, errors = bilibili.parse(bvid, account)
                self.assertEqual(len(items), 2, errors)
                self.assertFalse(errors)
        self.assertEqual(new_client.call_count, 2)
        self.assertEqual(len(clients), 2)
        self.assertTrue(all(client.is_closed for client in clients))
        self.assertEqual(calls[0], ("/x/frontend/finger/spi", ""))
        self.assertEqual([path.rsplit("/", 1)[-1] for path, _ in calls[1:]], ["view", "playurl", "playurl"] * 2)
        for _, cookie in calls[1:4]:
            self.assertIn("session=account1", cookie)
        for _, cookie in calls[4:]:
            self.assertNotIn("session=", cookie)
        for _, cookie in calls[1:]:
            self.assertIn("buvid3=guest3", cookie)

    def test_json_read_timeout_retries_with_a_fresh_body(self):
        class Interrupted(httpx.SyncByteStream):
            def __iter__(self):
                yield b"truncated"
                raise httpx.ReadTimeout("connection stalled")

        streams = iter([Interrupted(), httpx.ByteStream(b'{"code":0}')])
        with self.platform(lambda req: httpx.Response(200, stream=next(streams))):
            self.assertEqual(common.fetch_json(PAGE), {"code": 0})

    def test_concurrent_parses_share_only_the_api_transport(self):
        barrier = Barrier(2)
        api = "https://api.bilibili.com"

        def serve(request):
            self.assertEqual(request.url.host, "api.bilibili.com")
            if request.url.path == "/prime":
                cookie = request.headers["cookie"]
                barrier.wait(3)
                return httpx.Response(200, headers={"Set-Cookie": "server_" + cookie + "; Secure; Path=/"},
                                      stream=httpx.ByteStream(b""))
            return httpx.Response(200, stream=httpx.ByteStream(request.headers["cookie"].encode()))

        transport = httpx.MockTransport(serve)
        with patch.object(common.httpx, "HTTPTransport", return_value=transport) as api_transport, \
                patch.object(transport, "close", wraps=transport.close) as close:
            pool = common.PagePool()
            self.assertIs(api_transport.call_args.kwargs["verify"], pool.ssl_context)
            self.assertEqual(pool.ssl_context.verify_mode, ssl.CERT_REQUIRED)
            self.assertTrue(pool.ssl_context.check_hostname)
            def parse(account):
                jar = CookieJar()
                common._add_cookies(jar, "bilibili", f"session={account}")
                with common.use_page_pool(pool), common.page_session():
                    common.fetch_page(api + "/prime", cookie_jar=jar)
                    _, echoed = common.fetch_page(api + "/read", cookie_jar=jar)
                    return set(echoed.split("; "))

            try:
                with ThreadPoolExecutor(2) as workers:
                    first, second = workers.map(parse, ["a", "b"])
                self.assertEqual(first, {"session=a", "server_session=a"})
                self.assertEqual(second, {"session=b", "server_session=b"})
                with common.use_page_pool(pool), self.platform(
                        lambda req: httpx.Response(200, stream=httpx.ByteStream(b"www"))) as client:
                    self.assertEqual(common.fetch_page(PAGE)[1], "www")
                self.assertIs(client.call_args.kwargs["verify"], pool.ssl_context)
                close.assert_not_called()
            finally:
                pool.close()
            close.assert_called_once()

    def test_connection_drops_only_retry_before_headers_and_within_one_retry_budget(self):
        def failed(request):
            cause = next(outcomes)
            if cause is None:
                return httpx.Response(200, stream=httpx.ByteStream(b"ok"))
            if isinstance(cause, httpx.TimeoutException):
                raise cause
            raise httpx.ConnectError(str(cause)) from cause

        for drop in (ssl.SSLEOFError("handshake closed"), ConnectionResetError("reset"),
                     ConnectionAbortedError("peer closed the socket")):
            with self.subTest(drop=type(drop)), self.platform(failed):
                outcomes = iter([drop, None])
                self.assertEqual(common.fetch_page(PAGE)[1], "ok")
                outcomes = iter([drop, httpx.ReadTimeout("timeout"), None])
                with self.assertRaises(TimeoutError):
                    common.fetch_page(PAGE)
                self.assertIsNone(next(outcomes))
        with self.platform(failed):
            outcomes = iter([ssl.SSLCertVerificationError("certificate invalid")])
            with self.assertRaises(URLError):
                common.fetch_page(PAGE)

        class BrokenBody(httpx.SyncByteStream):
            def __iter__(self):
                yield b"partial"
                raise httpx.ReadError("reset") from ConnectionResetError("reset")

        responses = iter([httpx.Response(200, stream=BrokenBody())])
        with self.platform(lambda req: next(responses)), self.assertRaises(URLError):
            common.fetch_page(PAGE)

    def test_timeouts_retry_once_and_http_errors_are_final(self):
        for status, expected_tries, error in [(None, 2, TimeoutError), (412, 1, HTTPError)]:
            seen = []
            def serve(request):
                seen.append(str(request.url))
                if status is None:
                    raise httpx.ConnectTimeout("handshake stalled")
                return httpx.Response(status)

            with self.subTest(status=status), self.platform(serve), self.assertRaises(error):
                common.fetch_json(PAGE)
            self.assertEqual(seen, [PAGE] * expected_tries)

    def test_wrapped_connection_drop_text_in_cause_or_context(self):
        for message in ("Server disconnected without sending a response.",
                        "[SSL: UNEXPECTED_EOF_WHILE_READING]",
                        "EOF occurred in violation of protocol (_ssl.c:1006)",
                        "[WinError 10054] 远程主机强迫关闭了一个现有的连接。",
                        "Connection reset by peer"):
            for edge in ("__cause__", "__context__"):
                with self.subTest(message=message, edge=edge):
                    outer = httpx.ConnectError("network error")
                    wrapper = RuntimeError("TLS wrapper")
                    outer.__context__ = wrapper
                    setattr(wrapper, edge, OSError(message))
                    outer.__cause__ = outer
                    self.assertTrue(common._connection_dropped(outer))

    def test_wrapped_drop_retries_once_and_cyclic_nontransient_errors_are_final(self):
        wrapped = httpx.ReadError("network read failed")
        wrapped.__cause__ = RuntimeError("network adapter")
        wrapped.__context__ = OSError("[WinError 10054] reset")
        wrapped.__cause__.__cause__ = wrapped
        seen = []

        def fail(request):
            seen.append(str(request.url))
            raise wrapped

        with self.platform(fail), self.assertRaisesRegex(URLError, "已重试一次"):
            common.fetch_page(PAGE)
        self.assertEqual(seen, [PAGE, PAGE])
        wrapped.__context__ = wrapped
        self.assertFalse(common._connection_dropped(wrapped))
        wrapped.__context__ = ssl.SSLCertVerificationError("certificate invalid")
        wrapped.__cause__ = ConnectionResetError("an earlier connection reset")
        self.assertFalse(common._connection_dropped(wrapped))

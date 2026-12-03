import asyncio
import base64
import gzip
import io
import json
import math
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import wave
import zlib
from contextlib import contextmanager
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import httpx
from fastapi.testclient import TestClient
from mutagen.mp3 import BitrateMode, MP3
from mutagen.mp4 import MP4

from backend.app import create_app


SOURCE_HEADERS = {
    "Referer": "https://www.bilibili.com/",
    "User-Agent": "LocalBackendTest/1.0",
    "Cookie": "test_session=local",
}
COVER = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGN4"
    "4NAAAAOkAaGWQXJhAAAAAElFTkSuQmCC"
)
GOOD_URL = "https://www.bilibili.com/video/BVtest001"
BAD_URL = "https://www.douyin.com/video/1234"


def parsed_track(stream_url, cover_url=""):
    return {
        "id": "fixture-1",
        "platform": "bilibili",
        "title": "听海",
        "author": "小林",
        "cover_url": cover_url,
        "duration": 2.0,
        "url": GOOD_URL,
        "stream_url": stream_url,
        "headers": dict(SOURCE_HEADERS),
        "group_title": "录音",
        "chapters": [{"title": "第一章", "start": 0.0, "end": 2.0}],
    }


def sample_wav(seconds=2):
    output = io.BytesIO()
    rate = 44100
    # The tone occupies exactly the trim interval, with silence on either side.
    samples = (
        int(9000 * math.sin(2 * math.pi * 440 * i / rate)) if 0.25 <= i / rate < 0.85 else 0
        for i in range(rate * seconds)
    )
    with wave.open(output, "wb") as writer:
        writer.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        writer.writeframes(b"".join(struct.pack("<h", value) for value in samples))
    return output.getvalue()


@contextmanager
def media_server(resources, *, status=200, required_headers=SOURCE_HEADERS):
    """Serve fixture bytes on loopback, enforcing the parsed media headers."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path not in resources:
                self.send_error(404)
                return
            body, media_type = resources[self.path]
            if self.path != "/cover.png" and any(
                self.headers.get(key, "") != value for key, value in required_headers.items()
            ):
                self.send_error(403)
                return
            byte_range = self.headers.get("Range")
            if byte_range:
                match = re.fullmatch(r"bytes=(\d+)-(\d*)", byte_range)
                start = int(match.group(1)) if match else len(body)
                end = min(int(match.group(2)), len(body) - 1) if match and match.group(2) else len(body) - 1
                if start > end:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{len(body)}")
                    self.end_headers()
                    return
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(body)}")
                body = body[start:end + 1]
            else:
                self.send_response(status)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Type", media_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()


def run_ffmpeg(*args, input_bytes=None):
    executable = shutil.which("ffmpeg")
    if not executable:
        import imageio_ffmpeg

        executable = imageio_ffmpeg.get_ffmpeg_exe()
    return subprocess.run(
        [executable, "-hide_banner", "-loglevel", "error", "-nostdin", *args],
        input=input_bytes,
        capture_output=True,
        check=True,
        timeout=20,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ).stdout


class BackendTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(tempfile.TemporaryDirectory())
        self.data = Path(self.temp) / "data"
        self.save = Path(self.temp) / "audio"
        self.save.mkdir()
        self.client = self.enterContext(TestClient(create_app(data_dir=self.data)))

    def enqueue(self, tasks):
        response = self.client.post("/api/download", json={"tasks": tasks})
        self.assertEqual(response.status_code, 200, response.text)
        ids = response.json()["task_ids"]
        self.assertEqual(len(ids), len(tasks))
        self.assertEqual(len(set(ids)), len(tasks))
        return ids

    def wait_for_tasks(self, ids, timeout=30):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            response = self.client.get("/api/tasks")
            self.assertEqual(response.status_code, 200, response.text)
            by_id = {task["id"]: task for task in response.json()["tasks"]}
            if all(by_id.get(i, {}).get("status") in {"done", "error"} for i in ids):
                return [by_id[i] for i in ids]
            time.sleep(0.025)
        self.fail(f"下载任务未完成：{by_id}")

    def task(self, stream_url, fmt="mp3"):
        return {
            "track_id": "fixture-1",
            "title": "听海",
            "author": "小林",
            "cover_url": "",
            "stream_url": stream_url,
            "headers": dict(SOURCE_HEADERS),
            "format": fmt,
            "start_sec": 0.0,
            "end_sec": None,
            "save_dir": str(self.save),
            "subfolder": "现场",
        }

    def test_compressed_bilibili_session_to_three_second_mp3(self):
        from tests.live_bilibili import verify

        bvid = "BV1Y11kzrEMd"
        page = f"https://www.bilibili.com/video/{bvid}/"
        resources = {"/audio": (sample_wav(4), "audio/wav"), "/cover.png": (COVER, "image/png")}
        seen = []
        with media_server(resources, required_headers={"Referer": page, "Cookie": ""}) as cdn:
            view = {"bvid": bvid, "cid": 17, "title": "本地端到端样本", "duration": 4,
                    "owner": {"name": "测试作者"}, "pic": cdn + "/cover.png"}
            play = {"data": {"dash": {"audio": [{"baseUrl": cdn + "/audio", "bandwidth": 192000}]}}}

            def platform_api(request):
                self.assertEqual(request.url.host, "api.bilibili.com")
                path = request.url.path
                seen.append(path)
                cookie = request.headers.get("Cookie", "")
                if path == "/x/frontend/finger/spi":
                    self.assertFalse(cookie)
                    return httpx.Response(200, stream=httpx.ByteStream(
                        b'{"code":0,"data":{"b_3":"fixture","b_4":"fixture4"}}'))
                self.assertTrue({"buvid3=fixture", "buvid4=fixture4", "CURRENT_FNVAL=4048"} <= set(cookie.split("; ")))
                if path == "/x/web-interface/view":
                    coding, body = "gzip", gzip.compress(json.dumps({"data": view}).encode())
                elif path == "/x/player/playurl":
                    coding, body = "deflate", zlib.compress(json.dumps(play).encode())
                else:
                    raise AssertionError(request.url)
                return httpx.Response(200, headers={"Content-Encoding": coding}, stream=httpx.ByteStream(body))

            client = partial(httpx.Client, transport=httpx.MockTransport(platform_api))
            with patch.dict("backend.parsers.bilibili._GUEST_COOKIE_CACHE", clear=True), \
                    patch("backend.parsers.common.httpx.Client", client), \
                    patch("backend.parsers.bilibili.ytdlp_parse", side_effect=AssertionError("意外进入备用解析器")):
                verify(self.client, "【分享测试】来看看 " + bvid, self.save)
        self.assertEqual(seen, ["/x/frontend/finger/spi", "/x/web-interface/view", "/x/player/playurl"])

    def test_health_and_config_persistence(self):
        self.assertEqual(self.client.get("/api/health").json(), {"ok": True, "version": "1.0.0"})
        defaults = self.client.get("/api/config").json()
        self.assertEqual(Path(defaults["save_dir"]).name, "拾音盒音频")
        self.assertEqual(defaults["cookies"], {"bilibili": "", "douyin": "", "xiaohongshu": ""})
        config = {"save_dir": str(self.save), "cookies": {**defaults["cookies"], "douyin": "sid=test"}}
        response = self.client.post("/api/config", json=config)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(json.loads((self.data / "config.json").read_text(encoding="utf-8")), config)
        with TestClient(create_app(data_dir=self.data)) as reopened:
            self.assertEqual(reopened.get("/api/config").json(), config)

    def test_guest_warmup_runs_after_startup_and_skips_configured_accounts(self):
        started = threading.Event()
        release = threading.Event()

        def warm():
            started.set()
            self.assertTrue(release.wait(5))

        with patch("backend.parsers.bilibili.warm_guest_cookies", side_effect=warm) as fetch:
            with TestClient(create_app(self.data, warm_bilibili=True)) as client:
                try:
                    self.assertTrue(started.wait(3))
                    self.assertEqual(client.get("/api/health").status_code, 200)
                finally:
                    release.set()
            self.client.post("/api/config", json={"cookies": {"bilibili": "buvid3=example"}}).raise_for_status()
            with TestClient(create_app(self.data, warm_bilibili=True)):
                pass
            fetch.assert_called_once_with()

    def test_create_folder_stays_inside_parent(self):
        endpoint = "/api/folders/create"
        response = self.client.post(endpoint, json={"parent_dir": str(self.save), "name": "录音"})
        self.assertEqual(response.status_code, 200, response.text)
        folder = Path(response.json()["path"])
        self.assertEqual(folder, self.save / "录音")
        self.assertTrue(folder.is_dir())
        for name in ("../escape", str(Path(self.temp) / "escape")):
            with self.subTest(name=name):
                response = self.client.post(endpoint, json={"parent_dir": str(self.save), "name": name})
                if response.status_code == 200:
                    self.assertIn(self.save, Path(response.json()["path"]).resolve().parents)
                else:
                    self.assertTrue(400 <= response.status_code < 500, response.text)
        self.assertFalse((Path(self.temp) / "escape").exists())

    def test_folder_picker_cancellation_and_open(self):
        tk = types.ModuleType("tkinter")
        tk.Tk = Mock()
        tk.filedialog = types.ModuleType("tkinter.filedialog")
        tk.filedialog.askdirectory = Mock(side_effect=[str(self.save), ""])
        with patch.dict(sys.modules, {"tkinter": tk, "tkinter.filedialog": tk.filedialog}):
            for expected in (str(self.save), ""):
                response = self.client.post("/api/folders/pick")
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json(), {"path": expected})
        tk.Tk.return_value.attributes.assert_called_with("-topmost", True)
        self.assertEqual(tk.Tk.return_value.destroy.call_count, 2)
        first_save = self.save / "首次保存"
        self.assertFalse(first_save.exists())
        configured = self.client.post("/api/config", json={"save_dir": str(first_save)})
        self.assertEqual(configured.status_code, 200, configured.text)
        with patch("os.startfile", create=True) as startfile:
            response = self.client.post("/api/folders/open", json={"path": str(first_save)})
            self.assertEqual(response.status_code, 200, response.text)
            startfile.assert_called_once()
            self.assertEqual(Path(startfile.call_args.args[0]), first_save)
            self.assertTrue(first_save.is_dir())

    def test_batch_parse_then_range_stream(self):
        cookies = {"bilibili": "sid=demo", "douyin": "", "xiaohongshu": ""}
        configured = self.client.post("/api/config", json={"cookies": cookies})
        self.assertEqual(configured.status_code, 200, configured.text)
        audio = b"0123456789abcdef"
        with media_server({"/media": (audio, "audio/mpeg")}) as base:
            item = parsed_track(base + "/media")
            share = f"复制打开，听一听 {GOOD_URL}\n另一条分享 {BAD_URL} 。"
            module = types.ModuleType("backend.parsers")
            module.extract_urls = Mock(return_value=[GOOD_URL, BAD_URL])
            module.platform_of = lambda url: "douyin" if url == BAD_URL else "bilibili"

            async def parse_one(url, cookies):
                if url == BAD_URL:
                    raise ValueError("分享已失效")
                return [item], [{"url": url, "platform": "bilibili", "message": "合集第二条已失效"}]

            module.parse_any = AsyncMock(side_effect=parse_one)
            with patch.dict(sys.modules, {"backend.parsers": module}):
                response = self.client.post("/api/parse", json={"text": share})
            self.assertEqual(response.status_code, 200, response.text)
            result = response.json()
            self.assertEqual(result["items"], [item])
            self.assertCountEqual([error["url"] for error in result["errors"]], [GOOD_URL, BAD_URL])
            self.assertTrue(all(error["message"] for error in result["errors"]))
            for issue in result["errors"]:
                self.assertEqual(issue["platform"], module.platform_of(issue["url"]))
                self.assertIn("[平台解析]", issue["detail"])
            module.extract_urls.assert_called_once_with(share)
            self.assertEqual(module.parse_any.await_count, 2)
            for call in module.parse_any.await_args_list:
                self.assertEqual(call.args[1], cookies)

            query = {"track_id": item["id"]}
            preview = self.client.get("/api/stream", params=query, headers={"Range": "bytes=3-6"})
            self.assertEqual(preview.status_code, 206, preview.text)
            self.assertEqual(preview.content, audio[3:7])
            self.assertEqual(preview.headers["content-range"], "bytes 3-6/16")
            self.assertEqual(preview.headers["accept-ranges"], "bytes")
            self.assertEqual(preview.headers["content-length"], "4")
            self.assertEqual(preview.headers["content-type"], "audio/mpeg")
            full = self.client.get("/api/stream", params=query)
            self.assertEqual(full.status_code, 200, full.text)
            self.assertEqual(full.content, audio)
            beyond = self.client.get("/api/stream", params=query, headers={"Range": "bytes=16-"})
            self.assertEqual(beyond.status_code, 416)
            self.assertEqual(beyond.headers["content-range"], "bytes */16")
        missing = self.client.get("/api/stream", params={"track_id": "missing"})
        self.assertEqual(missing.status_code, 404)

    def test_parse_preserves_step_diagnostics_and_redacts_cookie_contents(self):
        cookie = "custom=account-private; web_session=private%2Fsession"
        self.client.post("/api/config", json={"cookies": {"xiaohongshu": cookie}}).raise_for_status()
        url = "https://www.xiaohongshu.com/explore/abc123"
        from backend.parsers import xiaohongshu

        with patch.object(xiaohongshu, "fetch_page", side_effect=TimeoutError("读取超时 account-private")), \
                patch.object(xiaohongshu, "ytdlp_parse", side_effect=ValueError(
                    "下载失败 private/session\nSet-Cookie: new_session=issued-private; Path=/")):
            result = self.client.post("/api/parse", json={"text": url}).json()
        self.assertEqual(result["items"], [])
        issue, = result["errors"]
        self.assertEqual((issue["url"], issue["platform"]), (url, "xiaohongshu"))
        self.assertIn("[平台] xiaohongshu | Cookie: 已配置", issue["detail"])
        self.assertIn("[笔记网页] TimeoutError 读取超时", issue["detail"])
        self.assertIn("[yt-dlp 兜底] ValueError 下载失败", issue["detail"])
        for secret in ("account-private", "private/session", "private%2Fsession", "issued-private"):
            self.assertNotIn(secret, str(result))

    def test_parse_redacts_unsanitized_parser_details_at_api_boundary(self):
        from backend import parsers

        self.client.post("/api/config", json={"cookies": {"douyin": "sid=private-example"}}).raise_for_status()
        detail = "[页面] HTTP 403\nCookie: sid=private-example; other=header-private\n[兜底] buvid3=guest-private"
        problem = {"url": BAD_URL, "platform": "douyin", "message": "失败 private-example", "detail": detail}
        with patch.object(parsers, "parse_any", return_value=([], [problem])):
            issue, = self.client.post("/api/parse", json={"text": BAD_URL}).json()["errors"]
        self.assertEqual(issue["platform"], "douyin")
        self.assertIn("[页面] HTTP 403", issue["detail"])
        self.assertIn("[兜底]", issue["detail"])
        for secret in ("private-example", "header-private", "guest-private"):
            self.assertNotIn(secret, str(issue))

    def test_error_link_retains_locale_and_redacts_mixed_case_uri_escapes(self):
        cookies = {"bilibili": "lang=zh-CN; sid=review/secret+token"}
        self.client.post("/api/config", json={"cookies": cookies}).raise_for_status()
        url = "https://www.bilibili.com/zh-CN/invalid?debug=review%2fsecret%2Btoken"
        issue, = self.client.post("/api/parse", json={"text": url}).json()["errors"]
        self.assertEqual(issue["url"], "https://www.bilibili.com/zh-CN/invalid?debug=[已隐藏]")
        self.assertIn(issue["url"], issue["detail"])
        self.assertNotIn("review", str(issue))

    def test_error_keeps_http_status_and_hides_raw_header_pairs_and_bare_values(self):
        from backend import parsers

        cookies = {"douyin": "flag=412; preference=1", "bilibili": "theme=light"}
        self.client.post("/api/config", json={"cookies": cookies}).raise_for_status()
        headers = [(b"set-cookie", b"server_only=issued-private; Path=/"), ("Cookie", "new=other-private")]
        detail = (f"[1. 请求] HTTP 412 | light\n[响应头] {headers!r}\n"
                  "[上下文] {'Cookie': 'sid=dict-private', 'status': 403}\n[回显] 412 / 1")
        problem = {"url": BAD_URL, "platform": "douyin", "message": "失败", "detail": detail}
        with patch.object(parsers, "parse_any", return_value=([], [problem])):
            issue, = self.client.post("/api/parse", json={"text": BAD_URL}).json()["errors"]
        self.assertIn("[1. 请求] HTTP 412 | light", issue["detail"])
        self.assertIn("'status': 403", issue["detail"])
        self.assertIn("[回显] [已隐藏] / [已隐藏]", issue["detail"])
        for secret in ("issued-private", "other-private", "dict-private"):
            self.assertNotIn(secret, str(issue))

    def test_missing_parser_reports_error_and_service_stays_available(self):
        with patch.dict(sys.modules, {"backend.parsers": None}):
            response = self.client.post("/api/parse", json={"text": GOOD_URL})
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result["items"], [])
        self.assertTrue(result["errors"][0]["message"])
        self.assertEqual(self.client.get("/api/health").status_code, 200)

    def test_cover_filters_credentials_on_initial_request_and_redirection(self):
        item = parsed_track("https://audio.example.test/music", "https://a.example.test/thumbnail")
        item["headers"].update({"Authorization": "private", "X-Api-Key": "private"})
        self.client.app.state.track_cache[item["id"]] = item
        requests = []
        upstream = []

        def thumbnail(request):
            requests.append(request)
            if request.url.host == "a.example.test":
                response = httpx.Response(302, headers={
                    "Location": "https://b.example.test/cover.png",
                    "Set-Cookie": "redirect_key=test; Domain=example.test; Path=/",
                })
            else:
                response = httpx.Response(200, headers={
                    "Content-Type": "image/png", "Set-Cookie": "cdn_key=test",
                }, stream=httpx.ByteStream(COVER))
            upstream.append(response)
            return response

        client = partial(httpx.AsyncClient, transport=httpx.MockTransport(thumbnail))
        with patch.object(httpx, "AsyncClient", client):
            result = self.client.get("/api/cover", params={"track_id": item["id"]},
                                     headers={"Cookie": "local_only=test", "Authorization": "private"})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.content, COVER)
        self.assertEqual(result.headers["content-type"], "image/png")
        self.assertEqual(result.headers["content-security-policy"], "sandbox; default-src 'none'")
        self.assertEqual(result.headers["x-content-type-options"], "nosniff")
        self.assertEqual(result.headers["cache-control"], "private, max-age=600")
        self.assertNotIn("set-cookie", result.headers)
        self.assertEqual([r.url.host for r in requests], ["a.example.test", "b.example.test"])
        self.assertTrue(all(r.is_closed for r in upstream))
        for request in requests:
            for name in ("Referer", "User-Agent"):
                self.assertEqual(request.headers[name], SOURCE_HEADERS[name])
            for name in ("Cookie", "Authorization", "X-Api-Key"):
                self.assertNotIn(name, request.headers)

    def test_cover_rejects_missing_cache_and_invalid_upstream(self):
        item = parsed_track("https://cdn.example.test/audio")
        self.client.app.state.track_cache[item["id"]] = item
        for track_id in ("unknown", item["id"]):
            self.assertEqual(self.client.get("/api/cover", params={"track_id": track_id}).status_code, 404)
        for status, mime, body in ((200, "text/html", b"<html>error</html>"), (403, "image/png", COVER)):
            with self.subTest(status=status, mime=mime):
                with media_server({"/cover.png": (body, mime)}, status=status) as base:
                    item["cover_url"] = base + "/cover.png"
                    result = self.client.get("/api/cover", params={"track_id": item["id"]})
                    self.assertEqual(result.status_code, 502, result.text)
                    self.assertNotIn("<html>", result.text)

    def test_stream_uses_same_track_mirror_with_range_and_scoped_headers(self):
        item = parsed_track("https://primary.test/audio")
        item["stream_backups"] = ["https://backup.test/audio"]
        item["headers"]["Authorization"] = "test-auth"
        self.client.app.state.track_cache[item["id"]] = item
        for failure in ("connect", 503):
            requests = []

            def serve(request):
                requests.append(request)
                if request.url.host == "primary.test":
                    if failure == "connect":
                        raise httpx.ConnectError("CDN unavailable", request=request)
                    return httpx.Response(failure)
                return httpx.Response(206, headers={"Content-Range": "bytes 1-2/4"},
                                      stream=httpx.ByteStream(b"bc"))

            client = partial(httpx.AsyncClient, transport=httpx.MockTransport(serve))
            with self.subTest(failure=failure), patch.object(httpx, "AsyncClient", client):
                response = self.client.get("/api/stream", params={"track_id": item["id"]},
                                           headers={"Range": "bytes=1-2"})
                self.assertEqual((response.status_code, response.content), (206, b"bc"))
                self.assertEqual(response.headers["content-range"], "bytes 1-2/4")
                main, mirror = requests
                self.assertIn("Cookie", main.headers)
                for header in ("Cookie", "Authorization"):
                    self.assertNotIn(header, mirror.headers)
                self.assertEqual(mirror.headers["Range"], "bytes=1-2")
                self.assertEqual(mirror.headers["Referer"], SOURCE_HEADERS["Referer"])

    def test_cover_recovers_from_transient_upstream_disconnect(self):
        item = parsed_track("https://primary.test/audio", "https://images.test/cover")
        self.client.app.state.track_cache[item["id"]] = item
        attempts = []

        def serve(request):
            attempts.append(request)
            if len(attempts) == 1:
                raise httpx.RemoteProtocolError("connection closed", request=request)
            return httpx.Response(200, headers={"Content-Type": "image/png"}, stream=httpx.ByteStream(COVER))

        with patch.object(httpx, "AsyncClient", partial(httpx.AsyncClient, transport=httpx.MockTransport(serve))):
            cover = self.client.get("/api/cover", params={"track_id": item["id"]})
        self.assertEqual((cover.status_code, cover.content), (200, COVER))
        self.assertEqual(len(attempts), 2)

    def test_download_from_parser_cache_and_reject_invalid_batch_atomically(self):
        resources = {"/audio": (sample_wav(), "audio/wav"), "/cover.png": (COVER, "image/png")}
        with media_server(resources) as base:
            item = parsed_track(base + "/audio", base + "/cover.png")
            parser = types.ModuleType("backend.parsers")
            parser.extract_urls = Mock(return_value=[GOOD_URL])
            parser.parse_any = Mock(return_value=([item], []))
            with patch.dict(sys.modules, {"backend.parsers": parser}):
                parsed = self.client.post("/api/parse", json={"text": GOOD_URL})
            self.assertEqual(parsed.status_code, 200, parsed.text)
            self.assertEqual(parsed.json(), {"items": [item], "errors": []})
            thumbnail = self.client.get("/api/cover", params={"track_id": item["id"]})
            self.assertEqual(thumbnail.status_code, 200, thumbnail.text)
            self.assertEqual(thumbnail.content, COVER)

            task = {
                "track_id": item["id"], "title": "用户自定义曲名", "format": "mp3",
                "start_sec": 0.25, "end_sec": 0.85, "save_dir": str(self.save), "subfolder": "节选",
            }
            mixed = [task, {**task, "end_sec": 0.20}]
            rejected = self.client.post("/api/download", json={"tasks": mixed})
            self.assertTrue(400 <= rejected.status_code < 500, rejected.text)
            self.assertEqual(self.client.get("/api/tasks").json()["tasks"], [])
            row, = self.wait_for_tasks(self.enqueue([task]))
        self.assertEqual(row["status"], "done", row)
        path = Path(row["output_path"])
        self.assertEqual(path.parent, self.save / "节选")
        tags = MP3(path).tags
        self.assertEqual(tags["TIT2"].text, [task["title"]])
        self.assertEqual(tags["TPE1"].text, [item["author"]])
        self.assertEqual(tags.getall("APIC")[0].data, COVER)

    def test_queue_concurrency_collisions_and_failed_output_cleanup(self):
        active = peak = 0
        batch_ready = threading.Event()
        release = threading.Event()

        async def fake_process(task, destination, report):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            try:
                report("downloading", 10)
                if active == 3:
                    batch_ready.set()
                while not release.is_set():
                    await asyncio.sleep(0.01)
                report("converting", 80)
                destination.write_bytes(b"fixture")
                if task["track_id"] == "broken":
                    raise RuntimeError("模拟转码失败")
            finally:
                active -= 1

        task = self.task("http://127.0.0.1/media")
        task["title"] = "同名:作品?"
        tasks = [{**task, "track_id": str(i)} for i in range(4)] + [{**task, "track_id": "broken"}]
        with patch("backend.core.audio_proc.process_audio", new=fake_process):
            ids = self.enqueue(tasks)
            try:
                self.assertTrue(batch_ready.wait(5), "并发转码未启动")
                current = self.client.get("/api/tasks").json()["tasks"]
                self.assertEqual(sum(t["status"] == "queued" for t in current), 2)
            finally:
                release.set()
            rows = self.wait_for_tasks(ids)
        self.assertEqual(peak, 3)
        for row in rows[:4]:
            self.assertEqual(row["status"], "done", row)
            self.assertEqual(row["progress"], 100)
        self.assertEqual(rows[-1]["status"], "error")
        self.assertTrue(rows[-1]["error"])
        paths = {Path(row["output_path"]) for row in rows[:4]}
        self.assertEqual(len(paths), 4)
        self.assertEqual(paths, set((self.save / "现场").iterdir()))
        for path in paths:
            self.assertNotRegex(path.name, r'[<>:"/\\|?*]')
            self.assertEqual(path.read_bytes(), b"fixture")
        self.assertTrue((self.data / "history.json").is_file())
        with TestClient(create_app(data_dir=self.data)) as reopened:
            history = reopened.get("/api/history").json()["history"]
            self.assertEqual({row["id"] for row in history}, set(ids[:4]))
            self.assertEqual({row["status"] for row in history}, {"done"})
            self.assertEqual(paths, {Path(row["output_path"]) for row in history})

    def test_expired_download_refreshes_only_the_matching_track_and_cache(self):
        from backend import parsers

        cached = parsed_track("https://stale.test/audio")
        cache = self.client.app.state.track_cache
        cache[cached["id"]] = cached
        self.client.post("/api/config", json={"cookies": {"bilibili": "session=fixture"}}).raise_for_status()
        cookies = self.client.get("/api/config").json()["cookies"]
        fresh = {**cached, "stream_url": "https://fresh.test/audio", "stream_backups": ["https://mirror.test/audio"],
                 "headers": {"X-Audio": "new"}, "title": "解析器标题"}
        other = {**fresh, "id": "different-part", "stream_url": "https://wrong.test/audio"}
        sound = sample_wav()
        requested = []

        def upstream(request):
            requested.append((request.url.host, request.headers.get("range")))
            if request.url.host == "stale.test":
                return httpx.Response(403)
            self.assertEqual(request.url.host, "fresh.test")
            self.assertEqual(request.headers["X-Audio"], "new")
            self.assertNotIn("Cookie", request.headers)
            return httpx.Response(206, headers={"Content-Range": f"bytes 0-{len(sound)-1}/{len(sound)}"},
                                  stream=httpx.ByteStream(sound))

        client = partial(httpx.AsyncClient, transport=httpx.MockTransport(upstream))
        task = {"track_id": cached["id"], "save_dir": str(self.save), "title": "用户裁剪片段", "end_sec": 0.5}
        with patch.object(parsers, "parse_any", return_value=([other, fresh], [])) as parse, \
                patch.object(httpx, "AsyncClient", client):
            rows = self.wait_for_tasks(self.enqueue([task, {**task, "format": "m4a"}]))
        self.assertEqual([row["status"] for row in rows], ["done", "done"], rows)
        parse.assert_called_once_with(cached["url"], cookies)
        self.assertEqual(requested.count(("stale.test", "bytes=0-")), 2)
        self.assertEqual(requested.count(("fresh.test", "bytes=0-")), 2)
        self.assertEqual(set(cache), {cached["id"]})
        for field in ("stream_url", "headers", "stream_backups"):
            self.assertEqual(cache[cached["id"]][field], fresh[field])
        self.assertEqual(MP3(rows[0]["output_path"]).tags["TIT2"].text, [task["title"]])

    def test_standalone_download_with_source_url_rejects_wrong_track_on_refresh(self):
        from backend import parsers

        task = {**self.task("https://expired.test/audio"), "url": GOOD_URL}
        wrong = {**parsed_track("https://other.test/audio"), "id": "wrong-track"}
        client = partial(httpx.AsyncClient, transport=httpx.MockTransport(lambda request: httpx.Response(410)))
        with patch.object(parsers, "parse_any", return_value=([wrong], [])) as parse, \
                patch.object(httpx, "AsyncClient", client):
            row, = self.wait_for_tasks(self.enqueue([task]))
        self.assertEqual(row["status"], "error", row)
        self.assertIn("原音轨", row["error"])
        self.assertEqual(parse.call_count, 1)
        self.assertEqual(parse.call_args.args[0], GOOD_URL)
        self.assertFalse(self.client.app.state.track_cache)
        self.assertFalse((self.data / "history.json").exists())

    def test_legacy_failed_history_is_pruned_only_on_next_success(self):
        self.data.mkdir(exist_ok=True)
        history_path = self.data / "history.json"
        legacy = {"id": "old-success", "output_path": "legacy.mp3"}
        completed_legacy = {**legacy, "status": "done"}
        unfinished = [{"id": "old-error", "status": "error"}, {"id": "old-job", "status": "queued"},
                      {"id": "missing-output"}]
        history_path.write_text(json.dumps([legacy, *unfinished]), encoding="utf-8")
        initial = history_path.read_bytes()
        self.assertEqual(self.client.get("/api/history").json()["history"], [completed_legacy])
        with patch("backend.core.audio_proc.process_audio", side_effect=RuntimeError("模拟失败")):
            row, = self.wait_for_tasks(self.enqueue([self.task("https://media.test/audio")]))
        self.assertEqual(row["status"], "error")
        self.assertEqual(history_path.read_bytes(), initial)

        async def export(task, destination, report):
            destination.write_bytes(b"fixture")

        with patch("backend.core.audio_proc.process_audio", new=export):
            saved, = self.wait_for_tasks(self.enqueue([self.task("https://media.test/audio")]))
        persisted = json.loads(history_path.read_text(encoding="utf-8"))
        self.assertEqual(persisted, [saved, completed_legacy])

    def test_real_mp3_trim_bitrate_and_id3_cover(self):
        wav = sample_wav()
        with media_server({"/media.wav": (wav, "audio/wav"), "/cover.png": (COVER, "image/png")}) as base:
            task = self.task(base + "/media.wav")
            task.update(cover_url=base + "/cover.png", start_sec=0.25, end_sec=0.85)
            row, = self.wait_for_tasks(self.enqueue([task]))
        self.assertEqual(row["status"], "done", row)
        path = Path(row["output_path"])
        self.assertEqual(path.parent, self.save / "现场")
        self.assertEqual(path.suffix, ".mp3")
        audio = MP3(path)
        self.assertAlmostEqual(audio.info.length, 0.60, delta=0.07)
        # Mutagen derives average bitrate from whole padded MP3 frames.
        self.assertEqual(audio.info.bitrate_mode, BitrateMode.CBR)
        self.assertAlmostEqual(audio.info.bitrate, 320000, delta=100)
        pcm = run_ffmpeg("-i", str(path), "-map", "0:a:0", "-f", "s16le", "-ar", "8000", "pipe:1")
        samples = [value for value, in struct.iter_unpack("<h", pcm)]
        self.assertAlmostEqual(len(samples) / 8000, 0.60, delta=0.001)
        for edge in (samples[160:320], samples[-320:-160]):
            self.assertGreater(max(edge), 6000)
        self.assertEqual(audio.tags["TIT2"].text, [task["title"]])
        self.assertEqual(audio.tags["TPE1"].text, [task["author"]])
        pictures = audio.tags.getall("APIC")
        self.assertEqual(len(pictures), 1)
        self.assertTrue(pictures[0].mime.startswith("image/"))
        self.assertTrue(pictures[0].data)

    def test_real_m4a_preserves_aac_frames_and_metadata(self):
        source = Path(self.temp) / "original.m4a"
        run_ffmpeg("-i", "pipe:0", "-c:a", "aac", str(source), input_bytes=sample_wav())
        resources = {"/media.m4a": (source.read_bytes(), "audio/mp4"), "/cover.png": (COVER, "image/png")}
        with media_server(resources) as base:
            task = self.task(base + "/media.m4a", fmt="m4a")
            task["cover_url"] = base + "/cover.png"
            row, = self.wait_for_tasks(self.enqueue([task]))
        self.assertEqual(row["status"], "done", row)
        output = Path(row["output_path"])
        self.assertEqual(output.suffix, ".m4a")
        tags = MP4(output).tags
        self.assertEqual(tags["\xa9nam"], [task["title"]])
        self.assertEqual(tags["\xa9ART"], [task["author"]])
        self.assertTrue(tags["covr"][0])
        adts = ("-map", "0:a:0", "-c:a", "copy", "-f", "adts", "pipe:1")
        self.assertEqual(run_ffmpeg("-i", str(source), *adts), run_ffmpeg("-i", str(output), *adts))


if __name__ == "__main__":
    unittest.main()

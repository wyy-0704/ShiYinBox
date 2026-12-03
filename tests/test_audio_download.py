"""Audio transport negotiation, download integrity and expired media refresh."""

import tempfile
import unittest
from functools import partial
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import httpx

from backend.core import audio_proc


URL = "https://media.test/main"


class AudioDownloadTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.output = self.directory / "source"

    def serve(self, handler):
        client = partial(httpx.AsyncClient, transport=httpx.MockTransport(handler))
        return patch.object(httpx, "AsyncClient", client)

    async def test_range_required_cdn_downloads_all_capped_segments(self):
        for full_request_status in (403, 567):
            seen = []

            def serve(request):
                byte_range = request.headers.get("range")
                seen.append((byte_range, request.headers.get("if-range")))
                if not byte_range:
                    return httpx.Response(full_request_status)
                start = int(byte_range.removeprefix("bytes=").removesuffix("-"))
                body = b"abcdef"[start:start + 2]
                return httpx.Response(206, headers={"Content-Range": f"bytes {start}-{start + 1}/6",
                                                     "ETag": '"stable"'}, content=body)

            with self.subTest(status=full_request_status), self.serve(serve):
                await audio_proc._download(URL, {}, self.output, attempts=1)
                self.assertEqual(self.output.read_bytes(), b"abcdef")
                self.assertEqual(seen, [("bytes=0-", None), ("bytes=2-", '"stable"'), ("bytes=4-", '"stable"')])

    async def test_initial_range_rejection_falls_back_once(self):
        for status in (400, 416):
            for fallback_status in (200, status):
                seen = []

                def serve(request):
                    byte_range = request.headers.get("range")
                    seen.append(byte_range)
                    if byte_range:
                        return httpx.Response(status, content=b"range rejected")
                    return httpx.Response(fallback_status, content=b"complete")

                with self.subTest(status=status, fallback=fallback_status), self.serve(serve):
                    if fallback_status == 200:
                        await audio_proc._download(URL, {}, self.output, attempts=1)
                        self.assertEqual(self.output.read_bytes(), b"complete")
                    else:
                        with self.assertRaises(audio_proc.MediaHTTPError) as caught:
                            await audio_proc._download(URL, {}, self.output)
                        self.assertEqual(caught.exception.status_code, status)
                    self.assertEqual(seen, ["bytes=0-", None])

    async def test_resumed_range_rejection_never_appends_a_full_response(self):
        seen = []

        def serve(request):
            seen.append(request.headers.get("range"))
            if len(seen) == 1:
                return httpx.Response(206, headers={"Content-Range": "bytes 0-1/4"}, content=b"ab")
            return httpx.Response(416)

        with self.serve(serve), self.assertRaises(audio_proc.MediaHTTPError) as caught:
            await audio_proc._download(URL, {}, self.output)
        self.assertEqual(caught.exception.status_code, 416)
        self.assertEqual(seen, ["bytes=0-", "bytes=2-"])

    async def test_second_attempt_remembers_initial_range_rejection(self):
        seen = []
        # open_media tries a single-source recording twice before returning a 503.
        statuses = iter((400, 503, 503, 200))

        def serve(request):
            seen.append(request.headers.get("range"))
            return httpx.Response(next(statuses), content=b"complete")

        with self.serve(serve), patch.object(audio_proc.asyncio, "sleep", new_callable=AsyncMock):
            await audio_proc._download(URL, {}, self.output, attempts=2)
        self.assertEqual(seen, ["bytes=0-", None, None, None])
        self.assertEqual(self.output.read_bytes(), b"complete")

    async def test_process_refreshes_after_mirrors_expire_and_encodes_once(self):
        fresh = {"stream_url": "https://new.test/audio", "headers": {"User-Agent": "fresh-agent"},
                 "title": "parser title"}
        refresh = AsyncMock(return_value=fresh)
        task = {"format": "mp3", "title": "custom title", "stream_url": URL,
                "stream_backups": ["https://old-backup.test/audio"], "refresh_stream": refresh,
                "cover_url": "https://covers.test/image", "headers": {"User-Agent": "old-agent"}}
        seen = []

        def serve(request):
            host = request.url.host
            byte_range = request.headers.get("range")
            seen.append((host, byte_range, request.headers["user-agent"]))
            if host == "media.test" and byte_range == "bytes=0-":
                return httpx.Response(206, headers={"Content-Range": "bytes 0-1/4"}, content=b"xx")
            if host == "new.test":
                return httpx.Response(200, content=b"fresh file")
            return httpx.Response(410 if host == "old-backup.test" else 403)

        async def encode(exe, args, seconds):
            source = Path(args[args.index("-i") + 1])
            self.assertEqual(source.read_bytes(), b"fresh file")
            Path(args[-1]).write_bytes(b"encoded result")

        target = self.directory / "result.mp3"
        with self.serve(serve), patch.object(audio_proc, "_ffmpeg_exe", return_value="ffmpeg"), \
                patch.object(audio_proc, "_run_ffmpeg", side_effect=encode) as ffmpeg, \
                patch.object(audio_proc, "_tag") as tag:
            await audio_proc.process_audio(task, target, Mock())
        self.assertEqual(seen, [("media.test", "bytes=0-", "old-agent"), ("media.test", "bytes=2-", "old-agent"),
                                ("old-backup.test", "bytes=2-", "old-agent"), ("new.test", "bytes=0-", "fresh-agent"),
                                ("covers.test", None, "old-agent")])
        refresh.assert_awaited_once_with()
        ffmpeg.assert_awaited_once()
        self.assertEqual(tag.call_args.args[2:], ("custom title", "", None))
        self.assertEqual(target.read_bytes(), b"encoded result")

    async def test_refresh_only_once_for_expired_main_media(self):
        for status, expected_refreshes in ((403, 1), (410, 1), (404, 0)):
            refresh = AsyncMock(return_value={"stream_url": "https://new.test/audio", "headers": {}})
            seen = []

            def serve(request):
                seen.append(request.url.host)
                return httpx.Response(status)

            with self.subTest(status=status), self.serve(serve), self.assertRaises(audio_proc.MediaHTTPError) as caught:
                await audio_proc._download_track({"stream_url": URL, "refresh_stream": refresh}, self.output, None)
            self.assertEqual(caught.exception.status_code, status)
            self.assertEqual(refresh.await_count, expected_refreshes)
            self.assertEqual(seen, ["media.test", "new.test"] if expected_refreshes else ["media.test"])

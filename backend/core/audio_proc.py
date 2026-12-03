"""Download a parsed track, convert its audio, and embed its metadata."""

from __future__ import annotations

import asyncio
import logging
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from .http_media import open_media, same_origin


_COVER_LIMIT = 12 * 1024 * 1024
_CONTENT_RANGE = re.compile(r"bytes (\d+)-(\d+)/(\d+)", re.IGNORECASE)
_PUBLIC_HEADERS = {"referer", "user-agent", "origin", "accept", "accept-language"}
# Downloaded bytes are a single media file. Playlist demuxers may open other local files.
_MEDIA_FORMATS = (
    "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,mpegts,mpeg,flv,avi,asf,ogg,wav,"
    "aiff,caf,mp3,aac,flac,ape,wv,ac3,eac3,amr,loas"
)
_IMAGE_FORMATS = "gif,webp_anim,webp_pipe,bmp_pipe,tiff_pipe,jpegxl_anim,jpegxl_pipe,mov,mp4,m4a,3gp,3g2,mj2"
_LOG = logging.getLogger(__name__)


def _ffmpeg_exe() -> str:
    binary = shutil.which("ffmpeg")
    if binary:
        return binary
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, RuntimeError) as exc:
        raise RuntimeError("找不到 FFmpeg，请安装 imageio-ffmpeg 或系统 FFmpeg") from exc


class _IncompleteDownload(Exception):
    pass


class _InitialRangeRejected(Exception):
    pass


class MediaHTTPError(RuntimeError):
    def __init__(self, status_code):
        self.status_code = status_code
        super().__init__(f"媒体服务器返回 HTTP {status_code}")


async def _download_once(url, headers, path, progress, limit, backups, prefer_range: bool = True):
    # Some CDNs cap a single 206 reply even when the client requests the whole file.
    written = 0
    validator = None
    total = None
    with path.open("wb") as output:
        while True:
            byte_range = f"bytes={written}-" if written or prefer_range else None
            async with open_media(url, headers, backups=backups, range_header=byte_range, if_range=validator) as resp:
                if written == 0 and prefer_range and resp.status_code in (400, 416):
                    raise _InitialRangeRejected
                resp.raise_for_status()
                partial = resp.status_code == 206
                if partial:
                    match = _CONTENT_RANGE.fullmatch(resp.headers.get("content-range", "").strip())
                    if not match:
                        raise _IncompleteDownload("媒体服务器返回了无效的分段范围")
                    start, end, size = map(int, match.groups())
                    if start != written or not start <= end < size or total not in (None, size):
                        raise _IncompleteDownload("媒体服务器返回的分段不连续")
                    total = size
                    if written == 0:
                        etag = resp.headers.get("etag", "")
                        validator = resp.headers.get("last-modified")
                        if etag and not etag.startswith("W/"):
                            validator = etag
                elif written:
                    raise _IncompleteDownload("媒体在下载过程中已变更")
                elif not resp.headers.get("content-encoding") or resp.headers["content-encoding"] == "identity":
                    length = resp.headers.get("content-length", "")
                    total = int(length) if length.isdecimal() else None

                if limit and total and total > limit:
                    raise ValueError("封面文件过大")
                async for chunk in resp.aiter_bytes(128 * 1024):
                    written += len(chunk)
                    if limit and written > limit:
                        raise ValueError("封面文件过大")
                    output.write(chunk)
                    if progress and total:
                        progress(min(1, written / total))
                if partial and written != end + 1:
                    raise _IncompleteDownload("媒体分段传输不完整")
                if not partial or written == total:
                    break
    if not written or (total is not None and written != total):
        raise _IncompleteDownload("媒体文件传输不完整")


async def _download(url, headers, path, progress=None, limit=None, attempts=3, backups=(), prefer_range: bool = True):
    import httpx

    attempt = 0
    while attempt < attempts:
        try:
            await _download_once(url, headers, path, progress, limit, backups, prefer_range)
            return
        except _InitialRangeRejected:
            prefer_range = False
            continue
        except httpx.InvalidURL as exc:
            raise ValueError("媒体地址无效") from exc
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            if (status not in (408, 429) and status < 500) or attempt + 1 == attempts:
                raise MediaHTTPError(status) from exc
        except (httpx.TransportError, _IncompleteDownload) as exc:
            if attempt + 1 == attempts:
                raise RuntimeError("媒体下载中断或内容不完整") from exc
        await asyncio.sleep(0.35 * (2 ** attempt))
        attempt += 1


async def _download_track(task, source, progress):
    media = task
    refresh = task.get("refresh_stream")
    while True:
        try:
            await _download(media["stream_url"], media.get("headers") or {}, source, progress=progress,
                            backups=media.get("stream_backups") or ())
            return
        except MediaHTTPError as exc:
            if exc.status_code not in (403, 410) or refresh is None:
                raise
            media = await refresh()
            if not isinstance(media, dict) or not media.get("stream_url"):
                raise RuntimeError(f"媒体服务器返回 HTTP {exc.status_code}，重新解析未取得音轨") from exc
            refresh = None


class _FFmpegError(RuntimeError):
    pass


async def _run_ffmpeg(exe, arguments, seconds=None):
    # Popen also works with Uvicorn's Windows selector event loop.
    loop = asyncio.get_running_loop()
    with tempfile.TemporaryFile() as errors:
        command = [exe, "-nostdin", "-hide_banner", "-loglevel", "error", "-nostats", "-y"]
        if seconds is not None:
            command.extend(["-progress", "pipe:1"])
        child = subprocess.Popen(
            command + arguments,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE if seconds is not None else subprocess.DEVNULL,
            stderr=errors,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

        def wait():
            if child.stdout is not None:
                with child.stdout as lines:
                    for line in lines:
                        key, _, value = line.strip().partition(b"=")
                        if key == b"out_time_us" and value.isdigit():
                            loop.call_soon_threadsafe(seconds, int(value) / 1_000_000)
            return child.wait()

        completed = asyncio.create_task(asyncio.to_thread(wait))
        try:
            code = await asyncio.shield(completed)
        except asyncio.CancelledError:
            if child.poll() is None:
                child.kill()
            await completed
            raise
        if code:
            length = errors.seek(0, os.SEEK_END)
            errors.seek(max(0, length - 1200))
            detail = errors.read().decode("utf-8", errors="replace").strip()
            raise _FFmpegError(detail or f"FFmpeg 返回错误码 {code}")


async def _cover(task, directory, exe):
    url = task.get("cover_url")
    if not url:
        return None
    cover = directory / "cover"
    try:
        headers = task.get("headers") or {}
        if not same_origin(url, task["stream_url"]):
            headers = {k: v for k, v in headers.items() if k.lower() in _PUBLIC_HEADERS}
        await asyncio.wait_for(_download(url, headers, cover, limit=_COVER_LIMIT, attempts=1,
                                         prefer_range=False), timeout=15)
        with cover.open("rb") as source:
            signature = source.read(12)
        if signature.startswith(b"\x89PNG\r\n\x1a\n"):
            return "image/png", cover.read_bytes()
        if not signature.startswith(b"\xff\xd8\xff"):
            jpeg = directory / "cover.jpg"
            await _run_ffmpeg(exe, [
                "-protocol_whitelist", "file", "-format_whitelist", _IMAGE_FORMATS, "-i", str(cover),
                "-map", "0:v:0", "-an",
                "-frames:v", "1", "-vf", "scale='min(iw,1600)':-2", "-q:v", "3", str(jpeg),
            ])
            cover = jpeg
        return "image/jpeg", cover.read_bytes()
    except (ValueError, RuntimeError, TimeoutError) as exc:
        # An unavailable thumbnail should not discard an otherwise complete recording.
        _LOG.info("封面无法读取，已保留音频及文字标签 (%s)", type(exc).__name__)
        return None


def _tag(path, fmt, title, author, cover):
    if fmt == "mp3":
        from mutagen.id3 import APIC, TIT2, TPE1
        from mutagen.mp3 import MP3

        audio = MP3(path)
        if audio.tags is None:
            audio.add_tags()
        audio.tags.setall("TIT2", [TIT2(encoding=1, text=[title])])
        audio.tags.setall("TPE1", [TPE1(encoding=1, text=[author])])
        if cover:
            mime, data = cover
            audio.tags.setall("APIC", [APIC(encoding=1, mime=mime, type=3, desc="Cover", data=data)])
        audio.save(v2_version=3)
    else:
        from mutagen.mp4 import MP4, MP4Cover

        audio = MP4(path)
        if audio.tags is None:
            audio.add_tags()
        audio.tags["\xa9nam"] = [title]
        audio.tags["\xa9ART"] = [author]
        if cover:
            mime, data = cover
            image_format = MP4Cover.FORMAT_PNG if mime == "image/png" else MP4Cover.FORMAT_JPEG
            audio.tags["covr"] = [MP4Cover(data, imageformat=image_format)]
        audio.save()
    if audio.info.length <= 0:
        raise ValueError("裁剪范围内没有音频")


async def process_audio(task: dict, destination: Path, report) -> None:
    """Write one complete, tagged audio file. Report progress on the event loop."""
    fmt = task["format"]
    if fmt not in ("mp3", "m4a"):
        raise ValueError("音频格式须为 mp3 或 m4a")
    start = float(task.get("start_sec") or 0)
    end = task.get("end_sec")
    if end is not None:
        end = float(end)
    if not math.isfinite(start) or start < 0 or (end is not None and (not math.isfinite(end) or end <= start)):
        raise ValueError("裁剪时间范围无效")
    duration = (end if end is not None else float(task.get("duration") or 0)) - start
    destination = Path(destination)
    exe = await asyncio.to_thread(_ffmpeg_exe)
    previous = -1

    def update(status, value):
        nonlocal previous
        value = int(value)
        if value > previous:
            previous = value
            report(status, value)

    with tempfile.TemporaryDirectory(prefix="audio-", dir=destination.parent) as work:
        directory = Path(work)
        source = directory / "source"
        encoded = directory / f"encoded.{fmt}"
        update("downloading", 1)
        await _download_track(task, source, lambda frac: update("downloading", 1 + 68 * frac))
        update("converting", 70)
        args = ["-protocol_whitelist", "file", "-format_whitelist", _MEDIA_FORMATS]
        if start:
            # Input seeking plus FFmpeg's default accurate_seek decodes the seek preroll.
            args.extend(["-ss", str(start)])
        args.extend(["-i", str(source)])
        if end is not None:
            args.extend(["-t", str(end - start)])
        args.extend(["-map", "0:a:0", "-vn", "-map_metadata", "-1", "-map_chapters", "-1"])

        def converted(seconds):
            update("converting", 70 + 24 * min(1, seconds / duration))

        progress = converted if duration > 0 else None
        if fmt == "mp3":
            # Low MP3 sample rates cannot represent 320 kbps.
            await _run_ffmpeg(
                exe, args + ["-c:a", "libmp3lame", "-ar", "48000", "-b:a", "320k", str(encoded)], progress,
            )
        else:
            container = ["-movflags", "+faststart", str(encoded)]
            copied = False
            if not start and end is None:
                try:
                    await _run_ffmpeg(exe, args + ["-c:a", "copy"] + container, progress)
                    copied = True
                except _FFmpegError:
                    pass  # The source codec cannot be stored in this M4A container.
            if not copied:
                await _run_ffmpeg(exe, args + ["-c:a", "aac", "-b:a", "256k"] + container, progress)
        update("converting", 95)
        cover = await _cover(task, directory, exe)
        tagging = asyncio.create_task(asyncio.to_thread(
            _tag, encoded, fmt, str(task.get("title") or ""), str(task.get("author") or ""), cover,
        ))
        try:
            await asyncio.shield(tagging)
        except asyncio.CancelledError:
            await tagging
            raise
        os.replace(encoded, destination)
        update("converting", 99)

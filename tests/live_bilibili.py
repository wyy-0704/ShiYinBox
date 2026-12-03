"""Run separately with python -m tests.live_bilibili [share text] against Bilibili."""

from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit

from fastapi.testclient import TestClient
from mutagen.mp3 import MP3

from backend.app import create_app
from backend.core.audio_proc import _ffmpeg_exe


def check_image(exe, data):
    # Decode an actual frame. An HTTP 200 or image-like prefix alone is insufficient.
    pixel = subprocess.run(
        [exe, "-nostdin", "-hide_banner", "-loglevel", "error", "-protocol_whitelist", "pipe",
         "-i", "pipe:0", "-frames:v", "1", "-vf", "scale=1:1", "-pix_fmt", "rgb24",
         "-f", "rawvideo", "pipe:1"],
        input=data, capture_output=True, timeout=20, check=True,
    )
    assert len(pixel.stdout) == 3, "封面无法解码"


def verify(client, share, directory):
    parsed = client.post("/api/parse", json={"text": share})
    parsed.raise_for_status()
    result = parsed.json()
    assert result["items"], result["errors"]
    track = result["items"][0]
    assert track["title"].strip() and track["author"].strip() and track["duration"] >= 3
    assert urlsplit(track["stream_url"]).scheme in ("http", "https")
    query = {"track_id": track["id"]}
    print(f"解析 HTTP {parsed.status_code} | {track['id']} | {track['title']} | "
          f"{track['author']} | {track['duration']} s", flush=True)

    cover = client.get("/api/cover", params=query)
    assert cover.status_code == 200, f"封面 HTTP {cover.status_code}"
    assert cover.headers["content-type"].startswith("image/")
    exe = _ffmpeg_exe()
    check_image(exe, cover.content)
    print(f"封面 HTTP 200 | {cover.headers['content-type']} | {len(cover.content)} bytes", flush=True)

    sample = client.get("/api/stream", params=query, headers={"Range": "bytes=0-1023"})
    assert sample.status_code == 206, f"试听 HTTP {sample.status_code}"
    returned = sample.headers["content-range"]
    assert re.fullmatch(r"bytes 0-1023/\d+", returned) and len(sample.content) == 1024, returned
    print(f"试听 HTTP 206 | {returned} | {len(sample.content)} bytes", flush=True)

    job = client.post("/api/download", json={"tasks": [{
        **query, "format": "mp3", "start_sec": 0, "end_sec": 3, "save_dir": str(directory),
    }]})
    job.raise_for_status()
    job_id, = job.json()["task_ids"]
    deadline = time.monotonic() + 240
    while time.monotonic() < deadline:
        tasks = client.get("/api/tasks")
        tasks.raise_for_status()
        row = next(task for task in tasks.json()["tasks"] if task["id"] == job_id)
        if row["status"] == "error":
            raise AssertionError(row["error"])
        if row["status"] == "done":
            break
        time.sleep(0.25)
    else:
        raise TimeoutError("导出超过 240 秒")

    output = Path(row["output_path"])
    assert output.parent == directory and output.is_file() and output.suffix.lower() == ".mp3"
    audio = MP3(output)
    assert abs(audio.info.length - 3) < 0.1, audio.info.length
    pcm = subprocess.run(
        [exe, "-nostdin", "-hide_banner", "-loglevel", "error", "-i", str(output),
         "-map", "0:a:0", "-ac", "1", "-ar", "48000", "-f", "s16le", "pipe:1"],
        capture_output=True, check=True, timeout=20,
    ).stdout
    decoded_seconds = len(pcm) / (48000 * 2)
    assert abs(decoded_seconds - 3) < 0.001, decoded_seconds
    assert audio.tags["TIT2"].text == [track["title"]]
    assert audio.tags["TPE1"].text == [track["author"]]
    picture, = audio.tags.getall("APIC")
    check_image(exe, picture.data)
    print(f"导出 MP3 帧长 {audio.info.length:.3f} s，解码音频 {decoded_seconds:.3f} s | "
          f"{output.stat().st_size} bytes | "
          f"TIT2、TPE1、APIC ({picture.mime}, {len(picture.data)} bytes)", flush=True)


if __name__ == "__main__":
    share = " ".join(sys.argv[1:]) or "【分享测试】来看看 BV1Y11kzrEMd"
    with tempfile.TemporaryDirectory(prefix="shiyin-live-") as temporary:
        root = Path(temporary)
        with TestClient(create_app(root / "data")) as client:
            verify(client, share, root / "audio")
    assert not root.exists()
    print("已清理本次验收的配置、历史与音频文件")

"""拾音盒 local HTTP service. Launch with python -m backend.app."""

import asyncio
import sys
from contextlib import asynccontextmanager, nullcontext
from functools import partial
from pathlib import Path
from typing import Literal
from urllib.parse import urlencode
from weakref import WeakValueDictionary

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.core import folder_mgr
from backend.core.config_mgr import ConfigManager
from backend.core.http_media import open_media, same_origin
from backend.core.task_mgr import TaskManager


_COVER_TYPES = frozenset({
    "image/jpeg", "image/png", "image/apng", "image/gif", "image/webp", "image/avif", "image/bmp",
})


class ShareText(BaseModel):
    text: str


class ConfigPatch(BaseModel):
    save_dir: str | None = None
    cookies: dict[str, str] | None = None


class FolderCreate(BaseModel):
    parent_dir: str
    name: str


class FolderOpen(BaseModel):
    path: str


class DownloadTask(BaseModel):
    track_id: str = Field(min_length=1)
    url: str = ""
    title: str = ""
    author: str = ""
    cover_url: str = ""
    stream_url: str = ""
    headers: dict[str, str] = Field(default_factory=dict)
    format: Literal["mp3", "m4a"] = "mp3"
    start_sec: float = Field(default=0, ge=0, allow_inf_nan=False)
    end_sec: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    save_dir: str = ""
    subfolder: str = ""


class DownloadBatch(BaseModel):
    tasks: list[DownloadTask]


class LocalFiles(StaticFiles):
    async def check_config(self):
        # A parallel frontend install may finish after the server starts.
        if Path(self.directory).is_dir():
            await super().check_config()

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-store"
        return response


class MediaResponse(StreamingResponse):
    """Hold the upstream socket through ASGI streaming, including early disconnects."""

    def __init__(self, source, response, *, cache_control="private, no-store"):
        self.source = source
        proxied = ("content-type", "content-length", "content-range", "accept-ranges",
                   "content-encoding", "etag", "last-modified")
        headers = {name: response.headers[name] for name in proxied if name in response.headers}
        headers["Cache-Control"] = cache_control
        # A CDN's HTML error page must not execute as part of the local application.
        headers["Content-Security-Policy"] = "sandbox; default-src 'none'"
        headers["X-Content-Type-Options"] = "nosniff"
        super().__init__(response.aiter_raw(), status_code=response.status_code, headers=headers)

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            await self.source.__aexit__(None, None, None)


async def _open_upstream(source):
    import httpx

    try:
        return await source.__aenter__()
    except httpx.TimeoutException as exc:
        raise HTTPException(504, "媒体服务器响应超时") from exc
    except (httpx.HTTPError, httpx.InvalidURL, ValueError) as exc:
        raise HTTPException(502, "无法连接媒体服务器，请重新解析分享链接") from exc


def _download_input(entry, cache, default_dir):
    if entry.end_sec is not None and entry.end_sec <= entry.start_sec:
        raise ValueError("结束时间必须晚于开始时间")
    item = cache.get(entry.track_id, {})
    data = entry.dict()
    for name in ("url", "title", "author", "cover_url", "stream_url"):
        data[name] = data[name] or item.get(name, "")
    if not data["stream_url"]:
        raise ValueError("未找到音轨的媒体地址，请重新解析分享链接")
    # Only inherit parser credentials for the same upstream origin.
    cached_url = item.get("stream_url") or data["stream_url"]
    inherited = item.get("headers", {}) if same_origin(cached_url, data["stream_url"]) else {}
    data["headers"] = {**inherited, **data["headers"]}
    if data["stream_url"] == cached_url and item.get("stream_backups"):
        data["stream_backups"] = item["stream_backups"]
    data["save_dir"] = data["save_dir"] or default_dir
    data["duration"] = item.get("duration", 0)
    return data


def create_app(data_dir: Path | None = None, *, warm_bilibili=False, lan=False) -> FastAPI:
    directory = Path(data_dir) if data_dir is not None else PROJECT_ROOT / "data"
    config = ConfigManager(directory)
    queue = TaskManager(directory)
    cache = {}
    parse_slots = asyncio.Semaphore(3)
    parser_network = nullcontext
    refresh_locks = WeakValueDictionary()

    @asynccontextmanager
    async def lifespan(_):
        nonlocal parser_network
        pool = warmup = None
        await queue.start()
        try:
            if warm_bilibili:
                try:
                    from backend.parsers.bilibili import warm_guest_cookies
                    from backend.parsers.common import PagePool, use_page_pool
                except ImportError:
                    pass  # Optional parsers can be installed after the service starts.
                else:
                    pool = PagePool()
                    parser_network = partial(use_page_pool, pool)

                    def warm():
                        try:
                            cookie = config.get()["cookies"]["bilibili"]
                        except (ValueError, OSError):
                            return
                        if not cookie:
                            warm_guest_cookies()

                    with parser_network():
                        warmup = asyncio.create_task(asyncio.to_thread(warm))
            yield
        finally:
            try:
                if warmup is not None:
                    await warmup
            finally:
                parser_network = nullcontext
                if pool is not None:
                    pool.close()
                await queue.close()

    api = FastAPI(title="拾音盒", version="1.0.0", lifespan=lifespan,
                  docs_url=None, redoc_url=None)
    api.state.track_cache = cache

    def desktop_only():
        if lan:
            raise HTTPException(403, "局域网模式下无法操作电脑目录或修改设置，请在本机模式下操作。")

    @api.get("/api/health")
    async def health():
        return {"ok": True, "version": "1.0.0"}

    @api.post("/api/parse")
    async def parse(body: ShareText):
        from backend.core.parse_service import parse_text

        settings = await asyncio.to_thread(read_config)
        with parser_network():
            result = await parse_text(body.text, settings["cookies"], cache, parse_slots)
        if lan:
            # The server keeps signed URLs and credential-bearing headers for media requests.
            public = ("id", "platform", "title", "author", "duration", "group_title", "chapters")
            result["items"] = [
                {**{key: item[key] for key in public},
                 "cover_url": "/api/cover?" + urlencode({"track_id": item["id"]}) if item["cover_url"] else ""}
                for item in result["items"]
            ]
        return result

    async def refresh_stream(track_id, source_url, original):
        from backend.core.parse_service import TrackItem
        from backend.parsers import parse_any

        # Multiple trims of one track may all encounter the expired URL together.
        lock = refresh_locks.setdefault(track_id, asyncio.Lock())
        async with lock:
            current = cache.get(track_id)
            if current is not None and current is not original:
                return current
            settings = await asyncio.to_thread(read_config)
            async with parse_slots:
                with parser_network():
                    tracks, issues = await asyncio.to_thread(parse_any, source_url, settings["cookies"])
            for data in tracks:
                if data.get("id") == track_id:
                    fresh = TrackItem(**data).dict()
                    # An interactive reparse may already have published a newer entry.
                    if cache.get(track_id) is current:
                        cache[track_id] = fresh
                    return cache[track_id]
            reason = issues[0]["message"] if issues else "分享链接中找不到原音轨"
            raise ValueError(f"刷新音轨直链失败：{reason}")

    @api.get("/api/stream")
    async def stream(track_id: str, request: Request):
        item = cache.get(track_id)
        if item is None:
            raise HTTPException(404, "音轨不存在，请重新解析分享链接")
        source = open_media(item["stream_url"], item["headers"], backups=item.get("stream_backups", ()),
                            range_header=request.headers.get("range"),
                            if_range=request.headers.get("if-range"))
        return MediaResponse(source, await _open_upstream(source))

    @api.get("/api/cover")
    async def cover(track_id: str):
        item = cache.get(track_id)
        if not item or not item.get("cover_url"):
            raise HTTPException(404, "未找到音轨封面，请重新解析分享链接")
        headers = {k: v for k, v in item["headers"].items() if k.lower() in {"referer", "user-agent"}}
        source = open_media(item["cover_url"], headers)
        upstream = await _open_upstream(source)
        media_type = upstream.headers.get("content-type", "").partition(";")[0].strip().lower()
        if upstream.status_code != 200 or media_type not in _COVER_TYPES:
            await source.__aexit__(None, None, None)
            raise HTTPException(502, "封面服务器未返回有效图片")
        return MediaResponse(source, upstream, cache_control="private, max-age=600")

    def read_config():
        try:
            return config.get()
        except (ValueError, OSError) as exc:
            raise HTTPException(500, f"无法读取本地配置：{exc}") from exc

    @api.get("/api/config")
    def public_config():
        if lan:
            return {"lan": True, "save_dir": "", "cookies": {}}
        return read_config()

    @api.post("/api/config")
    def write_config(body: ConfigPatch):
        desktop_only()
        try:
            return config.update(body.dict(exclude_none=True))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(500, f"无法保存本地配置：{exc}") from exc

    @api.post("/api/folders/pick")
    def pick():
        desktop_only()
        try:
            return {"path": folder_mgr.pick_folder()}
        except (RuntimeError, OSError) as exc:
            raise HTTPException(503, str(exc)) from exc

    @api.post("/api/folders/create")
    def create_folder(body: FolderCreate):
        desktop_only()
        try:
            return {"path": folder_mgr.create_folder(body.parent_dir, body.name)}
        except (ValueError, OSError) as exc:
            raise HTTPException(400, str(exc)) from exc

    @api.post("/api/folders/open")
    def open_folder(body: FolderOpen):
        desktop_only()
        try:
            path = Path(body.path).expanduser()
            if not path.exists() and path.resolve() == Path(read_config()["save_dir"]):
                path.mkdir(parents=True, exist_ok=True)
            folder_mgr.open_folder(body.path)
        except (ValueError, OSError) as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"ok": True}

    @api.post("/api/download")
    async def download(body: DownloadBatch):
        if not body.tasks:
            raise HTTPException(400, "请选择至少一条音轨")
        if lan:
            for entry in body.tasks:
                if entry.save_dir or entry.url or entry.stream_url or entry.cover_url or entry.headers:
                    raise HTTPException(403, "局域网模式仅可导出已解析的音轨，文件保存在电脑设置的目录中。")
                if entry.track_id not in cache:
                    raise HTTPException(400, "未找到音轨，请重新解析分享链接")
        settings = await asyncio.to_thread(read_config)
        try:
            tasks = [_download_input(entry, cache, settings["save_dir"]) for entry in body.tasks]
            for task in tasks:
                if task["url"]:
                    track_id = task["track_id"]
                    task["refresh_stream"] = partial(refresh_stream, track_id, task["url"], cache.get(track_id))
            return {"task_ids": queue.enqueue(tasks)}
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @api.get("/api/tasks")
    async def tasks():
        return {"tasks": visible_records(queue.list_tasks())}

    def visible_records(rows):
        if not lan:
            return rows
        fields = ("id", "task_id", "track_id", "title", "author", "format", "status", "progress",
                  "error", "created_at", "finished_at")
        return [{key: row[key] for key in fields if key in row} for row in rows]

    @api.get("/api/history")
    def history():
        try:
            return {"history": visible_records(queue.history())}
        except (ValueError, OSError) as exc:
            raise HTTPException(500, f"无法读取下载历史：{exc}") from exc

    api.mount("/", LocalFiles(directory=PROJECT_ROOT / "frontend", html=True, check_dir=False),
              name="frontend")
    return api


def main():
    import argparse
    import uvicorn

    parser = argparse.ArgumentParser(description="拾音盒 PC 工作台")
    parser.add_argument("--lan", action="store_true", help="允许同一局域网的手机访问工作台")
    args = parser.parse_args()
    if args.lan:
        from launcher.lan import access_urls

        urls = access_urls(18923)
        print("局域网模式 · 在同一 Wi-Fi 的手机浏览器中打开", flush=True)
        for url in urls:
            print(url, flush=True)
        if not urls:
            print("请用 ipconfig 查看 WLAN 的 IPv4 地址，在手机打开 http://电脑IPv4地址:18923", flush=True)
    uvicorn.run(create_app(warm_bilibili=True, lan=args.lan),
                host="0.0.0.0" if args.lan else "127.0.0.1", port=18923,
                ws="none", access_log=False, proxy_headers=False)


if __name__ == "__main__":
    main()
else:
    app = create_app(warm_bilibili=True)
    track_cache = app.state.track_cache

import asyncio
import json
import os
import tempfile
import uuid
from datetime import datetime, timezone
from itertools import count
from pathlib import Path
from threading import Lock

from .config_mgr import write_json
from .folder_mgr import output_folder, safe_filename


_history_lock = Lock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _publish(staged: Path, directory: Path, stem: str) -> Path:
    """Publish complete media without replacing a concurrent download or user file."""
    if staged.stat().st_size == 0:
        raise ValueError("转码结果为空")
    for number in count(1):
        suffix = "" if number == 1 else f" ({number})"
        candidate = directory / f"{stem}{suffix}{staged.suffix}"
        try:
            if os.name == "nt":
                staged.rename(candidate)  # Windows rename fails if the destination exists.
            else:
                os.link(staged, candidate)
        except FileExistsError:
            continue
        return candidate


class TaskManager:
    def __init__(self, data_dir: Path):
        self.path = Path(data_dir) / "history.json"
        self._rows = {}
        self._rows_lock = Lock()
        self._queue = None
        self._workers = []

    async def start(self) -> None:
        if self._queue is None:
            self._queue = asyncio.Queue()
            self._workers = [asyncio.create_task(self._worker(self._queue)) for _ in range(3)]

    async def close(self) -> None:
        queue = self._queue
        if queue is None:
            return
        self._queue = None
        for worker in self._workers:
            worker.cancel()
        await asyncio.gather(*self._workers, return_exceptions=True)
        self._workers.clear()
        pending = []
        while not queue.empty():
            task_id, _ = queue.get_nowait()
            queue.task_done()
            pending.append(task_id)
        if pending:
            await self._finish(pending, "error", "", "服务已关闭，下载已停止")

    def enqueue(self, tasks: list[dict]) -> list[str]:
        queue = self._queue
        if queue is None:
            raise RuntimeError("下载服务尚未启动")
        jobs = []
        for task in tasks:
            if task.get("format") not in ("mp3", "m4a"):
                raise ValueError("音频格式应为 mp3 或 m4a")
            task_id = uuid.uuid4().hex
            row = {
                "id": task_id, "task_id": task_id, "track_id": task["track_id"],
                "title": task.get("title", ""), "author": task.get("author", ""),
                "format": task["format"], "status": "queued", "progress": 0,
                "output_path": "", "error": "", "created_at": _now(), "finished_at": None,
            }
            jobs.append((row, dict(task)))
        with self._rows_lock:
            for row, spec in jobs:
                self._rows[row["id"]] = row
                queue.put_nowait((row["id"], spec))
        return [row["id"] for row, _ in jobs]

    def list_tasks(self) -> list[dict]:
        with self._rows_lock:
            return [row.copy() for row in reversed(self._rows.values())]

    def _read_history(self) -> list[dict]:
        try:
            records = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            return []
        except (json.JSONDecodeError, UnicodeError) as exc:
            raise ValueError("history.json 格式无效，无法读取下载历史") from exc
        if not isinstance(records, list) or not all(isinstance(row, dict) for row in records):
            raise ValueError("history.json 中的下载历史格式无效")
        completed = []
        for row in records:
            # Early successful exports recorded their output path without a status.
            if "status" not in row and row.get("output_path"):
                row["status"] = "done"
            if row.get("status") == "done":
                completed.append(row)
        return completed

    def history(self) -> list[dict]:
        with _history_lock:
            return self._read_history()

    def _report(self, task_id: str, status: str, progress: float) -> None:
        with self._rows_lock:
            row = self._rows[task_id]
            row.update(status=status, progress=max(row["progress"], min(99.9, float(progress))))

    def _record(self, ids: list[str], status: str, output: str, error: str) -> None:
        finished = _now()
        with self._rows_lock:
            rows = [self._rows[task_id].copy() for task_id in ids]
        for row in rows:
            row.update(status=status, error=error, output_path=output, finished_at=finished)
            if status == "done":
                row["progress"] = 100
        if status == "done":
            try:
                with _history_lock:
                    write_json(self.path, rows + self._read_history())
            except (OSError, ValueError) as exc:
                for row in rows:
                    row.update(status="error", error=f"音频已保存；保存下载历史失败：{exc}")
        with self._rows_lock:
            for row in rows:
                self._rows[row["id"]] = row

    async def _finish(self, ids: list[str], status: str, output: str, error: str) -> None:
        # A shutdown during disk I/O must leave the completed file and history consistent.
        writer = asyncio.create_task(asyncio.to_thread(self._record, ids, status, output, error))
        try:
            await asyncio.shield(writer)
        except asyncio.CancelledError:
            await writer
            raise

    async def _worker(self, queue: asyncio.Queue) -> None:
        while True:
            task_id, task = await queue.get()
            try:
                await self._run(task_id, task)
            finally:
                queue.task_done()

    async def _run(self, task_id: str, task: dict) -> None:
        def report(status: str, progress: float) -> None:
            self._report(task_id, status, progress)

        output = ""
        try:
            from . import audio_proc

            report("downloading", 0)
            directory = output_folder(task["save_dir"], task.get("subfolder", ""))
            stem = safe_filename(task.get("title") or task["track_id"])
            with tempfile.TemporaryDirectory(prefix=".shiyin-", dir=directory) as work:
                staged = Path(work) / ("audio." + task["format"])
                staged.touch(exist_ok=False)
                await audio_proc.process_audio(task, staged, report)
                output = str(_publish(staged, directory, stem))
        except asyncio.CancelledError:
            await self._finish([task_id], "error", output, "服务已关闭，下载已停止")
            raise
        except Exception as exc:
            await self._finish([task_id], "error", output, str(exc) or type(exc).__name__)
        else:
            await self._finish([task_id], "done", output, "")

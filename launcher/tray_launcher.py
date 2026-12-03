"""Windows desktop entry point for the local ShiyinBox service."""

import os
import sys
import time
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
HOST, PORT = "127.0.0.1", 18923
HOME_URL = f"http://{HOST}:{PORT}"
LOG = ROOT / "launcher" / "logs" / "service.log"
START_TIMEOUT = 45


def healthy():
    import json
    import socket

    deadline = time.monotonic() + 0.2
    payload = bytearray()
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.2)
            sock.connect((HOST, PORT))
            # HTTP/1.0 and Connection: close give this small JSON response a clear end.
            sock.settimeout(max(0.001, deadline - time.monotonic()))
            sock.sendall(f"GET /api/health HTTP/1.0\r\nHost: {HOST}:{PORT}\r\nConnection: close\r\n\r\n".encode("ascii"))
            while len(payload) < 8192:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                sock.settimeout(remaining)
                chunk = sock.recv(2048)
                if not chunk:
                    break
                payload.extend(chunk)
            else:
                return False
        headers, _, body = payload.partition(b"\r\n\r\n")
        status = headers.split(b"\r\n", 1)[0].split()
        if status[0:2] not in ([b"HTTP/1.0", b"200"], [b"HTTP/1.1", b"200"]):
            return False
        data = json.loads(body)
        return isinstance(data, dict) and data.get("ok") is True
    except (OSError, ValueError):
        return False


def report_error(message):
    if sys.stderr is not None:
        print(message, file=sys.stderr)
    else:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, str(message), "拾音盒", 0x10)


def open_home():
    os.startfile(HOME_URL)


class LifecycleLock:
    """Serialize service changes across shortcuts, the tray and the stop command."""

    def __init__(self, wait_ms):
        import ctypes
        import hashlib
        from ctypes import wintypes

        key = hashlib.sha256(os.path.normcase(str(ROOT)).encode("utf-8")).hexdigest()
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        self.kernel.CreateMutexW.restype = wintypes.HANDLE
        self.kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        self.kernel.WaitForSingleObject.restype = wintypes.DWORD
        self.kernel.ReleaseMutex.argtypes = self.kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        self.handle = self.kernel.CreateMutexW(None, False, "Local\\ShiyinBox.Service." + key)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        result = self.kernel.WaitForSingleObject(self.handle, wait_ms)
        if result not in (0, 0x80):  # WAIT_OBJECT_0 or an abandoned mutex we now own
            self.kernel.CloseHandle(self.handle)
            if result == 258:
                raise RuntimeError("另一个启动或停止操作仍在进行，请稍后重试。")
            raise ctypes.WinError(ctypes.get_last_error())

    def release(self):
        if self.handle:
            self.kernel.ReleaseMutex(self.handle)
            self.kernel.CloseHandle(self.handle)
            self.handle = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.release()


def start_backend():
    import subprocess
    from ownership import listener_pids, stop_backend

    if listener_pids(PORT):
        if healthy():
            return None
        raise RuntimeError(f"端口 {PORT} 已被占用，拾音盒健康检查未通过。")

    pythonw = ROOT / ".venv" / "Scripts" / "pythonw.exe"
    if not pythonw.is_file():
        raise RuntimeError("请先双击「安装依赖.bat」，完成后再启动。")
    LOG.parent.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    with LOG.open("ab") as output:
        output.write(time.strftime("\n[%Y-%m-%d %H:%M:%S] Starting ShiyinBox\n").encode("ascii"))
        output.flush()
        process = subprocess.Popen(
            [str(pythonw), "-m", "uvicorn", "backend.app:app", "--host", HOST, "--port", str(PORT)],
            cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    deadline = time.monotonic() + START_TIMEOUT
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"后端启动失败（退出码 {process.returncode}）。\n日志：{LOG}")
        if healthy():
            return process
        time.sleep(0.035)
    stop_backend(ROOT, process, port=PORT)
    raise RuntimeError(f"后端在 {START_TIMEOUT} 秒内未就绪。\n日志：{LOG}")


def open_audio_folder():
    import json
    import winreg

    config = ROOT / "data" / "config.json"
    try:
        settings = json.loads(config.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        settings = {}
    if settings.get("save_dir"):
        directory = Path(settings["save_dir"]).expanduser()
        if not directory.is_absolute():
            directory = ROOT / directory
    else:
        home = Path.home()
        desktop = home / "Desktop"
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as key:
                desktop = Path(os.path.expandvars(winreg.QueryValueEx(key, "Desktop")[0]))
        except OSError:
            pass
        base = desktop if desktop.is_dir() or not (home / "Downloads").is_dir() else home / "Downloads"
        directory = base / "拾音盒音频"
    directory.mkdir(parents=True, exist_ok=True)
    os.startfile(str(directory.resolve()))


def stop_service(process=None):
    from ownership import stop_backend

    if not stop_backend(ROOT, process, port=PORT):
        raise RuntimeError(f"端口 {PORT} 仍被占用。未能确认或停止本项目的后端。")


def stop_all():
    from tray import request_tray_exit, tray_pid

    with LifecycleLock((START_TIMEOUT + 10) * 1000):
        pid = tray_pid()
        try:
            stop_service()
        finally:
            if pid:
                request_tray_exit(expected_pid=pid)
                deadline = time.monotonic() + 5
                while tray_pid() == pid:
                    if time.monotonic() >= deadline:
                        raise RuntimeError("服务停止操作已结束，但托盘尚未退出。")
                    time.sleep(0.04)


def launch(no_tray, probed):
    if not probed and healthy():
        open_home()
        return

    with LifecycleLock((START_TIMEOUT + 10) * 1000) as lock:
        process = start_backend()
        try:
            open_home()
        except OSError as exc:
            report_error(f"请用浏览器打开 {HOME_URL}\n{exc}")
        # A concurrent shortcut may have started both the server and its tray.
        if process is None or no_tray:
            return

        from tray import run_tray, tray_pid

        if tray_pid():
            return

        def restart():
            nonlocal process
            with LifecycleLock(0):
                stop_service(process)
                process = start_backend()

        def exit_from_menu():
            with LifecycleLock(0):
                stop_service(process)

        # Keep the mutex until the window exists, closing the stop-during-start gap.
        run_tray(open_home, open_audio_folder, restart, exit_from_menu, on_ready=lock.release)


def main(args):
    if args == ["--stop"]:
        stop_all()
    elif all(arg in {"--no-tray", "--probed"} for arg in args):
        launch("--no-tray" in args, "--probed" in args)
    else:
        raise ValueError("可用参数：--no-tray 或 --stop")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except Exception as exc:
        report_error(str(exc))
        sys.exit(1)

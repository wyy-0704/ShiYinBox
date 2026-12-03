"""Install the local server dependencies into the project's Windows venv."""

import os
from pathlib import Path
import shutil
import subprocess
import sys


PROJECT = Path(__file__).resolve().parent.parent
REQUIREMENTS = PROJECT / "backend" / "requirements.txt"


def run_module(*args, quiet=False):
    streams = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL} if quiet else {}
    return subprocess.run([sys.executable, "-m", *args], cwd=PROJECT, **streams).returncode


def pip_install(*args):
    mirrors = [
        os.environ.get("PIP_INDEX_URL"),
        "https://pypi.tuna.tsinghua.edu.cn/simple",
        "https://pypi.org/simple",
    ]
    for attempt, index in enumerate(dict.fromkeys(filter(None, mirrors))):
        if attempt:
            print("正在切换软件源并重试…", flush=True)
        result = run_module(
            "pip", "--disable-pip-version-check", "install", "--retries", "1",
            "--timeout", "12", "--index-url", index, *args,
        )
        if result == 0:
            return True
    return False


def ffmpeg_works(executable):
    if not executable:
        return False
    try:
        probe = subprocess.run(
            [executable, "-version"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return probe.returncode == 0 and b"ffmpeg version" in probe.stdout.lower()


def find_ffmpeg():
    executable = shutil.which("ffmpeg")
    if ffmpeg_works(executable):
        return executable
    try:
        import imageio_ffmpeg

        executable = imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, RuntimeError, OSError):
        return None
    return executable if ffmpeg_works(executable) else None


def main():
    if Path(sys.prefix).resolve() != (PROJECT / ".venv").resolve():
        print("请从项目根目录运行「安装依赖.bat」。")
        return 1
    if run_module("pip", "--version", quiet=True) and run_module("ensurepip", "--upgrade"):
        print("无法初始化 pip。")
        return 1
    if REQUIREMENTS.is_file():
        print("正在安装后端依赖…", flush=True)
        if not pip_install("-r", str(REQUIREMENTS)):
            print("后端依赖安装失败，请查看上方 pip 输出。")
            return 1
    if run_module("uvicorn", "--version", quiet=True):
        if not pip_install("uvicorn") or run_module("uvicorn", "--version", quiet=True):
            print("Uvicorn 无法运行，请查看上方安装输出。")
            return 1
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        print("正在安装 FFmpeg 的 Windows 可执行程序（imageio-ffmpeg）…", flush=True)
        if pip_install("imageio-ffmpeg"):
            ffmpeg = find_ffmpeg()
    if not ffmpeg:
        print("FFmpeg 运行失败。可将 ffmpeg.exe 加入 PATH 后重新运行安装。")
        return 1
    print(f"FFmpeg 可用：{ffmpeg}")
    print("依赖已就绪。请双击「启动拾音盒.vbs」。")
    return 0


if __name__ == "__main__":
    sys.exit(main())

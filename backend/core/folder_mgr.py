import os
import re
from pathlib import Path, PureWindowsPath
from threading import Lock


_invalid_chars = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_reserved_name = re.compile(r"^(CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³])$", re.I)
_dialog_lock = Lock()


def _reserved(name: str) -> bool:
    return bool(_reserved_name.fullmatch(name.partition(".")[0].rstrip(" ")))


def safe_filename(name: str) -> str:
    name = _invalid_chars.sub("_", str(name)).strip(" .")
    # Leave room for the extension and collision suffix on Windows and POSIX.
    name = name.encode("utf-8")[:180].decode("utf-8", "ignore").rstrip(" .") or "未命名音频"
    return "_" + name if _reserved(name) else name


def _directory(value: str) -> Path:
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise ValueError("请选择有效的目录")
    return Path(value).expanduser().resolve()


def _child(parent: Path, parts: list[str]) -> Path:
    child = parent.joinpath(*parts).resolve()
    if not child.is_relative_to(parent):
        raise ValueError("子目录超出了指定的父目录")
    child.mkdir(parents=True, exist_ok=True)
    return child


def create_folder(parent_dir: str, name: str) -> str:
    if (not isinstance(name, str) or not name.strip() or name in (".", "..")
            or name.endswith((" ", ".")) or _invalid_chars.search(name) or _reserved(name)):
        raise ValueError("请输入有效的子目录名称")
    return str(_child(_directory(parent_dir), [name]))


def output_folder(save_dir: str, subfolder: str) -> Path:
    parent = _directory(save_dir)
    if not subfolder:
        return _child(parent, [])
    relative = PureWindowsPath(subfolder)
    parts = subfolder.replace("\\", "/").split("/")
    if relative.anchor or any(part in (".", "..") for part in parts):
        raise ValueError("子目录必须是保存目录内的相对路径")
    return _child(parent, [safe_filename(part) for part in parts if part])


def open_folder(path: str) -> None:
    directory = _directory(path)
    if not directory.is_dir():
        raise ValueError("目录不存在")
    if not hasattr(os, "startfile"):
        raise OSError("打开资源管理器需要 Windows")
    os.startfile(str(directory))


def pick_folder() -> str:
    try:
        import tkinter as tk
        from tkinter import filedialog
    except ImportError as exc:
        raise RuntimeError("当前 Python 缺少 tkinter，无法打开文件夹选择框") from exc

    with _dialog_lock:
        try:
            window = tk.Tk()
            try:
                window.withdraw()
                window.attributes("-topmost", True)
                window.update_idletasks()
                return filedialog.askdirectory(parent=window, title="选择音频保存目录") or ""
            finally:
                window.destroy()
        except tk.TclError as exc:
            raise RuntimeError(f"无法打开文件夹选择框：{exc}") from exc

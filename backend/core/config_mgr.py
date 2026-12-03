import json
import os
import tempfile
from pathlib import Path
from threading import Lock


COOKIE_PLATFORMS = ("bilibili", "douyin", "xiaohongshu")
_config_lock = Lock()


def _default_save_dir() -> str:
    home = Path.home()
    desktop = home / "Desktop"
    if os.name == "nt":
        import winreg

        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
            ) as key:
                desktop = Path(os.path.expandvars(winreg.QueryValueEx(key, "Desktop")[0]))
        except OSError:
            pass
    base = desktop if desktop.is_dir() or not (home / "Downloads").is_dir() else home / "Downloads"
    return str(base / "拾音盒音频")


def write_json(path: Path, value) -> None:
    """Replace a JSON file only after its complete contents have been written."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


class ConfigManager:
    def __init__(self, data_dir: Path):
        self.path = Path(data_dir) / "config.json"

    @staticmethod
    def _merge(config: dict, patch: dict) -> dict:
        if not isinstance(patch, dict):
            raise ValueError("配置需要是 JSON 对象")
        if "save_dir" in patch:
            directory = patch["save_dir"]
            if not isinstance(directory, str) or not directory.strip() or "\x00" in directory:
                raise ValueError("请选择有效的保存目录")
            config["save_dir"] = str(Path(directory).expanduser().resolve())
        if "cookies" in patch:
            cookies = patch["cookies"]
            if not isinstance(cookies, dict):
                raise ValueError("cookies 需要是 JSON 对象")
            for platform in COOKIE_PLATFORMS:
                if platform in cookies:
                    if not isinstance(cookies[platform], str):
                        raise ValueError(f"{platform} Cookie 需要是字符串")
                    config["cookies"][platform] = cookies[platform]
        return config

    def _read(self) -> dict:
        defaults = {"save_dir": _default_save_dir(), "cookies": dict.fromkeys(COOKIE_PLATFORMS, "")}
        try:
            stored = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            return defaults
        except (json.JSONDecodeError, UnicodeError) as exc:
            raise ValueError("config.json 格式无效，无法读取配置") from exc
        return self._merge(defaults, stored)

    def get(self) -> dict:
        with _config_lock:
            config = self._read()
            if not self.path.exists():
                write_json(self.path, config)
            return config

    def update(self, patch: dict) -> dict:
        with _config_lock:
            config = self._merge(self._read(), patch)
            write_json(self.path, config)
            return config

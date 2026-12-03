"""Native Windows notification icon and project-specific tray control."""

import ctypes as C
from ctypes import wintypes as W
import hashlib
import os
from pathlib import Path


_ROOT = os.path.normcase(str(Path(__file__).resolve().parent.parent))
_CLASS_NAME = "ShiyinBox.Tray." + hashlib.sha256(_ROOT.encode("utf-8")).hexdigest()[:24]
_TITLE = "拾音盒"
_WM_TRAY = 0x8001
_WM_DISMISS = 0x8002
_WM_DESTROY, _WM_CLOSE, _WM_TIMER = 2, 16, 0x113
_WM_CONTEXTMENU, _WM_LBUTTONDBLCLK, _WM_RBUTTONUP = 0x7B, 0x203, 0x205
_NIN_KEYSELECT = 0x401
_NIM_ADD, _NIM_MODIFY, _NIM_DELETE, _NIM_SETFOCUS, _NIM_SETVERSION = range(5)
_OPEN, _FOLDER, _RESTART, _EXIT = 1, 2, 3, 4
_WNDPROC = C.WINFUNCTYPE(C.c_ssize_t, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
_user = C.WinDLL("user32", use_last_error=True)
_kernel = C.WinDLL("kernel32", use_last_error=True)
_shell = C.WinDLL("shell32", use_last_error=True)


class _WindowClass(C.Structure):
    _fields_ = [
        ("style", W.UINT), ("proc", _WNDPROC), ("cls_extra", C.c_int),
        ("wnd_extra", C.c_int), ("instance", W.HINSTANCE), ("icon", W.HICON),
        ("cursor", W.HANDLE), ("background", W.HBRUSH), ("menu", W.LPCWSTR),
        ("name", W.LPCWSTR),
    ]


class _NotifyIconData(C.Structure):
    _fields_ = [
        ("size", W.DWORD), ("hwnd", W.HWND), ("id", W.UINT), ("flags", W.UINT),
        ("callback", W.UINT), ("icon", W.HICON), ("tip", W.WCHAR * 128),
        ("state", W.DWORD), ("state_mask", W.DWORD), ("info", W.WCHAR * 256),
        ("version", W.UINT), ("info_title", W.WCHAR * 64), ("info_flags", W.DWORD),
        ("guid", W.BYTE * 16), ("balloon_icon", W.HICON),
    ]


class _Message(C.Structure):
    _fields_ = [
        ("hwnd", W.HWND), ("message", W.UINT), ("wparam", W.WPARAM),
        ("lparam", W.LPARAM), ("time", W.DWORD), ("point", W.POINT),
        ("private", W.DWORD),
    ]


def _signature(library, name, result, *arguments):
    fn = getattr(library, name)
    fn.argtypes, fn.restype = arguments, result
    return fn


_module = _signature(_kernel, "GetModuleHandleW", W.HMODULE, W.LPCWSTR)
_find = _signature(_user, "FindWindowW", W.HWND, W.LPCWSTR, W.LPCWSTR)
_pid = _signature(_user, "GetWindowThreadProcessId", W.DWORD, W.HWND, C.POINTER(W.DWORD))
_post = _signature(_user, "PostMessageW", W.BOOL, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
_register = _signature(_user, "RegisterClassW", W.ATOM, C.POINTER(_WindowClass))
_unregister = _signature(_user, "UnregisterClassW", W.BOOL, W.LPCWSTR, W.HINSTANCE)
_register_message = _signature(_user, "RegisterWindowMessageW", W.UINT, W.LPCWSTR)
_create = _signature(_user, "CreateWindowExW", W.HWND, W.DWORD, W.LPCWSTR, W.LPCWSTR,
                     W.DWORD, C.c_int, C.c_int, C.c_int, C.c_int, W.HWND, W.HMENU,
                     W.HINSTANCE, W.LPVOID)
_destroy = _signature(_user, "DestroyWindow", W.BOOL, W.HWND)
_default = _signature(_user, "DefWindowProcW", C.c_ssize_t, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
_quit = _signature(_user, "PostQuitMessage", None, C.c_int)
_get = _signature(_user, "GetMessageW", C.c_int, C.POINTER(_Message), W.HWND, W.UINT, W.UINT)
_dispatch = _signature(_user, "DispatchMessageW", C.c_ssize_t, C.POINTER(_Message))
_notify = _signature(_shell, "Shell_NotifyIconW", W.BOOL, W.DWORD, C.POINTER(_NotifyIconData))
_timer = _signature(_user, "SetTimer", C.c_size_t, W.HWND, C.c_size_t, W.UINT, W.LPVOID)
_kill_timer = _signature(_user, "KillTimer", W.BOOL, W.HWND, C.c_size_t)
_make_icon = _signature(_user, "CreateIcon", W.HICON, W.HINSTANCE, C.c_int, C.c_int,
                        W.BYTE, W.BYTE, W.LPVOID, W.LPVOID)
_destroy_icon = _signature(_user, "DestroyIcon", W.BOOL, W.HICON)
_make_menu = _signature(_user, "CreatePopupMenu", W.HMENU)
_append = _signature(_user, "AppendMenuW", W.BOOL, W.HMENU, W.UINT, C.c_size_t, W.LPCWSTR)
_destroy_menu = _signature(_user, "DestroyMenu", W.BOOL, W.HMENU)
_cursor = _signature(_user, "GetCursorPos", W.BOOL, C.POINTER(W.POINT))
_foreground = _signature(_user, "SetForegroundWindow", W.BOOL, W.HWND)
_popup = _signature(_user, "TrackPopupMenuEx", W.UINT, W.HMENU, W.UINT, C.c_int,
                    C.c_int, W.HWND, W.LPVOID)
_error_box = _signature(_user, "MessageBoxW", C.c_int, W.HWND, W.LPCWSTR, W.LPCWSTR, W.UINT)


def _tray_window():
    hwnd = _find(_CLASS_NAME, None)
    pid = W.DWORD()
    if hwnd and _pid(hwnd, C.byref(pid)):
        return hwnd, pid.value
    return None, None


def tray_pid():
    """Return the PID of the tray belonging to this project, if present."""
    return _tray_window()[1]


def request_tray_exit(expected_pid=None):
    """Post a tray-only exit request. The caller handles backend shutdown."""
    hwnd, pid = _tray_window()
    if not hwnd or (expected_pid is not None and pid != expected_pid):
        return False
    return bool(_post(hwnd, _WM_DISMISS, 0, 0))


def _audio_icon(instance):
    # A 16px waveform. Spaces are transparent, dots form the dark background.
    pixels = (
        "    ........    ", "  ............  ", " .............. ",
        " ......##...... ", "......####......", "...##..##.......",
        "...##..##..##...", ".#.##..##..##.#.", ".#.##..##..##.#.",
        "...##..##..##...", "...##..##.......", ".......##.......",
        " ......##...... ", " .............. ", "  ............  ",
        "    ........    ",
    )

    def mask(char):
        bits = (sum((c == char) << (15 - i) for i, c in enumerate(row)) for row in pixels)
        return b"".join(row.to_bytes(2, "big") for row in bits)

    icon = _make_icon(instance, 16, 16, 1, 1, mask(" "), mask("#"))
    if not icon:
        raise C.WinError(C.get_last_error())
    return icon


def _choose_action(hwnd, point):
    menu = _make_menu()
    if not menu:
        raise C.WinError(C.get_last_error())
    try:
        for action, label in ((_OPEN, "打开拾音盒"), (_FOLDER, "打开音频保存目录"),
                              (_RESTART, "重启服务"), (0, None), (_EXIT, "彻底退出")):
            if not _append(menu, 0 if label else 0x800, action, label):
                raise C.WinError(C.get_last_error())
        _foreground(hwnd)
        # TPM_RETURNCMD | TPM_NONOTIFY | TPM_RIGHTBUTTON.
        return _popup(menu, 0x182, point.x, point.y, hwnd, None)
    finally:
        _destroy_menu(menu)
        _post(hwnd, 0, 0, 0)


def run_tray(on_open, on_folder, on_restart, on_exit, on_ready=None):
    """Run on the owning thread. on_exit may return False to keep the tray."""
    instance = _module(None)
    taskbar_created = _register_message("TaskbarCreated")
    if not taskbar_created:
        raise C.WinError(C.get_last_error())
    data = _NotifyIconData(size=C.sizeof(_NotifyIconData), id=1, flags=0x87,
                           callback=_WM_TRAY, tip=_TITLE)
    actions = {_OPEN: on_open, _FOLDER: on_folder, _RESTART: on_restart, _EXIT: on_exit}
    modern_events = False

    def add_icon():
        nonlocal modern_events
        if _notify(_NIM_ADD, C.byref(data)) or _notify(_NIM_MODIFY, C.byref(data)):
            _kill_timer(data.hwnd, 1)
            data.version = 4
            modern_events = bool(_notify(_NIM_SETVERSION, C.byref(data)))
        else:
            # Explorer can be absent or still starting when the app starts.
            _timer(data.hwnd, 1, 1500, None)

    @_WNDPROC
    def handle(hwnd, message, wparam, lparam):
        try:
            if message == _WM_TRAY:
                event = lparam & 0xFFFF
                action = 0
                if event == _WM_CONTEXTMENU or (not modern_events and event == _WM_RBUTTONUP):
                    point = W.POINT()
                    if modern_events:
                        point.x = C.c_short(wparam & 0xFFFF).value
                        point.y = C.c_short((wparam >> 16) & 0xFFFF).value
                    if not modern_events or (point.x, point.y) in ((-1, -1), (0, 0)):
                        _cursor(C.byref(point))
                    action = _choose_action(hwnd, point)
                    _notify(_NIM_SETFOCUS, C.byref(data))
                elif event in (_WM_LBUTTONDBLCLK, _NIN_KEYSELECT):
                    action = _OPEN
                if action in actions:
                    result = actions[action]()
                    if action == _EXIT and result is not False:
                        _destroy(hwnd)
            elif message == taskbar_created or (message == _WM_TIMER and wparam == 1):
                add_icon()
            elif message in (_WM_DISMISS, _WM_CLOSE):
                _destroy(hwnd)
            elif message == _WM_DESTROY:
                _notify(_NIM_DELETE, C.byref(data))
                data.hwnd = None
                _quit(0)
            else:
                return _default(hwnd, message, wparam, lparam)
        except Exception as exc:
            _error_box(hwnd, str(exc), _TITLE, 0x10)
        return 0

    window_class = _WindowClass(proc=handle, instance=instance, name=_CLASS_NAME)
    if not _register(C.byref(window_class)):
        raise C.WinError(C.get_last_error())
    try:
        data.icon = _audio_icon(instance)
        # A hidden top-level window receives the shell's TaskbarCreated broadcast.
        data.hwnd = _create(0, _CLASS_NAME, _TITLE, 0, 0, 0, 0, 0, None, None, instance, None)
        if not data.hwnd:
            raise C.WinError(C.get_last_error())
        add_icon()
        if on_ready:
            on_ready()
        msg = _Message()
        while True:
            status = _get(C.byref(msg), None, 0, 0)
            if status == -1:
                raise C.WinError(C.get_last_error())
            if status == 0:
                break
            _dispatch(C.byref(msg))
    finally:
        if data.hwnd:
            _destroy(data.hwnd)
        if data.icon:
            _destroy_icon(data.icon)
        _unregister(_CLASS_NAME, instance)

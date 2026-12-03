"""Identify and stop this project's Windows uvicorn process, including venv redirects."""

import ctypes as c
from ctypes import wintypes as w
from contextlib import ExitStack
from pathlib import Path
import socket
import struct


def _api(dll, name, result, *args):
    function = getattr(dll, name)
    function.restype = result
    function.argtypes = args
    return function


_kernel = c.WinDLL("kernel32", use_last_error=True)
_ptr = c.c_void_p
_out_dword = c.POINTER(w.DWORD)
_open = _api(_kernel, "OpenProcess", w.HANDLE, w.DWORD, w.BOOL, w.DWORD)
_close = _api(_kernel, "CloseHandle", w.BOOL, w.HANDLE)
_image = _api(_kernel, "QueryFullProcessImageNameW", w.BOOL, w.HANDLE, w.DWORD, w.LPWSTR, _out_dword)
_read = _api(_kernel, "ReadProcessMemory", w.BOOL, w.HANDLE, _ptr, _ptr, c.c_size_t, _ptr)
_wait = _api(_kernel, "WaitForSingleObject", w.DWORD, w.HANDLE, w.DWORD)
_kill = _api(_kernel, "TerminateProcess", w.BOOL, w.HANDLE, w.UINT)
_wow = _api(_kernel, "IsWow64Process", w.BOOL, w.HANDLE, c.POINTER(w.BOOL))
_query = _api(c.WinDLL("ntdll"), "NtQueryInformationProcess", w.LONG,
              w.HANDLE, w.ULONG, _ptr, w.ULONG, _ptr)
_tcp = _api(c.WinDLL("iphlpapi"), "GetExtendedTcpTable", w.DWORD,
            _ptr, _out_dword, w.BOOL, w.ULONG, w.DWORD, w.ULONG)
_split = _api(c.WinDLL("shell32"), "CommandLineToArgvW", c.POINTER(w.LPWSTR),
              w.LPCWSTR, c.POINTER(c.c_int))
_free = _api(_kernel, "LocalFree", w.HANDLE, _ptr)
_snapshot = _api(_kernel, "CreateToolhelp32Snapshot", w.HANDLE, w.DWORD, w.DWORD)


class _Entry(c.Structure):
    _fields_ = [
        ("size", w.DWORD), ("usage", w.DWORD), ("pid", w.DWORD), ("heap", c.c_size_t),
        ("module", w.DWORD), ("threads", w.DWORD), ("parent", w.DWORD),
        ("priority", w.LONG), ("flags", w.DWORD), ("image", w.WCHAR * 260),
    ]


_first = _api(_kernel, "Process32FirstW", w.BOOL, w.HANDLE, c.POINTER(_Entry))
_next = _api(_kernel, "Process32NextW", w.BOOL, w.HANDLE, c.POINTER(_Entry))


def listener_pids(port=18923):
    """IPv4 listeners serving the loopback address (including wildcard binds)."""
    size = w.DWORD()
    table = None
    while True:
        status = _tcp(table, c.byref(size), False, socket.AF_INET, 3, 0)
        if status == 0:
            break
        if status != 122:  # ERROR_INSUFFICIENT_BUFFER
            raise c.WinError(status)
        table = c.create_string_buffer(size.value)
    count = struct.unpack_from("<I", table)[0]
    rows = struct.iter_unpack("<I4sH2x4x4xI", table.raw[4:4 + 24 * count])
    return {pid for _, address, net_port, pid in rows
            if address in (b"\0" * 4, socket.inet_aton("127.0.0.1"))
            and socket.ntohs(net_port) == port}


def _children(parent):
    handle = _snapshot(2, 0)  # TH32CS_SNAPPROCESS
    if handle == _ptr(-1).value:
        raise c.WinError(c.get_last_error())
    try:
        entry = _Entry()
        entry.size = c.sizeof(entry)
        found = _first(handle, c.byref(entry))
        while found:
            if entry.parent == parent:
                yield entry.pid
            found = _next(handle, c.byref(entry))
    finally:
        _close(handle)


def _memory(handle, address, size):
    data = c.create_string_buffer(size)
    copied = c.c_size_t()
    if not address or not _read(handle, address, data, size, c.byref(copied)) or copied.value != size:
        raise OSError("无法读取进程启动信息")
    return data.raw


def _process_paths(handle):
    # winternl PEB -> RTL_USER_PROCESS_PARAMETERS. The two pointers and the
    # UNICODE_STRINGs have different alignment in native and WOW64 processes.
    basic = (c.c_size_t * 6)()
    if _query(handle, 0, basic, c.sizeof(basic), None) != 0:
        raise OSError("无法识别进程")
    peb, width = basic[1], c.sizeof(_ptr)
    wow_peb = c.c_size_t()
    if width == 8:
        if _query(handle, 26, c.byref(wow_peb), c.sizeof(wow_peb), None) != 0:
            raise OSError("无法识别进程架构")
        if wow_peb.value:
            peb, width = wow_peb.value, 4
    else:
        caller_wow, target_wow = w.BOOL(), w.BOOL()
        if not _wow(-1, c.byref(caller_wow)) or not _wow(handle, c.byref(target_wow)):
            raise OSError("无法识别进程架构")
        if caller_wow.value and not target_wow.value:
            raise OSError("进程架构不匹配")
    parameters = int.from_bytes(_memory(handle, peb + width * 4, width), "little")

    def string_at(offset):
        descriptor = _memory(handle, parameters + offset, width * 2)
        size = int.from_bytes(descriptor[:2], "little")
        address = int.from_bytes(descriptor[width:], "little")
        return _memory(handle, address, size).decode("utf-16-le")

    return Path(string_at(0x38 if width == 8 else 0x24)), string_at(0x70 if width == 8 else 0x40)


def _server_command(command, port):
    count = c.c_int()
    args = _split(command, c.byref(count))
    if not args:
        return False
    try:
        words = args[:count.value][1:]
    finally:
        _free(args)
    if words in (["-m", "backend.app"], ["-m", "backend.app", "--lan"]):
        return port == 18923
    if words[:3] != ["-m", "uvicorn", "backend.app:app"]:
        return False
    # Accept either ordering of uvicorn's host/port options and its default host.
    tail = words[3:]
    if len(tail) not in (2, 4):
        return False
    options = dict(zip(tail[::2], tail[1::2]))
    return ("--port" in options and options["--port"] == str(port)
            and options.get("--host", "127.0.0.1") == "127.0.0.1"
            and len(options) == len(tail) // 2 and options.keys() <= {"--host", "--port"})


def _interpreters(root):
    venv = root / ".venv"
    folders = [venv / "Scripts"]
    try:
        for line in (venv / "pyvenv.cfg").read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition("=")
            if key.strip().lower() == "home" and value.strip():
                folders.append(Path(value.strip()))
                break
    except (OSError, UnicodeError):
        pass
    return {folder / executable for folder in folders for executable in ("pythonw.exe", "python.exe")}


def _project_process(stack, pid, root, interpreters, port):
    # Hold the same kernel handle across identity checks and termination, so a
    # recycled PID cannot transfer the decision to another process.
    handle = _open(0x100000 | 0x400 | 0x10 | 1, False, pid)
    if not handle:
        return None
    stack.callback(_close, handle)
    capacity = w.DWORD(32768)
    path = c.create_unicode_buffer(capacity.value)
    if not _image(handle, 0, path, c.byref(capacity)) or Path(path.value) not in interpreters:
        return None
    try:
        cwd, command = _process_paths(handle)
        if cwd.resolve() == root and _server_command(command, port):
            return handle
    except (OSError, UnicodeError, ValueError):
        pass
    return None


def _terminate(handle):
    if _wait(handle, 0) == 0:
        return True
    if not _kill(handle, 0):
        return _wait(handle, 0) == 0
    return _wait(handle, 3000) == 0


def stop_backend(root, started=None, *, port=18923):
    """Stop a verified listener and/or our live Popen, even before it binds.

    False means the port is still occupied or a known worker failed to exit.
    A live venv launcher owns a Windows process handle even after termination,
    which prevents its PID from being reused while we find its redirected child.
    """
    root = Path(root).resolve()
    interpreters = _interpreters(root)
    stopped = True
    with ExitStack() as stack:
        if started is not None and started.poll() is None:
            wrapper = _project_process(stack, started.pid, root, interpreters, port)
            if not wrapper:
                return False
            # Stop spawning first, then take the child snapshot. For direct
            # interpreters this also stops the listener itself.
            stopped = _terminate(wrapper)
            for pid in _children(started.pid):
                child = _project_process(stack, pid, root, interpreters, port)
                if child:
                    stopped = _terminate(child) and stopped
        for pid in listener_pids(port):
            listener = _project_process(stack, pid, root, interpreters, port)
            if listener and pid in listener_pids(port):
                stopped = _terminate(listener) and stopped
    return stopped and not listener_pids(port)

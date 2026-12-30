"""Backend Windows: mesma interface do bridge.py via user32.dll (ctypes, sem deps)."""

from __future__ import annotations

import ctypes
import os
import sys
import time
from ctypes import wintypes
from pathlib import Path
from typing import Any

from .bridge import BridgeError, MonitorInfo

_u32 = None
_k32 = None
_exe_cache: dict[int, str] = {}

# Constantes Win32
GWL_EXSTYLE = -20
GWL_STYLE = -16
WS_EX_TOOLWINDOW = 0x00000080
WS_POPUP = 0x80000000
WM_CLOSE = 0x0010
SW_RESTORE = 9
SW_MAXIMIZE = 3
SW_MINIMIZE = 6
SWP_NOZORDER = 0x0001
SWP_NOACTIVATE = 0x0004
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TH32CS_SNAPPROCESS = 0x00000002
MONITORINFOF_PRIMARY = 0x00000001

_SKIP_CLASSES = {
    "Progman",
    "WorkerW",
    "Shell_TrayWnd",
    "Shell_SecondaryTrayWnd",
    "NotifyIconOverflowWindow",
}


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]


class _MONITORINFOEX(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", _RECT),
        ("rcWork", _RECT),
        ("dwFlags", wintypes.DWORD),
        ("szDevice", wintypes.WCHAR * 32),
    ]


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


def _check_platform() -> None:
    if sys.platform != "win32":
        raise BridgeError("Backend Windows disponível apenas no Windows.")


def _user32():
    global _u32
    if _u32 is None:
        _check_platform()
        u = ctypes.windll.user32
        # Protótipos obrigatórios: HWND é ponteiro (64 bits) e sem argtypes
        # o ctypes truncaria os valores.
        u.IsWindow.argtypes = [wintypes.HWND]
        u.IsWindow.restype = wintypes.BOOL
        u.IsWindowVisible.argtypes = [wintypes.HWND]
        u.IsWindowVisible.restype = wintypes.BOOL
        u.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        u.GetWindowTextLengthW.restype = ctypes.c_int
        u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u.GetWindowTextW.restype = ctypes.c_int
        u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u.GetClassNameW.restype = ctypes.c_int
        u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(_RECT)]
        u.GetWindowRect.restype = wintypes.BOOL
        u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        u.GetWindowThreadProcessId.restype = wintypes.DWORD
        u.GetForegroundWindow.argtypes = []
        u.GetForegroundWindow.restype = wintypes.HWND
        u.SetForegroundWindow.argtypes = [wintypes.HWND]
        u.SetForegroundWindow.restype = wintypes.BOOL
        u.BringWindowToTop.argtypes = [wintypes.HWND]
        u.BringWindowToTop.restype = wintypes.BOOL
        u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        u.ShowWindow.restype = wintypes.BOOL
        u.IsIconic.argtypes = [wintypes.HWND]
        u.IsIconic.restype = wintypes.BOOL
        u.IsZoomed.argtypes = [wintypes.HWND]
        u.IsZoomed.restype = wintypes.BOOL
        u.SetWindowPos.argtypes = [
            wintypes.HWND, wintypes.HWND,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT,
        ]
        u.SetWindowPos.restype = wintypes.BOOL
        u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.PostMessageW.restype = wintypes.BOOL
        u.EnumWindows.argtypes = [ctypes.c_void_p, wintypes.LPARAM]
        u.EnumWindows.restype = wintypes.BOOL
        u.EnumDisplayMonitors.argtypes = [
            wintypes.HDC, wintypes.LPCVOID, ctypes.c_void_p, wintypes.LPARAM,
        ]
        u.EnumDisplayMonitors.restype = wintypes.BOOL
        u.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_MONITORINFOEX)]
        u.GetMonitorInfoW.restype = wintypes.BOOL
        gwlp = getattr(u, "GetWindowLongPtrW", None) or u.GetWindowLongW
        gwlp.argtypes = [wintypes.HWND, ctypes.c_int]
        gwlp.restype = ctypes.c_ssize_t
        u._gwlp = gwlp
        _u32 = u
    return _u32


def _kernel32():
    global _k32
    if _k32 is None:
        _check_platform()
        k = ctypes.windll.kernel32
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.OpenProcess.restype = wintypes.HANDLE
        k.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
        ]
        k.QueryFullProcessImageNameW.restype = wintypes.BOOL
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        k.CloseHandle.restype = wintypes.BOOL
        k.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        k.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
        k.Process32FirstW.restype = wintypes.BOOL
        k.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
        k.Process32NextW.restype = wintypes.BOOL
        _k32 = k
    return _k32


def _ensure_dpi_aware() -> None:
    """Garante coordenadas em pixels físicos (per-monitor DPI aware)."""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PER_MONITOR_AWARE_V2
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def try_enable_extension() -> bool:
    return False


def ping() -> dict[str, Any]:
    _user32()
    return {"ok": True, "version": "win32-user32"}


def list_monitors() -> list[MonitorInfo]:
    u = _user32()
    _ensure_dpi_aware()
    raw: list[tuple[str, str, int, int, int, int, bool]] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HANDLE, wintypes.HDC, wintypes.LPCVOID, wintypes.LPARAM)
    def _cb(hmon, _hdc, _lprect, _lparam):
        mi = _MONITORINFOEX()
        mi.cbSize = ctypes.sizeof(_MONITORINFOEX)
        if u.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            r = mi.rcMonitor
            dev = (mi.szDevice or "").rsplit("\\", 1)[-1] or f"DISPLAY{len(raw) + 1}"
            raw.append((dev, dev, r.left, r.top, r.right - r.left, r.bottom - r.top, bool(mi.dwFlags & MONITORINFOF_PRIMARY)))
        return True

    u.EnumDisplayMonitors(None, None, _cb, 0)
    raw.sort(key=lambda t: (not t[6], t[2], t[3]))
    return [
        MonitorInfo(index=i, connector=dev, name=name, x=x, y=y, width=w, height=h, scale=1.0, primary=prim)
        for i, (dev, name, x, y, w, h, prim) in enumerate(raw)
    ]


def _window_text(u: Any, hwnd: wintypes.HWND) -> str:
    n = u.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    u.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def exe_path_from_pid(pid: int) -> str:
    """Caminho completo do executável dono do PID (cacheado)."""
    if not pid or pid <= 0 or sys.platform != "win32":
        return ""
    if pid in _exe_cache:
        return _exe_cache[pid]
    k = _kernel32()
    h = k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        _exe_cache[pid] = ""
        return ""
    try:
        size = wintypes.DWORD(32767)
        buf = ctypes.create_unicode_buffer(size.value)
        path = buf.value if k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)) else ""
    finally:
        k.CloseHandle(h)
    _exe_cache[pid] = path
    return path


def list_windows() -> list[dict[str, Any]]:
    u = _user32()
    _ensure_dpi_aware()
    mons = list_monitors()
    wins: list[dict[str, Any]] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _cb(hwnd, _lparam):
        try:
            if not u.IsWindowVisible(hwnd):
                return True
            if u._gwlp(hwnd, GWL_EXSTYLE) & WS_EX_TOOLWINDOW:
                return True
            cls_buf = ctypes.create_unicode_buffer(256)
            u.GetClassNameW(hwnd, cls_buf, 256)
            cls = cls_buf.value
            if cls in _SKIP_CLASSES:
                return True
            title = _window_text(u, hwnd)
            if not title:
                return True
            rc = _RECT()
            if not u.GetWindowRect(hwnd, ctypes.byref(rc)):
                return True
            pid = wintypes.DWORD(0)
            u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            exe = exe_path_from_pid(int(pid.value))
            stem = Path(exe).stem if exe else ""
            exe_name = Path(exe).name if exe else ""

            cx = (rc.left + rc.right) / 2.0
            cy = (rc.top + rc.bottom) / 2.0
            mon_idx = 0
            for i, m in enumerate(mons):
                if m.contains_point(cx, cy):
                    mon_idx = i
                    break

            style = u._gwlp(hwnd, GWL_STYLE)
            fullscreen = False
            if style & WS_POPUP:
                for m in mons:
                    if (rc.left, rc.top, rc.right, rc.bottom) == (m.x, m.y, m.x + m.width, m.y + m.height):
                        fullscreen = True
                        break

            hwnd_int = int(ctypes.cast(hwnd, ctypes.c_void_p).value or 0)
            wins.append({
                "id": hwnd_int,
                "title": title,
                "wm_class": cls,
                "gtk_app_id": "",
                "app_id": (exe_name or cls).lower(),
                "app_name": stem or cls or title,
                "pid": int(pid.value),
                "monitor": mon_idx,
                "workspace": 0,
                "x": int(rc.left),
                "y": int(rc.top),
                "width": int(rc.right - rc.left),
                "height": int(rc.bottom - rc.top),
                "maximized": bool(u.IsZoomed(hwnd)),
                "minimized": bool(u.IsIconic(hwnd)),
                "fullscreen": fullscreen,
                "has_focus": bool(u.GetForegroundWindow() == hwnd),
            })
        except Exception:
            return True
        return True

    u.EnumWindows(_cb, 0)
    return wins


def place_window(
    window_id: int,
    x: int,
    y: int,
    width: int,
    height: int,
    maximized: bool = False,
    minimized: bool = False,
    fullscreen: bool = False,
    workspace: int = 0,
    monitor: int = -1,
) -> bool:
    u = _user32()
    hwnd = wintypes.HWND(int(window_id))
    if not hwnd or not u.IsWindow(hwnd):
        return False
    if minimized:
        u.ShowWindow(hwnd, SW_MINIMIZE)
        return True
    if maximized or fullscreen:
        u.ShowWindow(hwnd, SW_MAXIMIZE)
    else:
        u.ShowWindow(hwnd, SW_RESTORE)
    return bool(u.SetWindowPos(
        hwnd, None, int(x), int(y), int(width), int(height),
        SWP_NOZORDER | SWP_NOACTIVATE,
    ))


def close_window(window_id: int) -> bool:
    u = _user32()
    hwnd = wintypes.HWND(int(window_id))
    if not hwnd or not u.IsWindow(hwnd):
        return False
    return bool(u.PostMessageW(hwnd, WM_CLOSE, 0, 0))


def activate_window(window_id: int) -> bool:
    u = _user32()
    hwnd = wintypes.HWND(int(window_id))
    if not hwnd or not u.IsWindow(hwnd):
        return False
    u.ShowWindow(hwnd, SW_RESTORE)
    u.BringWindowToTop(hwnd)
    return bool(u.SetForegroundWindow(hwnd))


def ancestor_pids() -> set[int]:
    """PIDs do processo atual e ancestrais via Toolhelp32 (equivale a get_ancestor_pids)."""
    pids = {os.getpid()}
    k = _kernel32()
    snap = k.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    invalid = ctypes.c_void_p(-1).value
    if not snap or snap == invalid:
        return pids
    parents: dict[int, int] = {}
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        ok = k.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            parents[int(entry.th32ProcessID)] = int(entry.th32ParentProcessID)
            ok = k.Process32NextW(snap, ctypes.byref(entry))
    finally:
        k.CloseHandle(snap)
    cur = os.getpid()
    for _ in range(32):
        ppid = parents.get(cur, 0)
        if ppid <= 4 or ppid in pids:
            break
        pids.add(ppid)
        cur = ppid
    return pids

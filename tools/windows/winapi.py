"""Minimal ctypes helpers for window management on Windows."""
from __future__ import annotations

import ctypes
import sys
import time
from ctypes import wintypes
from dataclasses import dataclass

if sys.platform != "win32":  # pragma: no cover
    raise ImportError("Windows only")

user32 = ctypes.WinDLL("user32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi")

WM_CLOSE = 0x0010
SW_RESTORE = 9
GW_OWNER = 4
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
DWMWA_CLOAKED = 14
VK_MENU = 0x12
KEYEVENTF_KEYUP = 0x0002

EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = [EnumWindowsProc, wintypes.LPARAM]
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsIconic.argtypes = [wintypes.HWND]
user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetWindow.restype = wintypes.HWND
user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.GetForegroundWindow.restype = wintypes.HWND
user32.keybd_event.argtypes = [wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_void_p]


@dataclass
class Window:
    hwnd: int
    title: str
    pid: int
    process: str


def _is_cloaked(hwnd: int) -> bool:
    val = ctypes.c_int(0)
    res = dwmapi.DwmGetWindowAttribute(wintypes.HWND(hwnd), DWMWA_CLOAKED, ctypes.byref(val), ctypes.sizeof(val))
    return res == 0 and val.value != 0


def list_windows() -> list[Window]:
    import psutil

    found: list[tuple[int, str, int]] = []

    @EnumWindowsProc
    def cb(hwnd, _lparam):  # noqa: ANN001
        try:
            if not user32.IsWindowVisible(hwnd) or user32.GetWindow(hwnd, GW_OWNER):
                return True
            if user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TOOLWINDOW:
                return True
            n = user32.GetWindowTextLengthW(hwnd)
            if n == 0 or _is_cloaked(hwnd):
                return True
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            found.append((int(hwnd), buf.value, int(pid.value)))
        except Exception:  # noqa: BLE001
            pass
        return True

    user32.EnumWindows(cb, 0)
    out = []
    for hwnd, title, pid in found:
        try:
            name = psutil.Process(pid).name()
        except (psutil.Error, OSError):
            name = ""
        if title in ("Program Manager", "Windows Input Experience"):
            continue
        out.append(Window(hwnd, title, pid, name))
    return out


def close_window(hwnd: int) -> bool:
    return bool(user32.PostMessageW(wintypes.HWND(hwnd), WM_CLOSE, 0, 0))


def focus_window(hwnd: int) -> bool:
    h = wintypes.HWND(hwnd)
    if user32.IsIconic(h):
        user32.ShowWindow(h, SW_RESTORE)
    # Pressing Alt lets a background process take the foreground (Windows focus-steal guard).
    user32.keybd_event(VK_MENU, 0, 0, None)
    user32.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, None)
    ok = bool(user32.SetForegroundWindow(h))
    time.sleep(0.05)
    return ok


def press_vk(vk: int) -> None:
    user32.keybd_event(vk, 0, 0, None)
    user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, None)


def lock_workstation() -> bool:
    return bool(user32.LockWorkStation())

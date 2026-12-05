"""Native Windows (Win32) Overlay, Click-Through & Anti-Cheat-Safe Global Hotkeys.

Uses official Windows `user32.RegisterHotKey` (NOT low-level keyboard hooks like SetWindowsHookEx),
so it requires zero administrator privileges and works cleanly alongside games like Roblox.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import sys
from typing import Callable, Dict, Optional, Tuple

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, Signal

# Win32 Constants
GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000

HWND_TOPMOST = -1
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
SWP_FRAMECHANGED = 0x0020

WM_HOTKEY = 0x0312

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

# Virtual-Key Codes
VK_MAP: Dict[str, int] = {
    "SPACE": 0x20,
    "UP": 0x26,
    "DOWN": 0x28,
    "LEFT": 0x25,
    "RIGHT": 0x27,
    "ESC": 0x1B,
    "TAB": 0x09,
    "-": 0xBD,
    "MINUS": 0xBD,
    "=": 0xBB,
    "PLUS": 0xBB,
    "F1": 0x70, "F2": 0x71, "F3": 0x72, "F4": 0x73,
    "F5": 0x74, "F6": 0x75, "F7": 0x76, "F8": 0x77,
    "F9": 0x78, "F10": 0x79, "F11": 0x7A, "F12": 0x7B,
}
for _c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789":
    VK_MAP[_c] = ord(_c)

IS_WINDOWS = sys.platform == "win32"

if IS_WINDOWS:
    user32 = ctypes.windll.user32
    dwmapi = ctypes.windll.dwmapi

    GetWindowLongW = user32.GetWindowLongW
    SetWindowLongW = user32.SetWindowLongW
    SetWindowPos = user32.SetWindowPos
    RegisterHotKey = user32.RegisterHotKey
    UnregisterHotKey = user32.UnregisterHotKey
    SetForegroundWindow = user32.SetForegroundWindow
    BringWindowToTop = user32.BringWindowToTop
    AllowSetForegroundWindow = user32.AllowSetForegroundWindow


def parse_hotkey_string(shortcut: str) -> Optional[Tuple[int, int]]:
    """Parse 'Alt+L', 'Ctrl+Shift+K', 'Alt+Up', 'F9' into (modifiers, vk)."""
    parts = [p.strip().upper() for p in shortcut.split("+") if p.strip()]
    if not parts:
        return None
    mods = 0
    vk = 0
    for p in parts:
        if p in ("ALT", "OPTION"):
            mods |= MOD_ALT
        elif p in ("CTRL", "CONTROL"):
            mods |= MOD_CONTROL
        elif p == "SHIFT":
            mods |= MOD_SHIFT
        elif p in ("WIN", "META", "SUPER"):
            mods |= MOD_WIN
        elif p in VK_MAP:
            vk = VK_MAP[p]
    if vk == 0:
        return None
    return mods, vk


def set_window_click_through(hwnd: int, enabled: bool) -> None:
    """Toggle WS_EX_TRANSPARENT | WS_EX_LAYERED on a Win32 HWND for true click-through overlay."""
    if not IS_WINDOWS or not hwnd:
        return
    try:
        ex_style = GetWindowLongW(hwnd, GWL_EXSTYLE)
        if enabled:
            ex_style |= WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE
        else:
            ex_style &= ~WS_EX_TRANSPARENT
            ex_style &= ~WS_EX_NOACTIVATE
            ex_style |= WS_EX_LAYERED
        SetWindowLongW(hwnd, GWL_EXSTYLE, ex_style)
        SetWindowPos(
            hwnd,
            HWND_TOPMOST,
            0, 0, 0, 0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_FRAMECHANGED,
        )
    except Exception:
        pass


def ensure_window_topmost(hwnd: int, no_activate: bool = True) -> None:
    """Re-assert HWND_TOPMOST so the overlay stays cleanly above borderless games like Roblox."""
    if not IS_WINDOWS or not hwnd:
        return
    try:
        flags = SWP_NOMOVE | SWP_NOSIZE
        if no_activate:
            flags |= SWP_NOACTIVATE
        SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, flags)
    except Exception:
        pass


def force_focus_window(hwnd: int) -> None:
    """Bring the overlay window to foreground so the user can type immediately without Alt-Tab."""
    if not IS_WINDOWS or not hwnd:
        return
    try:
        cur_fg = user32.GetForegroundWindow()
        cur_tid = ctypes.windll.kernel32.GetCurrentThreadId()
        fg_tid = user32.GetWindowThreadProcessId(cur_fg, None) if cur_fg else 0
        if fg_tid and fg_tid != cur_tid:
            user32.AttachThreadInput(fg_tid, cur_tid, True)
            BringWindowToTop(hwnd)
            SetForegroundWindow(hwnd)
            user32.AttachThreadInput(fg_tid, cur_tid, False)
        else:
            BringWindowToTop(hwnd)
            SetForegroundWindow(hwnd)
    except Exception:
        pass


def apply_windows_rounded_corners(hwnd: int, preference: int = 2) -> None:
    """Apply Windows 11 DWM rounded corner preference (2 = DWMWCP_ROUND)."""
    if not IS_WINDOWS or not hwnd:
        return
    try:
        DWMWA_WINDOW_CORNER_PREFERENCE = 33
        val = ctypes.c_int(preference)
        dwmapi.DwmSetWindowAttribute(
            hwnd,
            DWMWA_WINDOW_CORNER_PREFERENCE,
            ctypes.byref(val),
            ctypes.sizeof(val),
        )
    except Exception:
        pass


class GlobalHotkeyManager(QObject, QAbstractNativeEventFilter):
    """System-wide hotkey listener built on Qt native event filter + Win32 RegisterHotKey."""

    triggered = Signal(str)  # emits action name

    def __init__(self, parent: Optional[QObject] = None) -> None:
        QObject.__init__(self, parent)
        QAbstractNativeEventFilter.__init__(self)
        self._id_to_action: Dict[int, str] = {}
        self._action_to_id: Dict[str, int] = {}
        self._next_id = 1001

    def register(self, action: str, shortcut: str, allow_repeat: bool = False) -> bool:
        """Register a global shortcut for an action name."""
        if not IS_WINDOWS:
            return False
        self.unregister(action)
        parsed = parse_hotkey_string(shortcut)
        if not parsed:
            return False
        mods, vk = parsed
        if not allow_repeat:
            mods |= MOD_NOREPEAT
        hid = self._next_id
        self._next_id += 1
        ok = bool(RegisterHotKey(None, hid, mods, vk))
        if ok:
            self._id_to_action[hid] = action
            self._action_to_id[action] = hid
        return ok

    def unregister(self, action: str) -> None:
        if not IS_WINDOWS:
            return
        hid = self._action_to_id.pop(action, None)
        if hid is not None:
            self._id_to_action.pop(hid, None)
            try:
                UnregisterHotKey(None, hid)
            except Exception:
                pass

    def unregister_all(self) -> None:
        for action in list(self._action_to_id.keys()):
            self.unregister(action)

    def nativeEventFilter(self, eventType, message):
        if IS_WINDOWS and eventType in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            try:
                msg = wintypes.MSG.from_address(int(message))
                if msg.message == WM_HOTKEY:
                    hid = int(msg.wParam)
                    action = self._id_to_action.get(hid)
                    if action:
                        self.triggered.emit(action)
                        return True, 0
            except Exception:
                pass
        return False, 0

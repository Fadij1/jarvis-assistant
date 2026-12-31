"""Mouse, keyboard and window focus on Windows. Knows nothing about JARVIS's tools."""

from __future__ import annotations

import ctypes
import re
import time
from ctypes import wintypes
from typing import Any

_INPUT_MOUSE, _INPUT_KEYBOARD = 0, 1
_KEY_EXTENDED, _KEY_UP, _KEY_UNICODE = 0x0001, 0x0002, 0x0004
_WHEEL, _HWHEEL = 0x0800, 0x1000
_BUTTONS = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010), "middle": (0x0020, 0x0040)}
_UNUSED_KEY = 0xE8  # assigned to nothing, so pressing it has no effect

_KEYS: dict[str, int] = {
    "ctrl": 0x11, "control": 0x11, "alt": 0x12, "shift": 0x10,
    "win": 0x5B, "windows": 0x5B, "super": 0x5B, "menu": 0x5D,
    "enter": 0x0D, "return": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B, "space": 0x20,
    "backspace": 0x08, "delete": 0x2E, "del": 0x2E, "insert": 0x2D,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27, "home": 0x24, "end": 0x23,
    "pgup": 0x21, "pageup": 0x21, "pgdn": 0x22, "pagedown": 0x22,
    "capslock": 0x14, "printscreen": 0x2C, "prtsc": 0x2C,
    "plus": 0xBB, "=": 0xBB, "minus": 0xBD, "-": 0xBD, ",": 0xBC, "comma": 0xBC, ".": 0xBE, "period": 0xBE,
    "/": 0xBF, "slash": 0xBF, ";": 0xBA, "`": 0xC0, "[": 0xDB, "\\": 0xDC, "]": 0xDD, "'": 0xDE,
    **{f"f{n}": 0x6F + n for n in range(1, 25)},
}  # fmt: skip
_ALIASES = {"arrowup": "up", "arrowdown": "down", "arrowleft": "left", "arrowright": "right", "spacebar": "space"}
_MODIFIERS = {0x10, 0x11, 0x12, 0x5B}
# Without this mark, Windows reads these as keys of the number pad
_EXTENDED = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2C, 0x2D, 0x2E, 0x5B, 0x5D}


class _MouseInput(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t),
    ]  # fmt: skip


class _KeyInput(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t),
    ]  # fmt: skip


class _InputUnion(ctypes.Union):
    _fields_ = [("mi", _MouseInput), ("ki", _KeyInput)]


class _Input(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("data", _InputUnion)]


def _load_user32() -> Any:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_Input), ctypes.c_int]
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.WindowFromPoint.argtypes = [wintypes.POINT]
    user32.WindowFromPoint.restype = wintypes.HWND
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetAncestor.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    for name in ("SetForegroundWindow", "BringWindowToTop", "IsIconic"):
        getattr(user32, name).argtypes = [wintypes.HWND]
    return user32


_user32 = _load_user32() if hasattr(ctypes, "WinDLL") else None


class InputBlocked(RuntimeError):
    """Windows refused the input."""


def _send(*events: _Input) -> None:
    batch = (_Input * len(events))(*events)
    if _user32.SendInput(len(events), batch, ctypes.sizeof(_Input)) != len(events):
        raise InputBlocked("Windows blocked the input. The screen may be locked, or the app may be running as administrator.")


def _key(vk: int = 0, *, unit: int = 0, up: bool = False) -> _Input:
    flags = (_KEY_UP if up else 0) | (_KEY_UNICODE if unit else 0) | (_KEY_EXTENDED if vk in _EXTENDED else 0)
    return _Input(type=_INPUT_KEYBOARD, data=_InputUnion(ki=_KeyInput(wVk=vk, wScan=unit, dwFlags=flags)))


def _mouse(flags: int, data: int = 0) -> _Input:
    return _Input(type=_INPUT_MOUSE, data=_InputUnion(mi=_MouseInput(mouseData=data & 0xFFFFFFFF, dwFlags=flags)))


# ---------------------------------------------------------------- keyboard


def parse_keys(combo: str) -> list[int]:
    """Turn "ctrl+shift+t" into key codes. Raises ValueError for a key that doesn't exist."""
    text = re.sub(r"\s*\+\s*", "+", (combo or "").strip().lower())
    text = re.sub(r"(^|\+)\+$", r"\1plus", text)  # the plus key itself, as in "ctrl++"
    codes: list[int] = []
    for name in filter(None, text.split("+")):
        name = re.sub(r"[\s_-]+", "", name) if len(name) > 1 else name
        name = _ALIASES.get(name, name)
        if name in _KEYS:
            codes.append(_KEYS[name])
        elif len(name) == 1 and name.isascii() and name.isalnum():
            codes.append(ord(name.upper()))
        else:
            raise ValueError(f"There is no key called '{name}'.")
    if not codes:
        raise ValueError("Say which keys to press, for example 'enter' or 'ctrl+s'.")
    return codes


def press_keys(codes: list[int], times: int = 1) -> None:
    """Press a key or a combination, letting go of every key even if something goes wrong."""
    for _ in range(times):
        held: list[int] = []
        try:
            for vk in codes:
                held.append(vk)
                _send(_key(vk))
                time.sleep(0.01)
        finally:
            for vk in reversed(held):
                _send(_key(vk, up=True))
        time.sleep(0.02)


def type_text(text: str) -> None:
    """Type any text, in any language, whatever the keyboard layout."""
    events: list[_Input] = []
    for char in text.replace("\r\n", "\n").replace("\r", "\n"):
        if char in "\n\t":
            vk = _KEYS["enter"] if char == "\n" else _KEYS["tab"]
            events += [_key(vk), _key(vk, up=True)]
            continue
        units = char.encode("utf-16-le")  # an emoji is two units
        for i in range(0, len(units), 2):
            unit = int.from_bytes(units[i : i + 2], "little")
            events += [_key(unit=unit), _key(unit=unit, up=True)]
    for start in range(0, len(events), 40):  # in small groups, because some apps drop keys when flooded
        _send(*events[start : start + 40])
        time.sleep(0.01)


# ---------------------------------------------------------------- mouse


def cursor_position() -> tuple[int, int]:
    point = wintypes.POINT()
    _user32.GetCursorPos(ctypes.byref(point))
    return point.x, point.y


def is_on_screen(x: int, y: int) -> bool:
    left, top, width, height = (_user32.GetSystemMetrics(i) for i in (76, 77, 78, 79))  # all monitors together
    return left <= x < left + width and top <= y < top + height


def move_cursor(x: int, y: int) -> None:
    if not _user32.SetCursorPos(int(x), int(y)):
        raise InputBlocked("Windows didn't let the mouse move. The screen may be locked.")
    time.sleep(0.03)


def click(button: str = "left", times: int = 1) -> None:
    down, up = _BUTTONS[button]
    for _ in range(times):
        _send(_mouse(down))
        time.sleep(0.02)
        _send(_mouse(up))
        time.sleep(0.04)


def drag(start: tuple[int, int], end: tuple[int, int]) -> None:
    """Hold the left button from `start` to `end`, moving in steps as apps expect."""
    down, up = _BUTTONS["left"]
    move_cursor(*start)
    _send(_mouse(down))
    try:
        time.sleep(0.08)
        for step in range(1, 21):
            move_cursor(*(round(a + (b - a) * step / 20) for a, b in zip(start, end, strict=True)))
        time.sleep(0.08)
    finally:
        _send(_mouse(up))


def scroll(notches: int, *, horizontal: bool = False) -> None:
    """Turn the wheel: positive is up (or right), negative is down (or left)."""
    for _ in range(abs(notches)):
        _send(_mouse(_HWHEEL if horizontal else _WHEEL, 120 if notches > 0 else -120))
        time.sleep(0.01)


# ---------------------------------------------------------------- windows


def foreground_window() -> int:
    return int(_user32.GetForegroundWindow() or 0)


def window_at(x: int, y: int) -> int:
    return int(_user32.GetAncestor(_user32.WindowFromPoint(wintypes.POINT(x, y)), 2) or 0)


def window_center(hwnd: int) -> tuple[int, int]:
    rect = wintypes.RECT()
    _user32.GetWindowRect(hwnd, ctypes.byref(rect))
    return (rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2


def is_in_view(hwnd: int) -> bool:
    """False for minimized windows and for the invisible ones that Store apps keep open."""
    if _user32.IsIconic(hwnd):
        return False
    cloaked = wintypes.DWORD()
    ctypes.windll.dwmapi.DwmGetWindowAttribute(wintypes.HWND(hwnd), 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
    return not cloaked.value


def accepts_input(hwnd: int) -> bool:
    """False for overlays and tool windows, such as the invisible one NVIDIA keeps over the whole screen."""
    see_through, tool_window, never_active = 0x20, 0x80, 0x08000000
    style = _user32.GetWindowLongW(hwnd, -20)
    return is_in_view(hwnd) and not style & (see_through | tool_window | never_active)


def is_always_on_top(hwnd: int) -> bool:
    return bool(_user32.GetWindowLongW(hwnd, -20) & 0x8)


def minimize_quietly(hwnd: int) -> None:
    _user32.ShowWindow(hwnd, 7)


def unminimize_quietly(hwnd: int) -> None:
    _user32.ShowWindow(hwnd, 4)


def _is_in_front(hwnd: int) -> bool:
    front = foreground_window()
    return front == hwnd or (front != 0 and _user32.GetAncestor(front, 3) == _user32.GetAncestor(hwnd, 3))


def bring_to_front(hwnd: int) -> bool:
    """Focus a window and return whether it really got the focus."""
    if _user32.IsIconic(hwnd):
        _user32.ShowWindow(hwnd, 9)
    if _is_in_front(hwnd):
        return True

    def _try() -> bool:
        _user32.SetForegroundWindow(hwnd)
        deadline = time.monotonic() + 0.5
        while time.monotonic() < deadline:
            if _is_in_front(hwnd):
                time.sleep(0.1)  # let the app put the cursor back in its text box
                return True
            time.sleep(0.02)
        return False

    # Windows lets a background program do this only if it produced the latest input
    _send(_key(_UNUSED_KEY), _key(_UNUSED_KEY, up=True))
    if _try():
        return True
    kernel32 = ctypes.windll.kernel32
    ours, theirs = kernel32.GetCurrentThreadId(), _user32.GetWindowThreadProcessId(foreground_window(), None)
    _user32.AttachThreadInput(ours, theirs, True)
    try:
        _user32.BringWindowToTop(hwnd)
        return _try()
    finally:
        _user32.AttachThreadInput(ours, theirs, False)

"""Win32 ``SendInput`` layer: scan-code keys, mouse buttons and the cursor.

Every key and mouse button pressed through ``send_scan`` / ``send_mouse`` is
tracked, so ``release_all`` (run at exit and by the F6 failsafe) can release
whatever is still held.  Coordinates are physical pixels of the virtual
desktop: importing the package turns on per-monitor DPI awareness.
"""

import atexit
import ctypes
import threading
import time
from ctypes import wintypes
from math import ceil
from typing import Optional, Tuple

# ── Constants ────────────────────────────────────────────────────────────────
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_SCANCODE = 0x0008

MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040

# (down, up) flags of each mouse button.
BUTTON_FLAGS = {
    "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
    "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
    "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
}
_UP_FOR_DOWN = {down: up for down, up in BUTTON_FLAGS.values()}

TAP_TIME = 0.05     # seconds a key or mouse button is held in a tap / click

# Readable key names → hardware scan codes (Set 1).
SCAN_CODES: dict = {
    "1": 0x02, "2": 0x03, "3": 0x04, "4": 0x05, "5": 0x06,
    "6": 0x07, "7": 0x08, "8": 0x09, "9": 0x0A, "0": 0x0B,
    "q": 0x10, "w": 0x11, "e": 0x12, "r": 0x13, "t": 0x14,
    "y": 0x15, "u": 0x16, "i": 0x17, "o": 0x18, "p": 0x19,
    "a": 0x1E, "s": 0x1F, "d": 0x20, "f": 0x21, "g": 0x22,
    "h": 0x23, "j": 0x24, "k": 0x25, "l": 0x26,
    "z": 0x2C, "x": 0x2D, "c": 0x2E, "v": 0x2F, "b": 0x30,
    "n": 0x31, "m": 0x32,
    "space": 0x39, "enter": 0x1C, "esc": 0x01, "tab": 0x0F,
    "backspace": 0x0E, "shift": 0x2A, "ctrl": 0x1D, "alt": 0x38,
    "f1": 0x3B, "f2": 0x3C, "f3": 0x3D, "f4": 0x3E, "f5": 0x3F,
    "f6": 0x40, "f7": 0x41, "f8": 0x42, "f9": 0x43, "f10": 0x44,
    "f11": 0x57, "f12": 0x58,
    "f13": 0x64, "f14": 0x65, "f15": 0x66, "f16": 0x67, "f17": 0x68,
    "f18": 0x69, "f19": 0x6A, "f20": 0x6B, "f21": 0x6C, "f22": 0x6D,
    "f23": 0x6E, "f24": 0x76,
    "up": 0x48, "left": 0x4B, "right": 0x4D, "down": 0x50,
    # Navigation / editing (extended).
    "insert": 0x52, "delete": 0x53, "home": 0x47, "end": 0x4F,
    "pageup": 0x49, "pagedown": 0x51,
    # Right-hand modifiers, Windows and menu keys.
    "shift_r": 0x36, "ctrl_r": 0x1D, "alt_r": 0x38,
    "win": 0x5B, "win_r": 0x5C, "menu": 0x5D,
    # Locks and system keys.
    "capslock": 0x3A, "scrolllock": 0x46, "printscreen": 0x37,
    # Numeric keypad (digits need Num Lock on).
    "num0": 0x52, "num1": 0x4F, "num2": 0x50, "num3": 0x51, "num4": 0x4B,
    "num5": 0x4C, "num6": 0x4D, "num7": 0x47, "num8": 0x48, "num9": 0x49,
    "numdecimal": 0x53, "numadd": 0x4E, "numsubtract": 0x4A,
    "nummultiply": 0x37, "numdivide": 0x35, "numenter": 0x1C,
}

# Keys whose scan code needs the E0 prefix (KEYEVENTF_EXTENDEDKEY).  Some
# names share a scan code and differ only here, e.g. "left" and "num4".
EXTENDED_KEYS: set = {
    "up", "left", "right", "down",
    "insert", "delete", "home", "end", "pageup", "pagedown",
    "ctrl_r", "alt_r", "win", "win_r", "menu", "printscreen",
    "numdivide", "numenter",
}

# Other accepted names → canonical ``SCAN_CODES`` name.  Includes pynput's
# key names, so recorded keys map onto the table.
KEY_ALIASES: dict = {
    "escape": "esc", "return": "enter", "spacebar": "space",
    "back": "backspace", "bksp": "backspace",
    "del": "delete", "ins": "insert",
    "page_up": "pageup", "pgup": "pageup", "page_down": "pagedown", "pgdn": "pagedown",
    "control": "ctrl", "ctrl_l": "ctrl", "lctrl": "ctrl", "rctrl": "ctrl_r",
    "shift_l": "shift", "lshift": "shift", "rshift": "shift_r",
    "alt_l": "alt", "lalt": "alt", "ralt": "alt_r", "alt_gr": "alt_r", "altgr": "alt_r",
    "cmd": "win", "cmd_l": "win", "lwin": "win", "super": "win", "windows": "win",
    "cmd_r": "win_r", "rwin": "win_r",
    "apps": "menu", "context_menu": "menu",
    "caps_lock": "capslock", "scroll_lock": "scrolllock",
    "print_screen": "printscreen", "prtsc": "printscreen", "prtscr": "printscreen",
    "arrowup": "up", "arrowdown": "down", "arrowleft": "left", "arrowright": "right",
}

# Keys that can be held while clicking or dragging.
MODIFIER_KEYS = {"shift", "shift_r", "ctrl", "ctrl_r", "alt", "alt_r", "win", "win_r"}

_SPI_GETKEYBOARDSPEED = 0x000A
_SPI_GETKEYBOARDDELAY = 0x0016
_SM_XVIRTUALSCREEN, _SM_YVIRTUALSCREEN = 76, 77
_SM_CXVIRTUALSCREEN, _SM_CYVIRTUALSCREEN = 78, 79

# Own function objects: argtypes set here do not leak into other modules.
_user32 = ctypes.WinDLL("user32", use_last_error=True)
_user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
_user32.GetCursorPos.restype = wintypes.BOOL
_user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
_user32.SetCursorPos.restype = wintypes.BOOL
_user32.GetSystemMetrics.argtypes = [ctypes.c_int]
_user32.GetSystemMetrics.restype = ctypes.c_int


# ── SendInput structures ─────────────────────────────────────────────────────
class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_ulong),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_ushort),
        ("wScan", ctypes.c_ushort),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class INPUT(ctypes.Structure):
    class _U(ctypes.Union):
        _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]

    _anonymous_ = ("u",)
    _fields_ = [("type", ctypes.c_ulong), ("u", _U)]


# ── Tracked keys and buttons ─────────────────────────────────────────────────
# What this process holds down, so it can be released if the process is
# killed mid-hold (failsafe) or exits.
_held_lock = threading.Lock()
_held_scans: set = set()     # {(scan_code, extended)}
_held_buttons: set = set()   # {UP flag of each pressed mouse button}
_presses_blocked = False     # set when exiting: no new key / button presses


def send_scan_raw(scan_code: int, key_up: bool, extended: bool) -> None:
    """Sends one scan-code key event (untracked)."""
    flags = KEYEVENTF_SCANCODE
    if extended:
        flags |= KEYEVENTF_EXTENDEDKEY
    if key_up:
        flags |= KEYEVENTF_KEYUP
    inp = INPUT(type=INPUT_KEYBOARD)
    inp.ki = KEYBDINPUT(wVk=0, wScan=scan_code, dwFlags=flags, time=0,
                        dwExtraInfo=ctypes.pointer(ctypes.c_ulong(0)))
    ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(inp))


def send_scan(scan_code: int, key_up: bool = False, extended: bool = False) -> None:
    """Sends a scan-code key event and tracks whether the key is held."""
    with _held_lock:
        if key_up:
            send_scan_raw(scan_code, True, extended)
            _held_scans.discard((scan_code, extended))
        elif not _presses_blocked:
            _held_scans.add((scan_code, extended))
            send_scan_raw(scan_code, False, extended)


def send_mouse_raw(flags: int, data: int = 0) -> None:
    """Sends one mouse event (untracked).  *data* is ``mouseData``, e.g. the
    (possibly negative) delta of a wheel event."""
    inp = INPUT(type=INPUT_MOUSE)
    inp.mi = MOUSEINPUT(dx=0, dy=0, mouseData=data & 0xFFFFFFFF, dwFlags=flags, time=0,
                        dwExtraInfo=ctypes.pointer(ctypes.c_ulong(0)))
    ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(inp))


def send_mouse(flags: int) -> None:
    """Sends a mouse button event and tracks whether the button is held."""
    with _held_lock:
        if flags in _UP_FOR_DOWN:
            if _presses_blocked:
                return
            _held_buttons.add(_UP_FOR_DOWN[flags])
        send_mouse_raw(flags)
        _held_buttons.discard(flags)  # no-op unless *flags* is an UP flag


def release_all(final: bool = False) -> None:
    """Releases every key and mouse button this process is holding down.

    With ``final=True`` (the process is exiting) further presses are also
    blocked, so a hold still running in another thread cannot press its key
    again with its next auto-repeat.
    """
    global _presses_blocked
    with _held_lock:
        if final:
            _presses_blocked = True
        for scan_code, extended in list(_held_scans):
            send_scan_raw(scan_code, True, extended)
        _held_scans.clear()
        for up_flag in list(_held_buttons):
            send_mouse_raw(up_flag)
        _held_buttons.clear()


# Also on a normal exit or an unhandled exception, e.g. while a daemon thread
# is mid-hold.  (os._exit skips this, so the failsafe calls it explicitly.)
atexit.register(release_all, final=True)


# ── Keys ─────────────────────────────────────────────────────────────────────
def canonical_key(key: str) -> str:
    """The ``SCAN_CODES`` name of *key*, resolving aliases.

    Raises:
        ValueError: If *key* is not a known key name.
    """
    name = key.strip().lower()
    name = KEY_ALIASES.get(name, name)
    if name not in SCAN_CODES:
        raise ValueError(f"Unknown key {key!r}. Available: {', '.join(sorted(SCAN_CODES))}")
    return name


def resolve_key(key: str) -> Tuple[int, bool]:
    """``(scan_code, is_extended)`` of a key name or alias.

    Raises:
        ValueError: If *key* is not in the scan-code table.
    """
    name = canonical_key(key)
    return SCAN_CODES[name], name in EXTENDED_KEYS


def typematic_settings() -> Tuple[float, float]:
    """``(repeat_delay, repeat_interval)`` in seconds, from the Windows
    keyboard settings, so an injected hold auto-repeats like the physical
    keyboard does."""
    delay_idx = ctypes.c_uint(1)   # Windows defaults if the call fails
    speed_idx = ctypes.c_uint(31)
    user32 = ctypes.windll.user32
    user32.SystemParametersInfoW(_SPI_GETKEYBOARDDELAY, 0, ctypes.byref(delay_idx), 0)
    user32.SystemParametersInfoW(_SPI_GETKEYBOARDSPEED, 0, ctypes.byref(speed_idx), 0)
    repeat_delay = 0.25 * (delay_idx.value + 1)              # 0..3  → 250..1000 ms
    repeat_rate = 2.5 + speed_idx.value * (30.0 - 2.5) / 31  # 0..31 → ~2.5..30 Hz
    return repeat_delay, 1.0 / repeat_rate


def sleep_until(deadline: float, cancel: Optional[threading.Event] = None) -> bool:
    """Sleeps until *deadline* (a ``time.perf_counter()`` value).

    Returns ``False`` as soon as *cancel* is set (checked at least every
    50 ms), ``True`` once the deadline is reached.
    """
    while True:
        if cancel is not None and cancel.is_set():
            return False
        remaining = deadline - time.perf_counter()
        if remaining <= 0:
            return True
        time.sleep(min(remaining, 0.05))


def hold_scan(scan: int, extended: bool, duration: float,
              cancel: Optional[threading.Event] = None) -> None:
    """Holds a key for *duration* seconds like a physical keyboard does.

    One key-down, auto-repeated key-downs after the Windows repeat delay at
    the Windows repeat rate (``SendInput`` key-downs never auto-repeat: the
    keyboard driver generates the repeats), then a single key-up.  The key
    is released early if *cancel* is set, and always on exit.  Nothing is
    pressed if *cancel* is already set.
    """
    if cancel is not None and cancel.is_set():
        return
    repeat_delay, repeat_interval = typematic_settings()
    start = time.perf_counter()
    end = start + duration
    send_scan(scan, extended=extended)
    try:
        next_repeat = start + repeat_delay
        while next_repeat < end:
            if not sleep_until(next_repeat, cancel):
                return
            send_scan(scan, extended=extended)
            next_repeat += repeat_interval
        sleep_until(end, cancel)
    finally:
        send_scan(scan, key_up=True, extended=extended)


# ── Mouse ────────────────────────────────────────────────────────────────────
def click_button(button: str = "left", hold_time: float = TAP_TIME) -> None:
    """Presses and releases a mouse button where the cursor is.

    *button* is ``"left"``, ``"right"`` or ``"middle"``; anything else
    clicks the left button (recordings may have an empty button).
    """
    down, up = BUTTON_FLAGS.get(button, BUTTON_FLAGS["left"])
    send_mouse(down)
    try:
        time.sleep(hold_time)
    finally:
        send_mouse(up)


def virtual_screen() -> Tuple[int, int, int, int]:
    """``(left, top, width, height)`` of the desktop spanning every monitor.

    Monitors left of / above the primary one have negative coordinates.
    """
    gsm = _user32.GetSystemMetrics
    return (gsm(_SM_XVIRTUALSCREEN), gsm(_SM_YVIRTUALSCREEN),
            gsm(_SM_CXVIRTUALSCREEN), gsm(_SM_CYVIRTUALSCREEN))


def cursor_position() -> Tuple[int, int]:
    """Where the mouse cursor is."""
    point = wintypes.POINT()
    if not _user32.GetCursorPos(ctypes.byref(point)):
        raise ctypes.WinError(ctypes.get_last_error())
    return point.x, point.y


def set_cursor(x: int, y: int) -> None:
    """Puts the cursor at (*x*, *y*) at once."""
    _user32.SetCursorPos(int(x), int(y))


def move_to(x: float, y: float, duration: float = 0.15, steps_per_second: int = 120) -> None:
    """Moves the cursor to (*x*, *y*) in a straight line.

    The speed rises and falls smoothly, and the intermediate positions let
    hover effects and drag-and-drop register.  ``duration <= 0`` jumps.
    """
    x, y = int(round(x)), int(round(y))
    if duration <= 0:
        set_cursor(x, y)
        return
    start_x, start_y = cursor_position()
    if (start_x, start_y) == (x, y):
        return
    steps = max(2, ceil(duration * steps_per_second))
    start = time.perf_counter()
    for i in range(1, steps + 1):
        t = i / steps
        eased = 10 * t ** 3 - 15 * t ** 4 + 6 * t ** 5  # smooth start and stop
        set_cursor(int(round(start_x + (x - start_x) * eased)),
                   int(round(start_y + (y - start_y) * eased)))
        sleep_until(start + t * duration)

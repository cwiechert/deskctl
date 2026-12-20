"""Keyboard, mouse and clipboard actions.

Built on the tracked ``SendInput`` layer: every key or button these
functions press is released if the process exits, raises or the F6
failsafe fires.  Movements are straight and positions exact.
"""

import ctypes
import time
from typing import List, Optional, Sequence, Tuple, Union

import pyperclip

from . import _sendinput as _si

__all__ = [
    "click",
    "parse_combo",
    "hotkey",
    "type_text",
    "paste_text",
    "get_clipboard",
    "set_clipboard",
    "move_to",
    "mouse_down",
    "mouse_up",
    "drag",
    "scroll",
]

_KEYEVENTF_UNICODE = 0x0004
_MOUSEEVENTF_WHEEL = 0x0800
_MOUSEEVENTF_HWHEEL = 0x01000
_WHEEL_DELTA = 120

TAP_TIME = _si.TAP_TIME  # seconds a key or button is held in a tap / click
MODIFIER_DELAY = 0.03    # pause after pressing / before releasing modifiers
DOUBLE_CLICK_GAP = 0.08  # between the clicks of a double click (Windows allows 500 ms)


# ── Keyboard ─────────────────────────────────────────────────────────────────
def parse_combo(combo: Union[str, Sequence[str]]) -> List[str]:
    """Splits a combination such as ``"ctrl+shift+s"`` into key names.

    Each name is validated and resolved to its canonical form (``"escape"``
    becomes ``"esc"``).  A sequence of names is accepted as well.

    Raises:
        ValueError: On an empty part or an unknown key.
    """
    parts = combo.split("+") if isinstance(combo, str) else list(combo)
    names = [p.strip() for p in parts]
    if not names or any(not n for n in names):
        raise ValueError(f"Invalid key combination {combo!r}.")
    return [_si.canonical_key(n) for n in names]


def hotkey(
    combo: Union[str, Sequence[str]],
    *,
    times: int = 1,
    hold_time: Optional[float] = None,
    hold_down: bool = False,
    interval: float = 0.05,
) -> None:
    """Presses a key or key combination, e.g. ``"enter"``, ``"ctrl+s"``,
    ``"alt+f4"``, ``"win+r"`` or ``"ctrl+shift+esc"``.

    Every key but the last is held while the last one is tapped, then they
    are released in reverse order.  Uses scan codes, so it also works in
    apps that read raw input.  Win+L and Ctrl+Alt+Del cannot be injected.

    Args:
        combo: The combination as ``"a+b+c"`` or a sequence of key names.
        times: Number of times to press it (ignored with *hold_down*).
        hold_time: Seconds the last key is held (default: a 50 ms tap, or
            1 s with *hold_down*).
        hold_down: Hold the last key like a physical key, with Windows
            auto-repeat, for *hold_time* seconds.
        interval: Pause between repetitions.

    Raises:
        ValueError: On an unknown key or ``times < 1``.
    """
    names = parse_combo(combo)
    if times < 1:
        raise ValueError("times must be >= 1.")
    codes = [_si.resolve_key(n) for n in names]
    held, (main_scan, main_ext) = codes[:-1], codes[-1]

    for i in range(1 if hold_down else times):
        pressed: List[Tuple[int, bool]] = []
        try:
            for scan, extended in held:
                _si.send_scan(scan, extended=extended)
                pressed.append((scan, extended))
            if pressed:
                time.sleep(MODIFIER_DELAY)
            if hold_down:
                _si.hold_scan(main_scan, main_ext, hold_time if hold_time is not None else 1.0)
            else:
                _si.send_scan(main_scan, extended=main_ext)
                try:
                    time.sleep(hold_time if hold_time is not None else TAP_TIME)
                finally:
                    _si.send_scan(main_scan, key_up=True, extended=main_ext)
            if pressed:
                time.sleep(MODIFIER_DELAY)
        finally:
            for scan, extended in reversed(pressed):
                _si.send_scan(scan, key_up=True, extended=extended)
        if not hold_down and i < times - 1:
            time.sleep(interval)


def _send_inputs(inputs) -> int:
    """Sends an array of ``_INPUT`` structures in one ``SendInput`` call."""
    return ctypes.windll.user32.SendInput(len(inputs), inputs, ctypes.sizeof(_si.INPUT))


def _send_unicode_char(char: str) -> None:
    """Types one character with ``KEYEVENTF_UNICODE`` (layout independent).

    Its UTF-16 code units (two for emoji and other characters outside the
    BMP) go in one ``SendInput`` call: all key-downs, then all key-ups.
    """
    data = char.encode("utf-16-le")
    units = [int.from_bytes(data[i:i + 2], "little") for i in range(0, len(data), 2)]
    inputs = (_si.INPUT * (2 * len(units)))()
    extra = ctypes.pointer(ctypes.c_ulong(0))
    for j, key_up in enumerate((False, True)):
        flags = _KEYEVENTF_UNICODE | (_si.KEYEVENTF_KEYUP if key_up else 0)
        for i, unit in enumerate(units):
            inp = inputs[j * len(units) + i]
            inp.type = _si.INPUT_KEYBOARD
            inp.ki = _si.KEYBDINPUT(wVk=0, wScan=unit, dwFlags=flags, time=0, dwExtraInfo=extra)
    if _send_inputs(inputs) == 0:
        raise OSError(
            "Windows rejected the typed input (SendInput returned 0). The target "
            "window may run as administrator or the desktop may be locked."
        )


def _tap(name: str) -> None:
    """Short tap of a named key (used for Enter and Tab inside typed text)."""
    scan, extended = _si.resolve_key(name)
    _si.send_scan(scan, extended=extended)
    try:
        time.sleep(0.02)
    finally:
        _si.send_scan(scan, key_up=True, extended=extended)


def type_text(text: str, interval: float = 0.008) -> None:
    """Types *text* character by character, whatever the keyboard layout.

    Any Unicode character works (ñ, accents, symbols, emoji).  ``"\\n"`` is
    sent as Enter and ``"\\t"`` as Tab; ``"\\r"`` is ignored.  Some apps
    that read raw input (games, some remote desktops) ignore Unicode input:
    use ``paste_text`` or ``hotkey`` there.

    Args:
        text: The text to type.
        interval: Pause after each character, in seconds.
    """
    for char in text:
        if char == "\r":
            continue
        if char == "\n":
            _tap("enter")
        elif char == "\t":
            _tap("tab")
        else:
            _send_unicode_char(char)
        if interval > 0:
            time.sleep(interval)


# ── Clipboard ────────────────────────────────────────────────────────────────
def get_clipboard() -> str:
    """Returns the clipboard text ('' if it holds no text)."""
    return pyperclip.paste() or ""


def set_clipboard(text: str) -> None:
    """Puts *text* on the clipboard."""
    pyperclip.copy(text)


def paste_text(text: str, restore: bool = True, settle: float = 0.3) -> None:
    """Pastes *text* with Ctrl+V through the clipboard.

    Faster than ``type_text`` for long texts and works where Unicode typing
    does not.  With *restore*, the previous clipboard text is put back
    afterwards (non-text clipboard content, like an image, is not kept).

    Args:
        text: The text to paste.
        restore: Put back the previous clipboard text.
        settle: Seconds to wait after Ctrl+V before restoring, so the app
            reads the clipboard first.
    """
    previous = ""
    if restore:
        try:
            previous = get_clipboard()
        except Exception:
            previous = ""
    set_clipboard(text)
    time.sleep(0.05)
    hotkey("ctrl+v")
    time.sleep(settle)
    if restore and previous:
        set_clipboard(previous)


# ── Mouse ────────────────────────────────────────────────────────────────────
def move_to(x: int, y: int, duration: float = 0.15) -> None:
    """Moves the cursor to (*x*, *y*) in a straight line; ``duration=0`` jumps."""
    _si.move_to(x, y, duration=duration)


def _modifier_codes(modifiers: Sequence[str]) -> List[Tuple[int, bool]]:
    """Scan codes of *modifiers*, checked before anything is pressed."""
    names = [_si.canonical_key(m) for m in modifiers]
    for name in names:
        if name not in _si.MODIFIER_KEYS:
            raise ValueError(f"{name!r} is not a modifier key. Use: {', '.join(sorted(_si.MODIFIER_KEYS))}")
    return [_si.resolve_key(name) for name in names]


def click(
    x: int,
    y: int,
    *,
    button: str = "left",
    clicks: int = 1,
    modifiers: Sequence[str] = (),
    duration: float = 0.15,
) -> None:
    """Moves to (*x*, *y*) and clicks.

    Args:
        x: X coordinate (virtual-desktop pixels; negative on a monitor left
            of the primary one).
        y: Y coordinate.
        button: ``"left"``, ``"right"`` or ``"middle"``.
        clicks: Number of clicks (2 = double click).
        modifiers: Keys held during the click(s), e.g. ``["ctrl"]`` or
            ``["ctrl", "shift"]``.
        duration: Seconds the cursor takes to get there (0 jumps).  A short
            movement lets hover effects register before the click.

    Raises:
        ValueError: If the point is outside the screen, or on an unknown
            button, ``clicks < 1`` or a key that is not a modifier.
    """
    left, top, width, height = _si.virtual_screen()
    if not (left <= x < left + width and top <= y < top + height):
        raise ValueError(f"Coordinates ({x}, {y}) are outside the screen.")
    if button not in _si.BUTTON_FLAGS:
        raise ValueError(f"Unknown button {button!r}. Use 'left', 'right' or 'middle'.")
    if clicks < 1:
        raise ValueError("clicks must be >= 1.")
    codes = _modifier_codes(modifiers)

    _si.move_to(x, y, duration=duration)
    pressed: List[Tuple[int, bool]] = []
    try:
        for scan, extended in codes:
            _si.send_scan(scan, extended=extended)
            pressed.append((scan, extended))
        if pressed:
            time.sleep(MODIFIER_DELAY)
        for i in range(clicks):
            _si.click_button(button)
            if i < clicks - 1:
                time.sleep(DOUBLE_CLICK_GAP)
        if pressed:
            time.sleep(MODIFIER_DELAY)
    finally:
        for scan, extended in reversed(pressed):
            _si.send_scan(scan, key_up=True, extended=extended)


def _button_flags(button: str) -> Tuple[int, int]:
    try:
        return _si.BUTTON_FLAGS[button]
    except KeyError:
        raise ValueError(f"Unknown button {button!r}. Use 'left', 'right' or 'middle'.") from None


def mouse_down(button: str = "left") -> None:
    """Presses a mouse button (released by ``mouse_up`` or when the process exits)."""
    _si.send_mouse(_button_flags(button)[0])


def mouse_up(button: str = "left") -> None:
    """Releases a mouse button."""
    _si.send_mouse(_button_flags(button)[1])


def drag(
    start: Tuple[int, int],
    end: Tuple[int, int],
    *,
    via: Sequence[Tuple[int, int]] = (),
    button: str = "left",
    duration: float = 0.5,
    modifiers: Sequence[str] = (),
    hold_before: float = 0.1,
    hold_after: float = 0.1,
) -> None:
    """Drags from *start* to *end* (optionally through *via* points).

    Presses *button* at *start*, moves in straight segments (with
    intermediate cursor positions, so drag-and-drop registers) and releases
    at *end*.  The button and *modifiers* are always released, even on
    errors.

    Args:
        start: ``(x, y)`` where the button is pressed.
        end: ``(x, y)`` where it is released.
        via: Intermediate ``(x, y)`` points.
        button: ``"left"``, ``"right"`` or ``"middle"``.
        duration: Total seconds of the movement with the button held.
        modifiers: Keys held during the drag, e.g. ``["ctrl"]`` to copy.
        hold_before: Pause after pressing, before moving.
        hold_after: Pause at *end* before releasing.
    """
    down, up = _button_flags(button)
    codes = _modifier_codes(modifiers)
    path = [tuple(start), *[tuple(p) for p in via], tuple(end)]
    segment = max(duration, 0.0) / (len(path) - 1)

    move_to(*path[0], duration=0.15)
    pressed: List[Tuple[int, bool]] = []
    try:
        for scan, extended in codes:
            _si.send_scan(scan, extended=extended)
            pressed.append((scan, extended))
        _si.send_mouse(down)
        try:
            time.sleep(hold_before)
            for x, y in path[1:]:
                _si.move_to(x, y, duration=segment)
            time.sleep(hold_after)
        finally:
            _si.send_mouse(up)
    finally:
        for scan, extended in reversed(pressed):
            _si.send_scan(scan, key_up=True, extended=extended)


def scroll(
    clicks: int,
    x: Optional[int] = None,
    y: Optional[int] = None,
    horizontal: bool = False,
    interval: float = 0.03,
) -> None:
    """Turns the mouse wheel *clicks* notches.

    Positive = up (vertical) or right (horizontal); negative = down / left.
    With *x* and *y* the cursor first jumps there, since the window under
    the cursor receives the wheel.

    Args:
        clicks: Wheel notches; the sign gives the direction.
        x: Optional X coordinate to scroll at.
        y: Optional Y coordinate to scroll at.
        horizontal: Use the horizontal wheel.
        interval: Pause between notches.
    """
    if (x is None) != (y is None):
        raise ValueError("Give both x and y, or neither.")
    if x is not None:
        move_to(x, y, duration=0)
        time.sleep(0.03)
    flag = _MOUSEEVENTF_HWHEEL if horizontal else _MOUSEEVENTF_WHEEL
    step = _WHEEL_DELTA if clicks > 0 else -_WHEEL_DELTA
    for i in range(abs(clicks)):
        _si.send_mouse_raw(flag, step)
        if i < abs(clicks) - 1:
            time.sleep(interval)

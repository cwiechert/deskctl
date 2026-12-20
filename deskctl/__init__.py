"""deskctl: see and operate the Windows desktop, from Python or the command line.

The public names below are loaded on first use, so ``import deskctl`` is
fast and small helpers (the F6 guardian, ``deskctl.windows``) do not pull in
OpenCV.  OCR (``deskctl.ocr``) and UI Automation (``deskctl.uia``) are
optional extras.
"""

import importlib
import logging
from typing import TYPE_CHECKING

from ._dpi import set_dpi_awareness as _set_dpi_awareness
from ._version import __version__

# First of all, so every coordinate is in physical pixels, also on monitors
# with different scaling.
_set_dpi_awareness()

# Messages (failsafe, recordings) go to stderr unless the app sets up logging.
_logger = logging.getLogger(__name__)
if not _logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(message)s"))
    _logger.addHandler(_handler)
    _logger.setLevel(logging.INFO)

# Public name -> submodule that defines it.
_EXPORTS = {
    # Keyboard, mouse and clipboard.
    "click": "actions",
    "hotkey": "actions",
    "type_text": "actions",
    "paste_text": "actions",
    "get_clipboard": "actions",
    "set_clipboard": "actions",
    "move_to": "actions",
    "mouse_down": "actions",
    "mouse_up": "actions",
    "drag": "actions",
    "scroll": "actions",
    # Emergency stop.
    "enable_failsafe": "failsafe",
    # Recordings.
    "Recorder": "macro",
    "MacroEvent": "macro",
    # Screen.
    "Region": "screen",
    "HSVRange": "screen",
    "Match": "screen",
    "monitors": "screen",
    "capture": "screen",
    "screenshot": "screen",
    "pixel_color": "screen",
    "color_stats": "screen",
    "suggest_hsv_range": "screen",
    "find_color": "screen",
    "tune_color": "screen",
    "load_image": "screen",
    "find_image": "screen",
    "save_template": "screen",
    "wait_change": "screen",
    "wait_stable": "screen",
    # Windows.
    "WindowInfo": "windows",
    "WindowNotFoundError": "windows",
    "list_windows": "windows",
    "find_windows": "windows",
    "find_window": "windows",
    "foreground_window": "windows",
    "window_at": "windows",
    "focus_window": "windows",
    "minimize_window": "windows",
    "maximize_window": "windows",
    "restore_window": "windows",
    "close_window": "windows",
    "move_window": "windows",
}

__all__ = ["__version__", *_EXPORTS]


def __getattr__(name: str):
    module_name = _EXPORTS.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(importlib.import_module(f".{module_name}", __name__), name)
    globals()[name] = value  # later lookups skip __getattr__
    return value


def __dir__():
    return sorted(set(globals()) | set(_EXPORTS))


if TYPE_CHECKING:  # for editors and type checkers; nothing is imported at run time
    from .actions import (
        click, drag, get_clipboard, hotkey, mouse_down, mouse_up, move_to,
        paste_text, scroll, set_clipboard, type_text,
    )
    from .failsafe import enable_failsafe
    from .macro import MacroEvent, Recorder
    from .screen import (
        HSVRange, Match, Region, capture, color_stats, find_color, find_image,
        load_image, monitors, pixel_color, save_template, screenshot,
        suggest_hsv_range, tune_color, wait_change, wait_stable,
    )
    from .windows import (
        WindowInfo, WindowNotFoundError, close_window, find_window,
        find_windows, focus_window, foreground_window, list_windows,
        maximize_window, minimize_window, move_window, restore_window,
        window_at,
    )

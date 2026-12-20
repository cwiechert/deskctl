"""Process DPI awareness, so every coordinate is in physical pixels."""

import ctypes
import sys

_done = False

# DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
_PER_MONITOR_AWARE_V2 = -4
# PROCESS_PER_MONITOR_DPI_AWARE (Windows 8.1 API)
_PROCESS_PER_MONITOR_DPI_AWARE = 2


def set_dpi_awareness() -> None:
    """Makes the process per-monitor DPI aware (v2).

    Then the cursor position, window rectangles and screenshots all use
    physical pixels, also on multi-monitor setups with different scaling.
    Runs when the package is imported.  Does nothing if the process already
    chose its awareness (e.g. a library imported earlier set it) or outside
    Windows.
    """
    global _done
    if _done or sys.platform != "win32":
        return
    _done = True
    try:
        if ctypes.windll.user32.SetProcessDpiAwarenessContext(
            ctypes.c_void_p(_PER_MONITOR_AWARE_V2)
        ):
            return
    except (AttributeError, OSError):
        pass  # Windows older than 10 (1703)
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(_PROCESS_PER_MONITOR_DPI_AWARE)
    except (AttributeError, OSError):
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except (AttributeError, OSError):
            pass

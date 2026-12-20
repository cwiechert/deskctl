"""Top-level window discovery and management (Win32 through ctypes).

Coordinates are physical pixels of the virtual desktop (the package makes
the process per-monitor DPI aware).  Rectangles are the visible frame of the
window (DWM extended frame bounds), without the invisible resize borders.
"""

import ctypes
import time
import unicodedata
from ctypes import wintypes
from dataclasses import asdict, dataclass
from typing import Dict, List, Optional, Tuple, Union

__all__ = [
    "PROTECTED_EXES",
    "WindowInfo",
    "WindowNotFoundError",
    "list_windows",
    "find_windows",
    "find_window",
    "window_info",
    "foreground_window",
    "window_at",
    "focus_window",
    "minimize_window",
    "maximize_window",
    "restore_window",
    "close_window",
    "move_window",
    "is_protected",
    "self_integrity",
    "integrity_name",
]

# Claude's own editor and terminals: deskctl refuses to send input to them
# unless explicitly allowed, so Claude cannot type into its own chat.
PROTECTED_EXES = frozenset({
    "code.exe", "code - insiders.exe", "cursor.exe", "windsurf.exe",
    "windowsterminal.exe", "wt.exe", "openconsole.exe", "conhost.exe",
    "cmd.exe", "powershell.exe", "pwsh.exe", "powershell_ise.exe",
    "mintty.exe", "bash.exe", "claude.exe",
})

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
try:
    _dwmapi = ctypes.WinDLL("dwmapi")
except OSError:  # pragma: no cover - dwmapi exists on every supported Windows
    _dwmapi = None

_WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def _fn(dll, name, restype, *argtypes):
    func = getattr(dll, name)
    func.restype = restype
    func.argtypes = list(argtypes)
    return func


_EnumWindows = _fn(_user32, "EnumWindows", wintypes.BOOL, _WNDENUMPROC, wintypes.LPARAM)
_IsWindow = _fn(_user32, "IsWindow", wintypes.BOOL, wintypes.HWND)
_IsWindowVisible = _fn(_user32, "IsWindowVisible", wintypes.BOOL, wintypes.HWND)
_IsIconic = _fn(_user32, "IsIconic", wintypes.BOOL, wintypes.HWND)
_IsZoomed = _fn(_user32, "IsZoomed", wintypes.BOOL, wintypes.HWND)
_GetWindowTextLengthW = _fn(_user32, "GetWindowTextLengthW", ctypes.c_int, wintypes.HWND)
_GetWindowTextW = _fn(_user32, "GetWindowTextW", ctypes.c_int, wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
_GetClassNameW = _fn(_user32, "GetClassNameW", ctypes.c_int, wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
_GetWindowThreadProcessId = _fn(
    _user32, "GetWindowThreadProcessId", wintypes.DWORD, wintypes.HWND, ctypes.POINTER(wintypes.DWORD)
)
_GetWindowRect = _fn(_user32, "GetWindowRect", wintypes.BOOL, wintypes.HWND, ctypes.POINTER(wintypes.RECT))
_GetWindowLongW = _fn(_user32, "GetWindowLongW", ctypes.c_long, wintypes.HWND, ctypes.c_int)
_GetForegroundWindow = _fn(_user32, "GetForegroundWindow", wintypes.HWND)
_SetForegroundWindow = _fn(_user32, "SetForegroundWindow", wintypes.BOOL, wintypes.HWND)
_BringWindowToTop = _fn(_user32, "BringWindowToTop", wintypes.BOOL, wintypes.HWND)
_SwitchToThisWindow = _fn(_user32, "SwitchToThisWindow", None, wintypes.HWND, wintypes.BOOL)
_ShowWindow = _fn(_user32, "ShowWindow", wintypes.BOOL, wintypes.HWND, ctypes.c_int)
_WindowFromPoint = _fn(_user32, "WindowFromPoint", wintypes.HWND, wintypes.POINT)
_GetAncestor = _fn(_user32, "GetAncestor", wintypes.HWND, wintypes.HWND, wintypes.UINT)
_AttachThreadInput = _fn(_user32, "AttachThreadInput", wintypes.BOOL, wintypes.DWORD, wintypes.DWORD, wintypes.BOOL)
_PostMessageW = _fn(_user32, "PostMessageW", wintypes.BOOL, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
_SetWindowPos = _fn(
    _user32, "SetWindowPos", wintypes.BOOL, wintypes.HWND, wintypes.HWND,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT,
)
_GetCurrentThreadId = _fn(_kernel32, "GetCurrentThreadId", wintypes.DWORD)
_GetCurrentProcess = _fn(_kernel32, "GetCurrentProcess", wintypes.HANDLE)
_OpenProcess = _fn(_kernel32, "OpenProcess", wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
_CloseHandle = _fn(_kernel32, "CloseHandle", wintypes.BOOL, wintypes.HANDLE)
_QueryFullProcessImageNameW = _fn(
    _kernel32, "QueryFullProcessImageNameW", wintypes.BOOL,
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
)
_OpenProcessToken = _fn(
    _advapi32, "OpenProcessToken", wintypes.BOOL, wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)
)
_GetTokenInformation = _fn(
    _advapi32, "GetTokenInformation", wintypes.BOOL,
    wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
)
_GetSidSubAuthorityCount = _fn(_advapi32, "GetSidSubAuthorityCount", ctypes.POINTER(ctypes.c_ubyte), ctypes.c_void_p)
_GetSidSubAuthority = _fn(_advapi32, "GetSidSubAuthority", ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p, wintypes.DWORD)
if _dwmapi is not None:
    _DwmGetWindowAttribute = _fn(
        _dwmapi, "DwmGetWindowAttribute", ctypes.c_long, wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD
    )

_GWL_EXSTYLE = -20
_WS_EX_TOOLWINDOW = 0x00000080
_GA_ROOT = 2
_SW_MAXIMIZE = 3
_SW_MINIMIZE = 6
_SW_RESTORE = 9
_WM_CLOSE = 0x0010
_SWP_NOSIZE = 0x0001
_SWP_NOZORDER = 0x0004
_SWP_NOACTIVATE = 0x0010
_DWMWA_EXTENDED_FRAME_BOUNDS = 9
_DWMWA_CLOAKED = 14
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_TOKEN_QUERY = 0x0008
_TOKEN_INTEGRITY_LEVEL = 25

_INTEGRITY_NAMES = (
    (0x4000, "system"),
    (0x3000, "high"),
    (0x2000, "medium"),
    (0x1000, "low"),
    (0x0000, "untrusted"),
)


class WindowNotFoundError(LookupError):
    """No window matches the given title / exe / handle."""


class _SidAndAttributes(ctypes.Structure):
    _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", wintypes.DWORD)]


class _TokenMandatoryLabel(ctypes.Structure):
    _fields_ = [("Label", _SidAndAttributes)]


@dataclass
class WindowInfo:
    """A top-level window.

    ``rect`` is ``(left, top, width, height)`` of the visible frame.
    ``integrity`` is the integrity level of its process ("medium" for normal
    apps, "high" for apps run as administrator); ``None`` if unknown.
    ``input_blocked`` is ``True`` when Windows will block input sent from
    this process to that window (it runs at a higher integrity level).
    """

    hwnd: int
    title: str
    class_name: str
    pid: int
    exe: str
    exe_path: str
    rect: Tuple[int, int, int, int]
    minimized: bool
    maximized: bool
    foreground: bool
    integrity: Optional[str]
    input_blocked: bool

    @property
    def protected(self) -> bool:
        """``True`` for Claude's editor / terminals (see ``PROTECTED_EXES``)."""
        return is_protected(self)

    def contains(self, x: int, y: int) -> bool:
        """``True`` if (*x*, *y*) lies inside the window's frame."""
        left, top, width, height = self.rect
        return left <= x < left + width and top <= y < top + height

    def to_dict(self) -> dict:
        data = asdict(self)
        data["rect"] = list(self.rect)
        data["protected"] = self.protected
        return data


# ── Process helpers ──────────────────────────────────────────────────────────
def integrity_name(level: Optional[int]) -> Optional[str]:
    """"low" / "medium" / "high" / "system" for an integrity RID."""
    if level is None:
        return None
    for threshold, name in _INTEGRITY_NAMES:
        if level >= threshold:
            return name
    return None


def _token_integrity(process_handle) -> Optional[int]:
    """Integrity RID of a process token (0x2000 medium, 0x3000 high...)."""
    token = wintypes.HANDLE()
    if not _OpenProcessToken(process_handle, _TOKEN_QUERY, ctypes.byref(token)):
        return None
    try:
        size = wintypes.DWORD(0)
        _GetTokenInformation(token, _TOKEN_INTEGRITY_LEVEL, None, 0, ctypes.byref(size))
        if not size.value:
            return None
        buffer = ctypes.create_string_buffer(size.value)
        if not _GetTokenInformation(token, _TOKEN_INTEGRITY_LEVEL, buffer, size, ctypes.byref(size)):
            return None
        label = ctypes.cast(buffer, ctypes.POINTER(_TokenMandatoryLabel)).contents
        sid = label.Label.Sid
        count = _GetSidSubAuthorityCount(sid).contents.value
        if count == 0:
            return None
        return int(_GetSidSubAuthority(sid, count - 1).contents.value)
    finally:
        _CloseHandle(token)


_self_integrity: Optional[int] = None


def self_integrity() -> Optional[int]:
    """Integrity RID of this process (cached)."""
    global _self_integrity
    if _self_integrity is None:
        _self_integrity = _token_integrity(_GetCurrentProcess())
    return _self_integrity


def _process_details(pid: int) -> Tuple[str, Optional[int]]:
    """``(exe_path, integrity_rid)`` of a process ('' / None if not readable)."""
    handle = _OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return "", None
    try:
        buffer = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(buffer))
        path = buffer.value if _QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)) else ""
        return path, _token_integrity(handle)
    finally:
        _CloseHandle(handle)


# ── Window helpers ───────────────────────────────────────────────────────────
def _title(hwnd) -> str:
    length = _GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buffer = ctypes.create_unicode_buffer(length + 1)
    _GetWindowTextW(hwnd, buffer, length + 1)
    return buffer.value


def _class_name(hwnd) -> str:
    buffer = ctypes.create_unicode_buffer(256)
    _GetClassNameW(hwnd, buffer, 256)
    return buffer.value


def _frame_rect(hwnd) -> Tuple[int, int, int, int]:
    """Visible frame ``(left, top, width, height)``; GetWindowRect as fallback."""
    rect = wintypes.RECT()
    ok = False
    if _dwmapi is not None:
        ok = _DwmGetWindowAttribute(
            hwnd, _DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(rect), ctypes.sizeof(rect)
        ) == 0
    if not ok and not _GetWindowRect(hwnd, ctypes.byref(rect)):
        return (0, 0, 0, 0)
    return (rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top)


def _outer_rect(hwnd) -> Tuple[int, int, int, int]:
    rect = wintypes.RECT()
    if not _GetWindowRect(hwnd, ctypes.byref(rect)):
        return (0, 0, 0, 0)
    return (rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top)


def _is_cloaked(hwnd) -> bool:
    """Cloaked windows (suspended UWP apps, other virtual desktops) are invisible."""
    if _dwmapi is None:
        return False
    value = wintypes.DWORD(0)
    if _DwmGetWindowAttribute(hwnd, _DWMWA_CLOAKED, ctypes.byref(value), ctypes.sizeof(value)) != 0:
        return False
    return value.value != 0


def _pid_of(hwnd) -> int:
    pid = wintypes.DWORD(0)
    _GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def _build_info(hwnd: int, foreground_hwnd, cache: Dict[int, Tuple[str, Optional[int]]]) -> WindowInfo:
    pid = _pid_of(hwnd)
    if pid not in cache:
        cache[pid] = _process_details(pid)
    exe_path, level = cache[pid]
    own = self_integrity()
    return WindowInfo(
        hwnd=int(hwnd),
        title=_title(hwnd),
        class_name=_class_name(hwnd),
        pid=pid,
        exe=exe_path.replace("/", "\\").rsplit("\\", 1)[-1] if exe_path else "",
        exe_path=exe_path,
        rect=_frame_rect(hwnd),
        minimized=bool(_IsIconic(hwnd)),
        maximized=bool(_IsZoomed(hwnd)),
        foreground=bool(foreground_hwnd) and int(foreground_hwnd) == int(hwnd),
        integrity=integrity_name(level),
        input_blocked=level is not None and own is not None and level > own,
    )


def _normalize(text: str) -> str:
    """Case- and accent-insensitive form for matching titles."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def is_protected(window: Optional[WindowInfo]) -> bool:
    """``True`` if *window* belongs to Claude's editor or a terminal."""
    return window is not None and window.exe.lower() in PROTECTED_EXES


# ── Queries ──────────────────────────────────────────────────────────────────
def window_info(hwnd: int) -> WindowInfo:
    """Information about one window handle.

    Raises:
        WindowNotFoundError: If *hwnd* is not a window.
    """
    if not hwnd or not _IsWindow(hwnd):
        raise WindowNotFoundError(f"No window with handle {hwnd}.")
    return _build_info(hwnd, _GetForegroundWindow(), {})


def list_windows(include_all: bool = False) -> List[WindowInfo]:
    """Top-level windows in z-order (front to back).

    By default only windows a person can see: visible, not cloaked, with a
    title and not a tool window.  *include_all* lists every top-level window.
    """
    handles: List[int] = []

    def callback(hwnd, _lparam):
        handles.append(hwnd)
        return True

    _EnumWindows(_WNDENUMPROC(callback), 0)
    foreground = _GetForegroundWindow()
    cache: Dict[int, Tuple[str, Optional[int]]] = {}
    windows: List[WindowInfo] = []
    for hwnd in handles:
        if not hwnd:
            continue
        if not include_all:
            if not _IsWindowVisible(hwnd) or _is_cloaked(hwnd):
                continue
            if _GetWindowLongW(hwnd, _GWL_EXSTYLE) & _WS_EX_TOOLWINDOW:
                continue
            if not _title(hwnd):
                continue
        windows.append(_build_info(hwnd, foreground, cache))
    return windows


def find_windows(
    title: Optional[str] = None,
    exe: Optional[str] = None,
    include_all: bool = False,
) -> List[WindowInfo]:
    """Windows whose title contains *title* (case and accent insensitive)
    and/or whose executable is *exe* (``"notepad"`` or ``"notepad.exe"``)."""
    result = list_windows(include_all)
    if title:
        needle = _normalize(title)
        result = [w for w in result if needle in _normalize(w.title)]
    if exe:
        name = exe.lower()
        if not name.endswith(".exe"):
            name += ".exe"
        result = [w for w in result if w.exe.lower() == name]
    return result


def find_window(spec: Union[str, int]) -> WindowInfo:
    """The topmost window matching *spec*.

    *spec* is part of the title (case and accent insensitive),
    ``"exe:notepad.exe"``, ``"pid:1234"``, ``"hwnd:0x1A2B"`` or a handle.

    Raises:
        WindowNotFoundError: If no visible window matches.
    """
    if isinstance(spec, int):
        return window_info(spec)
    text = spec.strip()
    lower = text.lower()
    if lower.startswith("hwnd:"):
        try:
            return window_info(int(text[5:].strip(), 0))
        except ValueError:
            raise WindowNotFoundError(f"Invalid window handle in {spec!r}.") from None
    if lower.startswith("pid:"):
        try:
            pid = int(text[4:].strip())
        except ValueError:
            raise WindowNotFoundError(f"Invalid process id in {spec!r}.") from None
        matches = [w for w in list_windows() if w.pid == pid]
    elif lower.startswith("exe:"):
        matches = find_windows(exe=text[4:].strip())
    else:
        matches = find_windows(title=text)
    if not matches:
        raise WindowNotFoundError(f"No visible window matches {spec!r}.")
    return matches[0]


def foreground_window() -> Optional[WindowInfo]:
    """The window that receives keyboard input, or ``None``."""
    hwnd = _GetForegroundWindow()
    if not hwnd:
        return None
    return _build_info(hwnd, hwnd, {})


def window_at(x: int, y: int) -> Optional[WindowInfo]:
    """The top-level window under the screen point (*x*, *y*), or ``None``."""
    hwnd = _WindowFromPoint(wintypes.POINT(int(x), int(y)))
    if not hwnd:
        return None
    root = _GetAncestor(hwnd, _GA_ROOT) or hwnd
    return _build_info(root, _GetForegroundWindow(), {})


# ── Actions ──────────────────────────────────────────────────────────────────
def _hwnd(target: Union[WindowInfo, int, str]) -> int:
    if isinstance(target, WindowInfo):
        return target.hwnd
    if isinstance(target, int):
        return target
    return find_window(target).hwnd


def _wait_foreground(hwnd: int, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while True:
        current = _GetForegroundWindow()
        if current and int(current) == hwnd:
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.03)


def _set_foreground(hwnd: int) -> None:
    """SetForegroundWindow while attached to the foreground thread's input."""
    foreground = _GetForegroundWindow()
    current_tid = _GetCurrentThreadId()
    foreground_tid = _GetWindowThreadProcessId(foreground, None) if foreground else 0
    attached = bool(
        foreground_tid
        and foreground_tid != current_tid
        and _AttachThreadInput(current_tid, foreground_tid, True)
    )
    try:
        _BringWindowToTop(hwnd)
        _SetForegroundWindow(hwnd)
    finally:
        if attached:
            _AttachThreadInput(current_tid, foreground_tid, False)


def focus_window(target: Union[WindowInfo, int, str], timeout: float = 2.0) -> bool:
    """Brings a window to the front (restoring it if minimized).

    Returns ``True`` once it is the foreground window.  Windows limits which
    process may change the foreground, so this tries, in order:
    SetForegroundWindow (attached to the foreground thread), the Alt+Tab
    switch (SwitchToThisWindow) and finally an Alt tap followed by
    SetForegroundWindow (the tap counts as user input and lifts the lock;
    it reaches the window that was in front, never the target).

    Args:
        target: A ``WindowInfo``, a handle or a ``find_window`` spec.
        timeout: Seconds to wait for the switch.
    """
    hwnd = _hwnd(target)
    if not _IsWindow(hwnd):
        raise WindowNotFoundError(f"No window with handle {hwnd}.")
    if _IsIconic(hwnd):
        _ShowWindow(hwnd, _SW_RESTORE)
    if _wait_foreground(hwnd, 0):
        return True
    step = timeout / 3
    _set_foreground(hwnd)
    if _wait_foreground(hwnd, step):
        return True
    _SwitchToThisWindow(hwnd, True)
    if _wait_foreground(hwnd, step):
        return True
    from . import _sendinput as _si  # the tracked input layer

    # A key press makes Windows accept the next foreground change.
    alt_scan, alt_extended = _si.resolve_key("alt")
    _si.send_scan(alt_scan, extended=alt_extended)
    time.sleep(0.02)
    _si.send_scan(alt_scan, key_up=True, extended=alt_extended)
    _set_foreground(hwnd)
    return _wait_foreground(hwnd, step)


def minimize_window(target: Union[WindowInfo, int, str]) -> None:
    """Minimizes a window."""
    _ShowWindow(_hwnd(target), _SW_MINIMIZE)


def maximize_window(target: Union[WindowInfo, int, str]) -> None:
    """Maximizes a window."""
    _ShowWindow(_hwnd(target), _SW_MAXIMIZE)


def restore_window(target: Union[WindowInfo, int, str]) -> None:
    """Restores a minimized or maximized window."""
    _ShowWindow(_hwnd(target), _SW_RESTORE)


def close_window(target: Union[WindowInfo, int, str]) -> None:
    """Asks a window to close (WM_CLOSE); the app may ask to save first."""
    _PostMessageW(_hwnd(target), _WM_CLOSE, 0, 0)


def move_window(
    target: Union[WindowInfo, int, str],
    left: int,
    top: int,
    width: Optional[int] = None,
    height: Optional[int] = None,
) -> None:
    """Moves (and optionally resizes) a window so its visible frame is at
    (*left*, *top*) with size *width* × *height*."""
    hwnd = _hwnd(target)
    if _IsIconic(hwnd) or _IsZoomed(hwnd):
        _ShowWindow(hwnd, _SW_RESTORE)
    frame = _frame_rect(hwnd)
    outer = _outer_rect(hwnd)
    # Invisible resize borders between GetWindowRect and the visible frame.
    border_left = frame[0] - outer[0]
    border_top = frame[1] - outer[1]
    border_right = (outer[0] + outer[2]) - (frame[0] + frame[2])
    border_bottom = (outer[1] + outer[3]) - (frame[1] + frame[3])
    flags = _SWP_NOZORDER | _SWP_NOACTIVATE
    if width is None or height is None:
        flags |= _SWP_NOSIZE
        width, height = frame[2], frame[3]
    _SetWindowPos(
        hwnd, None,
        int(left) - border_left, int(top) - border_top,
        int(width) + border_left + border_right, int(height) + border_top + border_bottom,
        flags,
    )

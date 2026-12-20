"""UI Automation: find and operate controls by name and type.

Needs the ``uia`` extra (``pip install "deskctl[uia]"``, the
``uiautomation`` package).  Works with most Win32, WinForms, WPF, UWP, Qt
and Chromium/Electron apps, which expose an accessibility tree.  Games and
apps that draw their own UI expose little or nothing: use OCR, images or
colours there.

Boxes are ``[left, top, width, height]`` in screen pixels.
"""

import time
from dataclasses import dataclass, field
from typing import Iterable, List, Optional, Union

from . import actions as _actions
from . import windows as _w
from ._text import normalize_text

__all__ = [
    "INTERACTIVE_TYPES",
    "UiaUnavailableError",
    "ElementNotFoundError",
    "AmbiguousElementError",
    "Element",
    "list_elements",
    "find_element",
    "invoke",
    "set_value",
]

INSTALL_HINT = 'pip install "deskctl[uia]"'

# Control types listed by default: the ones a person clicks or types into.
INTERACTIVE_TYPES = frozenset({
    "Button", "SplitButton", "Edit", "Document", "ComboBox", "CheckBox",
    "RadioButton", "Hyperlink", "MenuItem", "ListItem", "TabItem", "TreeItem",
    "DataItem", "Slider", "Spinner",
})

_VALUE_PREVIEW = 200  # characters of an element's value that are returned

WindowLike = Union[_w.WindowInfo, int, str, None]


class UiaUnavailableError(RuntimeError):
    """The ``uiautomation`` package is not installed."""


class ElementNotFoundError(LookupError):
    """No element matches."""


class AmbiguousElementError(LookupError):
    """Several elements match; ``candidates`` holds them."""

    def __init__(self, message: str, candidates: List["Element"]):
        super().__init__(message)
        self.candidates = candidates


def _auto():
    """Imports ``uiautomation`` lazily (an optional extra)."""
    try:
        import uiautomation as auto
    except ImportError as exc:
        raise UiaUnavailableError(f"UI Automation needs the uiautomation package: {INSTALL_HINT}") from exc
    # Never write uiautomation's "@AutomationLog.txt" into the working folder.
    auto.Logger.SetLogFile("")
    return auto


@dataclass
class Element:
    """A UI element found by ``list_elements``."""

    id: int
    name: str
    type: str
    automation_id: str
    class_name: str
    box: List[int]
    enabled: bool
    patterns: List[str]
    value: Optional[str] = None
    checked: Optional[bool] = None
    selected: Optional[bool] = None
    control: object = field(default=None, repr=False, compare=False)

    @property
    def center(self) -> List[int]:
        left, top, width, height = self.box
        return [left + width // 2, top + height // 2]

    def to_dict(self) -> dict:
        data = {
            "id": self.id,
            "name": self.name,
            "type": self.type,
            "automation_id": self.automation_id,
            "class_name": self.class_name,
            "box": list(self.box),
            "center": self.center,
            "enabled": self.enabled,
            "patterns": list(self.patterns),
        }
        for key in ("value", "checked", "selected"):
            value = getattr(self, key)
            if value is not None:
                data[key] = value
        return data


def _window(window: WindowLike) -> _w.WindowInfo:
    if window is None:
        found = _w.foreground_window()
        if found is None:
            raise _w.WindowNotFoundError("There is no foreground window.")
        return found
    if isinstance(window, _w.WindowInfo):
        return window
    return _w.find_window(window)


def _short_type(control) -> str:
    name = control.ControlTypeName or ""
    return name[:-7] if name.endswith("Control") else name


def _type_filter(types: Union[str, Iterable[str], None]) -> Optional[set]:
    if types is None:
        return None
    if isinstance(types, str):
        types = types.split(",")
    result = set()
    for item in types:
        item = item.strip().lower()
        if item.endswith("control"):
            item = item[:-7]
        if item:
            result.add(item)
    return result or None


def _patterns(auto, control) -> dict:
    """The supported patterns of interest, by short name."""
    found = {}
    for label, pid in (
        ("invoke", auto.PatternId.InvokePattern),
        ("toggle", auto.PatternId.TogglePattern),
        ("select", auto.PatternId.SelectionItemPattern),
        ("expand", auto.PatternId.ExpandCollapsePattern),
        ("value", auto.PatternId.ValuePattern),
    ):
        try:
            pattern = control.GetPattern(pid)
        except Exception:
            pattern = None
        if pattern:
            found[label] = pattern
    return found


def _describe(auto, control, index: int, box: List[int]) -> Element:
    patterns = _patterns(auto, control)
    element = Element(
        id=index,
        name=control.Name or "",
        type=_short_type(control),
        automation_id=control.AutomationId or "",
        class_name=control.ClassName or "",
        box=box,
        enabled=bool(control.IsEnabled),
        patterns=sorted(patterns),
        control=control,
    )
    try:
        if "value" in patterns and not control.IsPassword:
            element.value = (patterns["value"].Value or "")[:_VALUE_PREVIEW]
        if "toggle" in patterns:
            element.checked = patterns["toggle"].ToggleState == 1
        if "select" in patterns:
            element.selected = bool(patterns["select"].IsSelected)
    except Exception:
        pass  # the element changed or vanished while being read
    return element


def list_elements(
    window: WindowLike = None,
    name: Optional[str] = None,
    type: Union[str, Iterable[str], None] = None,
    automation_id: Optional[str] = None,
    *,
    exact: bool = False,
    all_types: bool = False,
    include_offscreen: bool = False,
    depth: int = 12,
    max_items: int = 300,
    timeout: float = 8.0,
) -> dict:
    """Lists the UI elements of a window, in tree order.

    Args:
        window: The window (``WindowInfo``, handle or ``find_window`` spec);
            default: the foreground window.
        name: Keep elements whose name contains this (case and accent
            insensitive), or equals it with *exact*.
        type: Control type(s), e.g. ``"Button"`` or ``"Edit,ComboBox"``.
            Default: the interactive types (``INTERACTIVE_TYPES``).
        automation_id: Keep elements with this AutomationId.
        exact: Match *name* exactly (case sensitive).
        all_types: List every type (panes, texts, groups...).
        include_offscreen: Also list elements scrolled out of view or with
            an empty box.
        depth: Maximum depth of the tree walk.
        max_items: Stop after this many matching elements.
        timeout: Stop walking after this many seconds (big or hung apps).

    Returns:
        ``{"window", "elements": [Element...], "truncated", "scanned"}``.
    """
    auto = _auto()
    win = _window(window)
    root = auto.ControlFromHandle(win.hwnd)
    if root is None:
        raise ElementNotFoundError(f"UI Automation cannot read window {win.title!r}.")
    wanted_types = _type_filter(type)
    wanted_name = (name if exact else normalize_text(name)) if name else None
    deadline = time.monotonic() + timeout

    elements: List[Element] = []
    scanned = 0
    truncated = False
    for control, _depth in auto.WalkControl(root, includeTop=False, maxDepth=depth):
        scanned += 1
        if time.monotonic() > deadline:
            truncated = True
            break
        try:
            short = _short_type(control)
            if wanted_types is not None:
                if short.lower() not in wanted_types:
                    continue
            elif not all_types and short not in INTERACTIVE_TYPES:
                continue
            if wanted_name is not None:
                label = control.Name or ""
                if exact:
                    if label != wanted_name:
                        continue
                elif wanted_name not in normalize_text(label):
                    continue
            if automation_id is not None and control.AutomationId != automation_id:
                continue
            rect = control.BoundingRectangle
            box = [rect.left, rect.top, rect.width(), rect.height()]
            if not include_offscreen and (box[2] <= 0 or box[3] <= 0 or control.IsOffscreen):
                continue
            elements.append(_describe(auto, control, len(elements) + 1, box))
        except Exception:
            continue  # elements can vanish while the tree is walked
        if len(elements) >= max_items:
            truncated = True
            break
    return {"window": win, "elements": elements, "truncated": truncated, "scanned": scanned}


def find_element(
    window: WindowLike = None,
    name: Optional[str] = None,
    type: Union[str, Iterable[str], None] = None,
    automation_id: Optional[str] = None,
    *,
    nth: Optional[int] = None,
    exact: bool = False,
    all_types: bool = False,
    timeout: float = 8.0,
) -> Element:
    """The one element that matches (see ``list_elements`` for the filters).

    With several matches, an element whose name equals *name* (ignoring
    case and accents) wins if it is the only one; otherwise pass *nth*
    (1 = first in tree order).

    Raises:
        ElementNotFoundError: If nothing matches.
        AmbiguousElementError: If several match and *nth* is not given.
    """
    if name is None and type is None and automation_id is None:
        raise ValueError("Give a name, a type or an automation_id.")
    # A type filter searches every type, so find_element(type="Text") works.
    found = list_elements(
        window, name, type, automation_id, exact=exact,
        all_types=all_types or type is not None, timeout=timeout,
    )
    elements = found["elements"]
    if not elements:
        raise ElementNotFoundError("No element matches.")
    if nth is not None:
        if not 1 <= nth <= len(elements):
            raise ElementNotFoundError(f"There are {len(elements)} matches; nth={nth} is out of range.")
        return elements[nth - 1]
    if len(elements) == 1:
        return elements[0]
    if name is not None and not exact:
        wanted = normalize_text(name)
        same = [e for e in elements if normalize_text(e.name) == wanted]
        if len(same) == 1:
            return same[0]
    raise AmbiguousElementError(
        f"{len(elements)} elements match; choose one with nth.", elements
    )


def invoke(element: Element, mouse: bool = False) -> str:
    """Activates an element: presses a button, toggles a checkbox, selects
    an item, expands / collapses a menu or combo box.

    Uses the element's UI Automation pattern (works even if the window is
    covered); with *mouse*, or when it has none, clicks its center.  Note
    that a Win32 button whose action opens a modal dialog may only return
    once that dialog closes.

    Returns:
        How it was done: ``"invoke"``, ``"toggle"``, ``"select"``,
        ``"expand"``, ``"collapse"`` or ``"click"``.
    """
    auto = _auto()
    if not mouse:
        patterns = _patterns(auto, element.control)
        if "invoke" in patterns:
            patterns["invoke"].Invoke(waitTime=0)
            return "invoke"
        if "toggle" in patterns:
            patterns["toggle"].Toggle(waitTime=0)
            return "toggle"
        if "select" in patterns:
            patterns["select"].Select(waitTime=0)
            return "select"
        if "expand" in patterns:
            pattern = patterns["expand"]
            if pattern.ExpandCollapseState == auto.ExpandCollapseState.Expanded:
                pattern.Collapse(waitTime=0)
                return "collapse"
            pattern.Expand(waitTime=0)
            return "expand"
    x, y = element.center
    _actions.click(x, y)
    return "click"


def _same_text(a: str, b: str) -> bool:
    return a.replace("\r\n", "\n").replace("\r", "\n") == b.replace("\r\n", "\n").replace("\r", "\n")


def set_value(element: Element, text: str, paste_over: int = 200) -> str:
    """Replaces the text of an edit field or document with *text*.

    Uses the element's ValuePattern when it has one and the value really
    changes; otherwise focuses the element, selects all (Ctrl+A) and types
    the text (pastes it when longer than *paste_over* characters).  The
    fallback sends keystrokes, so the element's window must be in front.

    Returns:
        ``"value"``, ``"type"`` or ``"paste"``.
    """
    auto = _auto()
    control = element.control
    pattern = _patterns(auto, control).get("value")
    if pattern is not None and not pattern.IsReadOnly:
        try:
            pattern.SetValue(text, waitTime=0)
            if _same_text(pattern.Value or "", text):
                return "value"
        except Exception:
            pass  # some apps refuse SetValue: type instead
    control.SetFocus()
    time.sleep(0.1)
    _actions.hotkey("ctrl+a")
    time.sleep(0.05)
    if len(text) > paste_over:
        _actions.paste_text(text)
        return "paste"
    _actions.type_text(text)
    return "type"

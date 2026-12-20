"""Screen capture, screenshots for Claude, colours, finding images and
colours on screen, and screen waits.

Coordinates are physical pixels of the virtual desktop.  Regions accept a
``Region``, a ``(left, top, width, height)`` sequence, a dict with those
keys, or ``None`` for the whole desktop.
"""

import ctypes
import os
import time
from dataclasses import dataclass
from datetime import datetime
from math import ceil
from typing import Callable, List, Optional, Sequence, Tuple, Union

import cv2
import numpy as np

try:
    from mss import MSS as mss  # mss >= 10.2, where mss.mss() is deprecated
except ImportError:  # older mss
    from mss import mss

from . import _sendinput as _si
from . import state

__all__ = [
    "Region",
    "HSVRange",
    "Match",
    "to_region",
    "clip_region",
    "virtual_screen",
    "monitors",
    "capture",
    "screenshot",
    "pixel_color",
    "color_stats",
    "suggest_hsv_range",
    "color_mask",
    "find_color",
    "tune_color",
    "load_image",
    "is_flat",
    "find_image",
    "save_template",
    "wait_change",
    "wait_stable",
]



@dataclass
class Region:
    """A rectangle of the screen (virtual-desktop pixels)."""

    left: int
    top: int
    width: int
    height: int

    def as_dict(self) -> dict:
        return {"left": self.left, "top": self.top, "width": self.width, "height": self.height}

    def as_tuple(self) -> Tuple[int, int, int, int]:
        return (self.left, self.top, self.width, self.height)


@dataclass
class HSVRange:
    """A colour range in HSV, OpenCV scale (H 0-179, S and V 0-255).

    A range with ``hue_min > hue_max`` wraps around 0: ``HSVRange(170, 10,
    ...)`` matches hues 170-179 and 0-10, which is how reds are selected.
    The default range matches every colour.
    """

    hue_min: int = 0
    hue_max: int = 179
    sat_min: int = 0
    sat_max: int = 255
    val_min: int = 0
    val_max: int = 255

    @property
    def lower(self) -> np.ndarray:
        return np.array([self.hue_min, self.sat_min, self.val_min])

    @property
    def upper(self) -> np.ndarray:
        return np.array([self.hue_max, self.sat_max, self.val_max])


RegionLike = Union[Region, Sequence[int], dict, None]

MAX_SHOTS = 100              # screenshots kept in the shots folder
DEFAULT_MAX_SIDE = 1280      # long side of a screenshot sent to Claude


# ── Regions ──────────────────────────────────────────────────────────────────
def virtual_screen() -> Region:
    """The desktop spanning every monitor."""
    return Region(*_si.virtual_screen())


def to_region(region: RegionLike) -> Region:
    """Converts a region-like value to a ``Region`` (``None`` = whole desktop)."""
    if region is None:
        return virtual_screen()
    if isinstance(region, Region):
        return region
    if isinstance(region, dict):
        return Region(int(region["left"]), int(region["top"]), int(region["width"]), int(region["height"]))
    left, top, width, height = region
    return Region(int(left), int(top), int(width), int(height))


def clip_region(region: RegionLike) -> Region:
    """*region* intersected with the desktop.

    Raises:
        ValueError: If nothing of it is on screen.
    """
    reg = to_region(region)
    desk = virtual_screen()
    left = max(reg.left, desk.left)
    top = max(reg.top, desk.top)
    right = min(reg.left + reg.width, desk.left + desk.width)
    bottom = min(reg.top + reg.height, desk.top + desk.height)
    if right <= left or bottom <= top:
        raise ValueError(
            f"Region {reg.as_tuple()} is outside the screen {desk.as_tuple()}."
        )
    return Region(left, top, right - left, bottom - top)


def _monitor_scale(monitor: dict) -> Optional[float]:
    """Windows display scaling of a monitor (1.0 = 100 %), if available."""
    try:
        user32 = ctypes.WinDLL("user32")
        shcore = ctypes.WinDLL("shcore")
    except OSError:
        return None

    class _Point(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

    user32.MonitorFromPoint.restype = ctypes.c_void_p
    user32.MonitorFromPoint.argtypes = [_Point, ctypes.c_uint]
    center = _Point(monitor["left"] + monitor["width"] // 2, monitor["top"] + monitor["height"] // 2)
    handle = user32.MonitorFromPoint(center, 2)  # MONITOR_DEFAULTTONEAREST
    dpi_x, dpi_y = ctypes.c_uint(), ctypes.c_uint()
    if shcore.GetDpiForMonitor(ctypes.c_void_p(handle), 0, ctypes.byref(dpi_x), ctypes.byref(dpi_y)) != 0:
        return None
    return round(dpi_x.value / 96, 2)


def monitors() -> List[dict]:
    """Every monitor: index (1 = first), position, size, primary flag, scale."""
    with mss() as sct:
        found = sct.monitors[1:]
    result = []
    for index, mon in enumerate(found, 1):
        result.append(
            {
                "index": index,
                "rect": [mon["left"], mon["top"], mon["width"], mon["height"]],
                "primary": mon["left"] == 0 and mon["top"] == 0,
                "scale": _monitor_scale(mon),
            }
        )
    return result


# ── Capture ──────────────────────────────────────────────────────────────────
def capture(region: RegionLike = None, sct=None) -> np.ndarray:
    """Grabs *region* of the screen as a BGR ``numpy`` image."""
    reg = clip_region(region)
    if sct is None:
        with mss() as own:
            shot = own.grab(reg.as_dict())
    else:
        shot = sct.grab(reg.as_dict())
    return np.ascontiguousarray(np.asarray(shot)[:, :, :3])


def load_image(path: Union[str, os.PathLike]) -> np.ndarray:
    """Reads an image file as BGR (works with non-ASCII paths).

    Raises:
        FileNotFoundError: If the file does not exist.
        ValueError: If it is not a readable image.
    """
    data = np.fromfile(os.fspath(path), dtype=np.uint8)
    image = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f"Cannot read image {os.fspath(path)!r}.")
    return image


def _write_png(path: Union[str, os.PathLike], image: np.ndarray) -> str:
    path = os.fspath(path)
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    ok, encoded = cv2.imencode(".png", image)
    if not ok:
        raise ValueError("Could not encode the image as PNG.")
    encoded.tofile(path)
    return os.path.abspath(path)


def _new_shot_path() -> str:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3]
    return str(state.shots_dir() / f"shot-{stamp}.png")


def _prune_shots(keep: int = MAX_SHOTS) -> None:
    shots = sorted(state.shots_dir().glob("shot-*.png"))
    for old in shots[:-keep]:
        try:
            old.unlink()
        except OSError:
            pass


# ── Screenshot overlays ──────────────────────────────────────────────────────
_FONT = cv2.FONT_HERSHEY_SIMPLEX


def _label(image: np.ndarray, text: str, x: int, y: int,
           fg=(255, 255, 255), bg=(0, 0, 0), scale: float = 0.4) -> None:
    """Draws *text* with a filled background, top-left corner at (x, y)."""
    (tw, th), base = cv2.getTextSize(text, _FONT, scale, 1)
    h, w = image.shape[:2]
    x = int(min(max(x, 0), max(w - tw - 4, 0)))
    y = int(min(max(y, 0), max(h - th - base - 4, 0)))
    cv2.rectangle(image, (x, y), (x + tw + 4, y + th + base + 4), bg, -1)
    cv2.putText(image, text, (x + 2, y + th + 2), _FONT, scale, fg, 1, cv2.LINE_AA)


def _draw_grid(image: np.ndarray, reg: Region, scale: float, step: int) -> None:
    """Lines every *step* screen pixels, labelled with screen coordinates."""
    h, w = image.shape[:2]
    overlay = image.copy()
    color = (255, 0, 255)
    xs = range(ceil(reg.left / step) * step, reg.left + reg.width, step)
    ys = range(ceil(reg.top / step) * step, reg.top + reg.height, step)
    for gx in xs:
        ix = int(round((gx - reg.left) * scale))
        cv2.line(overlay, (ix, 0), (ix, h - 1), color, 1)
    for gy in ys:
        iy = int(round((gy - reg.top) * scale))
        cv2.line(overlay, (0, iy), (w - 1, iy), color, 1)
    cv2.addWeighted(overlay, 0.55, image, 0.45, 0, dst=image)
    # Label only every k-th line so labels stay ~48 px apart in the image.
    # X labels run along the top edge, Y labels down the left edge; those
    # that would sit on the other row of labels are skipped.
    every = max(1, ceil(48 / (step * scale)))
    for gx in xs:
        ix = int(round((gx - reg.left) * scale))
        if (gx // step) % every == 0 and ix >= 30:
            _label(image, str(gx), ix + 2, 0)
    for gy in ys:
        iy = int(round((gy - reg.top) * scale))
        if (gy // step) % every == 0 and iy >= 18:
            _label(image, str(gy), 0, iy + 2)


def _to_image(reg: Region, scale: float, x: float, y: float) -> Tuple[int, int]:
    return int(round((x - reg.left) * scale)), int(round((y - reg.top) * scale))


def _draw_box(image: np.ndarray, reg: Region, scale: float, item: dict) -> None:
    left, top, width, height = item["box"]
    x0, y0 = _to_image(reg, scale, left, top)
    x1, y1 = _to_image(reg, scale, left + width, top + height)
    cv2.rectangle(image, (x0, y0), (max(x1, x0 + 1), max(y1, y0 + 1)), (0, 255, 255), 2)
    label = str(item.get("id", ""))
    if label:
        (_tw, th), base = cv2.getTextSize(label, _FONT, 0.45, 1)
        ly = y0 - th - base - 4 if y0 - th - base - 4 >= 0 else y0
        _label(image, label, x0, ly, fg=(0, 0, 0), bg=(0, 255, 255), scale=0.45)


def _draw_mark(image: np.ndarray, reg: Region, scale: float, x: int, y: int) -> None:
    ix, iy = _to_image(reg, scale, x, y)
    color = (0, 220, 0)
    cv2.line(image, (ix - 12, iy), (ix + 12, iy), color, 2)
    cv2.line(image, (ix, iy - 12), (ix, iy + 12), color, 2)
    cv2.circle(image, (ix, iy), 4, (0, 0, 0), 1)
    _label(image, f"{x},{y}", ix + 8, iy + 8, fg=(0, 0, 0), bg=(0, 220, 0))


def _draw_cursor(image: np.ndarray, reg: Region, scale: float, x: int, y: int) -> None:
    ix, iy = _to_image(reg, scale, x, y)
    cv2.circle(image, (ix, iy), 7, (0, 0, 255), 2)
    cv2.circle(image, (ix, iy), 1, (0, 0, 255), -1)


def screenshot(
    region: RegionLike = None,
    *,
    path: Optional[Union[str, os.PathLike]] = None,
    max_side: int = DEFAULT_MAX_SIDE,
    scale: Optional[float] = None,
    grid: Optional[int] = None,
    cursor: bool = True,
    marks: Sequence[Tuple[int, int]] = (),
    boxes: Sequence[dict] = (),
    image: Optional[np.ndarray] = None,
) -> dict:
    """Saves a PNG screenshot made for reading by a model or a person.

    The image is shrunk so its long side is at most *max_side* (unless a
    *scale* is given, e.g. 2 to zoom into a small region).  Overlays are
    drawn in screen coordinates: ``grid`` lines every N screen pixels with
    labels, a red circle at the cursor, green crosshairs at *marks* and
    numbered yellow *boxes* (dicts with ``id`` and ``box``).

    Convert an image point back to the screen with
    ``screen = region_origin + image_point / scale``, or read the grid labels.

    Args:
        region: Area to capture (default: the whole desktop).
        path: Output file (default: a new file in the deskctl shots folder;
            only the newest 100 are kept).
        max_side: Longest side of the saved image when *scale* is ``None``.
        scale: Explicit scale factor (0.1-4).
        grid: Grid spacing in screen pixels, or ``None``.
        cursor: Draw the cursor position.
        marks: Screen points to mark with a crosshair.
        boxes: Boxes to draw, in screen coordinates.
        image: Use this BGR image of *region* instead of capturing.

    Returns:
        ``{"path", "region": [l, t, w, h], "scale", "size": [w, h],
        "cursor": [x, y]}``.
    """
    reg = clip_region(region)
    img = capture(reg) if image is None else image.copy()
    height, width = img.shape[:2]
    if scale is None:
        factor = min(1.0, max_side / max(width, height))
    else:
        factor = float(scale)
        if not 0.1 <= factor <= 4:
            raise ValueError("scale must be between 0.1 and 4.")
    if factor != 1.0:
        size = (max(1, round(width * factor)), max(1, round(height * factor)))
        interpolation = cv2.INTER_AREA if factor < 1 else cv2.INTER_CUBIC
        img = cv2.resize(img, size, interpolation=interpolation)

    if grid:
        if grid < 5:
            raise ValueError("grid spacing must be at least 5 pixels.")
        _draw_grid(img, reg, factor, int(grid))
    for item in boxes:
        _draw_box(img, reg, factor, item)
    for mx, my in marks:
        _draw_mark(img, reg, factor, int(mx), int(my))
    cur_x, cur_y = _si.cursor_position()
    if cursor and reg.left <= cur_x < reg.left + reg.width and reg.top <= cur_y < reg.top + reg.height:
        _draw_cursor(img, reg, factor, cur_x, cur_y)

    out = _write_png(path, img) if path else _write_png(_new_shot_path(), img)
    if not path:
        _prune_shots()
    return {
        "path": out,
        "region": [reg.left, reg.top, reg.width, reg.height],
        "scale": round(factor, 4),
        "size": [img.shape[1], img.shape[0]],
        "cursor": [int(cur_x), int(cur_y)],
    }


# ── Colour ───────────────────────────────────────────────────────────────────
def _hsv_list(rng: HSVRange) -> List[int]:
    return [rng.hue_min, rng.hue_max, rng.sat_min, rng.sat_max, rng.val_min, rng.val_max]


def suggest_hsv_range(
    hue: int, sat: int, val: int, hue_tol: int = 8, sat_tol: int = 60, val_tol: int = 60
) -> HSVRange:
    """An ``HSVRange`` around one HSV colour (OpenCV scale).

    Very dark colours ignore hue and saturation, greys and whites ignore
    hue, and reds get a range that wraps around 0 (``hue_min > hue_max``).
    """
    if val < 50:
        return HSVRange(0, 179, 0, 255, 0, min(255, val + val_tol))
    if sat < 40:
        return HSVRange(0, 179, 0, min(255, sat + sat_tol), max(0, val - val_tol), min(255, val + val_tol))
    return HSVRange(
        (hue - hue_tol) % 180,
        (hue + hue_tol) % 180,
        max(0, sat - sat_tol),
        min(255, sat + sat_tol),
        max(0, val - val_tol),
        min(255, val + val_tol),
    )


def _describe_bgr(bgr: np.ndarray) -> dict:
    b, g, r = (int(v) for v in bgr)
    pixel = np.array([[[b, g, r]]], dtype=np.uint8)
    h, s, v = (int(c) for c in cv2.cvtColor(pixel, cv2.COLOR_BGR2HSV)[0, 0])
    return {
        "rgb": [r, g, b],
        "hex": f"#{r:02X}{g:02X}{b:02X}",
        "hsv": [h, s, v],
        "suggested_hsv": _hsv_list(suggest_hsv_range(h, s, v)),
    }


def pixel_color(x: int, y: int) -> dict:
    """Colour of the screen pixel (*x*, *y*): RGB, hex, HSV and a suggested
    ``HSVRange`` (as ``[hue_min, hue_max, sat_min, sat_max, val_min, val_max]``)."""
    img = capture(Region(int(x), int(y), 1, 1))
    return {"x": int(x), "y": int(y), **_describe_bgr(img[0, 0])}


def color_stats(region: RegionLike = None, k: int = 3) -> dict:
    """The *k* dominant colours of a region (k-means), largest first, each
    with its share of the region and a suggested ``HSVRange``."""
    reg = clip_region(region)
    img = capture(reg)
    height, width = img.shape[:2]
    factor = min(1.0, 200 / max(width, height))
    if factor < 1.0:
        img = cv2.resize(img, (max(1, round(width * factor)), max(1, round(height * factor))),
                         interpolation=cv2.INTER_AREA)
    data = img.reshape(-1, 3).astype(np.float32)
    k = max(1, min(int(k), len(data)))
    cv2.setRNGSeed(0)
    criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 1.0)
    _compactness, labels, centers = cv2.kmeans(data, k, None, criteria, 3, cv2.KMEANS_PP_CENTERS)
    counts = np.bincount(labels.flatten(), minlength=k)
    colors = []
    for index in np.argsort(-counts):
        if counts[index] == 0:
            continue
        bgr = np.clip(np.round(centers[index]), 0, 255).astype(np.uint8)
        colors.append({**_describe_bgr(bgr), "fraction": round(float(counts[index]) / len(data), 3)})
    return {"region": [reg.left, reg.top, reg.width, reg.height], "colors": colors}


def color_mask(image: np.ndarray, hsv: HSVRange, merge: int = 0) -> np.ndarray:
    """Binary mask of the pixels of *image* (BGR) inside *hsv*.

    With *merge*, gaps of up to that many pixels are closed, so nearby blobs
    (e.g. the letters of a word) become one object.
    """
    hsv_image = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
    lower, upper = hsv.lower, hsv.upper
    if lower[0] <= upper[0]:
        mask = cv2.inRange(hsv_image, lower, upper)
    else:
        # The hue range crosses 0 (reds: 170 -> 10): [lower..179] + [0..upper].
        high = cv2.inRange(hsv_image, lower, np.array([179, upper[1], upper[2]]))
        low = cv2.inRange(hsv_image, np.array([0, lower[1], lower[2]]), upper)
        mask = cv2.bitwise_or(high, low)
    if merge > 0:
        kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (merge + 1, merge + 1))
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
    return mask


def find_color(
    hsv: HSVRange,
    region: RegionLike = None,
    *,
    min_area: float = 0.0,
    merge: int = 0,
    image: Optional[np.ndarray] = None,
) -> List[dict]:
    """Finds the objects of one colour: each blob of pixels inside *hsv*.

    Args:
        hsv: The colour range (see ``pixel_color`` / ``suggest_hsv_range``).
        region: Area to search (default: the whole desktop).
        min_area: Ignore blobs smaller than this many pixels (noise).  With
            *merge* it applies to each merged group.
        merge: Merge blobs separated by gaps of up to this many pixels, e.g.
            the letters of a word.  0 = no merging.
        image: BGR image of *region* to search instead of capturing.

    Returns:
        Dicts with ``center`` (the centroid), ``box`` (left, top, width,
        height) and ``area`` (px²), in screen coordinates, largest first.
    """
    if merge < 0:
        raise ValueError("merge must be >= 0.")
    reg = clip_region(region)
    frame = capture(reg) if image is None else image
    contours, _ = cv2.findContours(color_mask(frame, hsv, merge), cv2.RETR_EXTERNAL,
                                   cv2.CHAIN_APPROX_SIMPLE)
    found = []
    for contour in contours:
        area = float(cv2.contourArea(contour))
        moments = cv2.moments(contour)
        if area < min_area or moments["m00"] == 0:
            continue
        x, y, w, h = cv2.boundingRect(contour)
        found.append({
            "center": (int(moments["m10"] / moments["m00"]) + reg.left,
                       int(moments["m01"] / moments["m00"]) + reg.top),
            "box": (x + reg.left, y + reg.top, w, h),
            "area": area,
        })
    found.sort(key=lambda d: -d["area"])
    return found


TUNE_WINDOW = "deskctl - colour"
PREVIEW_WINDOW = "deskctl - preview"


def tune_color(
    region: RegionLike = None,
    hsv: Optional[HSVRange] = None,
    merge: int = 0,
    quit_key: str = "q",
) -> Tuple[Region, HSVRange, int]:
    """Lets the person tune a colour range by eye, with sliders.

    A preview shows only what the range selects.  The person moves the
    sliders (area, HSV, Merge) until only the wanted objects remain, then
    presses *quit_key* in the preview (or closes a window).

    Returns:
        ``(region, hsv, merge)`` as they were when the person finished.
    """
    reg = clip_region(region)
    rng = hsv or HSVRange()
    desk = virtual_screen()

    cv2.namedWindow(TUNE_WINDOW, cv2.WINDOW_AUTOSIZE)
    sliders = (
        ("Left", reg.left - desk.left, desk.width - 1),
        ("Top", reg.top - desk.top, desk.height - 1),
        ("Width", reg.width, desk.width),
        ("Height", reg.height, desk.height),
        ("Hue Min", rng.hue_min, 179), ("Hue Max", rng.hue_max, 179),
        ("Sat Min", rng.sat_min, 255), ("Sat Max", rng.sat_max, 255),
        ("Val Min", rng.val_min, 255), ("Val Max", rng.val_max, 255),
        ("Merge", int(merge), max(50, int(merge))),
    )
    for name, value, top_value in sliders:
        cv2.createTrackbar(name, TUNE_WINDOW, int(value), int(top_value), lambda _value: None)
    cv2.namedWindow(PREVIEW_WINDOW, cv2.WINDOW_NORMAL)

    def read() -> Tuple[Region, HSVRange, int]:
        value = {name: cv2.getTrackbarPos(name, TUNE_WINDOW) for name, _v, _t in sliders}
        left = desk.left + value["Left"]
        top = desk.top + value["Top"]
        width = max(1, min(value["Width"], desk.left + desk.width - left))
        height = max(1, min(value["Height"], desk.top + desk.height - top))
        return (Region(left, top, width, height),
                HSVRange(value["Hue Min"], value["Hue Max"], value["Sat Min"], value["Sat Max"],
                         value["Val Min"], value["Val Max"]),
                value["Merge"])

    try:
        with mss() as sct:
            while True:
                try:
                    reg, rng, merge = read()
                except cv2.error:
                    break  # the slider window was closed
                frame = capture(reg, sct)
                preview = cv2.bitwise_and(frame, frame, mask=color_mask(frame, rng, merge))
                cv2.imshow(PREVIEW_WINDOW, preview)
                if cv2.waitKey(20) & 0xFF == ord(quit_key):
                    break
                try:
                    if cv2.getWindowProperty(PREVIEW_WINDOW, cv2.WND_PROP_VISIBLE) < 1:
                        break  # the preview was closed
                except cv2.error:
                    break
    finally:
        cv2.destroyAllWindows()
    return reg, rng, merge


# ── Template matching ────────────────────────────────────────────────────────
@dataclass
class Match:
    """One template match, in screen coordinates."""

    left: int
    top: int
    width: int
    height: int
    score: float

    @property
    def center(self) -> Tuple[int, int]:
        return (self.left + self.width // 2, self.top + self.height // 2)

    def to_dict(self) -> dict:
        return {
            "box": [self.left, self.top, self.width, self.height],
            "center": list(self.center),
            "score": round(self.score, 4),
        }


def is_flat(image: np.ndarray, tolerance: float = 2.0) -> bool:
    """``True`` if *image* is (almost) a single colour, i.e. has no texture."""
    channels = image.reshape(-1, image.shape[2]) if image.ndim == 3 else image.reshape(-1, 1)
    return float(channels.std(axis=0).max()) < tolerance


def find_image(
    needle: Union[str, os.PathLike, np.ndarray],
    region: RegionLike = None,
    confidence: float = 0.8,
    grayscale: bool = False,
    max_results: int = 1,
    haystack: Optional[np.ndarray] = None,
) -> List[Match]:
    """Finds an image on screen, best match first.

    Uses normalized correlation (``TM_CCOEFF_NORMED``).  Overlapping matches
    are merged.  A single-colour template is compared by colour difference
    instead (for those ``find_color`` is usually the better tool).

    Args:
        needle: Template image path or BGR array.
        region: Area to search (default: the whole desktop).
        confidence: Minimum score (0-1).
        grayscale: Compare in grayscale (faster, ignores colour).
        max_results: Maximum number of matches.
        haystack: BGR image of *region* to search instead of capturing.
    """
    template = load_image(needle) if not isinstance(needle, np.ndarray) else needle
    reg = clip_region(region)
    hay = capture(reg) if haystack is None else haystack
    if grayscale:
        hay = cv2.cvtColor(hay, cv2.COLOR_BGR2GRAY) if hay.ndim == 3 else hay
        template = cv2.cvtColor(template, cv2.COLOR_BGR2GRAY) if template.ndim == 3 else template
    th, tw = template.shape[:2]
    hh, hw = hay.shape[:2]
    if th > hh or tw > hw:
        return []
    if is_flat(template):
        # Correlation is undefined for a single-colour template (OpenCV
        # scores it 1.0 everywhere): compare colours instead.  Score =
        # 1 - RMS difference / 64, so 1 = identical and 0.8 allows an
        # average difference of ~13 levels per channel.
        diff = cv2.matchTemplate(hay.astype(np.float32), template.astype(np.float32), cv2.TM_SQDIFF)
        rms = np.sqrt(np.maximum(diff, 0) / template.size)
        scores = np.clip(1.0 - rms / 64.0, -1.0, 1.0)
    else:
        scores = cv2.matchTemplate(hay, template, cv2.TM_CCOEFF_NORMED)
    scores = np.nan_to_num(scores.astype(np.float32), nan=-1.0, posinf=-1.0, neginf=-1.0)
    matches: List[Match] = []
    while len(matches) < max_results:
        _min, best, _minloc, (mx, my) = cv2.minMaxLoc(scores)
        if best < confidence:
            break
        matches.append(Match(reg.left + mx, reg.top + my, tw, th, float(best)))
        # Suppress overlapping positions around this match.
        x0, x1 = max(0, mx - tw // 2), min(scores.shape[1], mx + tw // 2 + 1)
        y0, y1 = max(0, my - th // 2), min(scores.shape[0], my + th // 2 + 1)
        scores[y0:y1, x0:x1] = -1.0
    return matches


def save_template(region: RegionLike, path: Union[str, os.PathLike]) -> dict:
    """Saves *region* of the screen as a PNG template for ``find_image``."""
    reg = clip_region(region)
    out = _write_png(path, capture(reg))
    return {"path": out, "region": [reg.left, reg.top, reg.width, reg.height]}


# ── Waits ────────────────────────────────────────────────────────────────────
def _small(image: np.ndarray, max_side: int = 640) -> np.ndarray:
    height, width = image.shape[:2]
    factor = min(1.0, max_side / max(width, height))
    if factor >= 1.0:
        return image
    return cv2.resize(image, (max(1, round(width * factor)), max(1, round(height * factor))),
                      interpolation=cv2.INTER_AREA)


def _changed_fraction(a: np.ndarray, b: np.ndarray, tolerance: int = 24) -> float:
    """Share of pixels whose colour changed by more than *tolerance*."""
    if a.shape != b.shape:
        return 1.0
    diff = cv2.absdiff(a, b)
    if diff.ndim == 3:
        diff = diff.max(axis=2)
    return float(np.count_nonzero(diff > tolerance)) / diff.size


def wait_change(
    region: RegionLike = None,
    timeout: float = 10.0,
    threshold: float = 0.005,
    poll: float = 0.1,
    frames: Optional[Callable[[], np.ndarray]] = None,
) -> Optional[float]:
    """Waits until *region* changes compared to when the call started.

    Returns the seconds it took, or ``None`` on timeout.  *threshold* is the
    share of pixels that must change.  *frames* replaces the screen capture
    (for tests).
    """
    start = time.monotonic()
    with mss() as sct:
        grab = frames or (lambda: capture(region, sct))
        base = _small(grab())
        while time.monotonic() - start < timeout:
            time.sleep(poll)
            if _changed_fraction(base, _small(grab())) >= threshold:
                return time.monotonic() - start
    return None


def wait_stable(
    region: RegionLike = None,
    stable_for: float = 0.5,
    timeout: float = 10.0,
    threshold: float = 0.002,
    poll: float = 0.1,
    frames: Optional[Callable[[], np.ndarray]] = None,
) -> Optional[float]:
    """Waits until *region* stops changing for *stable_for* seconds.

    Useful after a click instead of a fixed sleep: it returns as soon as the
    app finished redrawing.  Returns the seconds it took, or ``None`` on
    timeout (e.g. an animation never stops).
    """
    start = time.monotonic()
    with mss() as sct:
        grab = frames or (lambda: capture(region, sct))
        previous = _small(grab())
        still_since = time.monotonic()
        while True:
            now = time.monotonic()
            if now - still_since >= stable_for:
                return now - start
            if now - start >= timeout:
                return None
            time.sleep(poll)
            current = _small(grab())
            if _changed_fraction(previous, current) > threshold:
                still_since = time.monotonic()
            previous = current

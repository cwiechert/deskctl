"""deskctl: control the Windows desktop from the command line.

Every call prints one JSON object on stdout, ``{"ok": true, ...}`` or
``{"ok": false, "code": "...", "error": "..."}``; messages go to stderr.

Exit codes: 0 ok, 1 error, 2 not found or timed out, 3 refused for safety,
4 stopped with F6.

Observation commands (info, windows, screenshot, find-*, read-text, ui,
wait-*...) never send input.  Before an action sends anything, deskctl
checks that it was not stopped with F6, that the window that would get the
input is not an editor or terminal (Claude's own session) and that Windows
will accept the input (not an administrator window).
"""

import argparse
import importlib.util
import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterable, List, Optional, Sequence, Tuple

from . import _sendinput as _si
from . import state
from . import windows as win
from ._version import __version__

TARGET_TTL = 120.0   # seconds a find-* result can be used with --target
MAX_WAIT = 120.0     # longest wait-* timeout
DEFAULT_WAIT = 30.0
LOG_LIMIT = 1_000_000
INVOKE_GRACE = 8.0   # seconds before ui-click reports a blocked Invoke

EXIT_OK, EXIT_ERROR, EXIT_NOT_FOUND, EXIT_REFUSED, EXIT_STOPPED = 0, 1, 2, 3, 4

_REAL_STDOUT = sys.stdout


class CliError(Exception):
    """An error reported as JSON, with its code and exit code."""

    def __init__(self, message: str, code: str = "error", exit_code: int = EXIT_ERROR, **extra):
        super().__init__(message)
        self.code = code
        self.exit_code = exit_code
        self.extra = extra


class JsonArgumentParser(argparse.ArgumentParser):
    """Reports usage errors as JSON instead of printing and exiting."""

    def error(self, message):
        raise CliError(f"{self.prog}: {message}", code="usage")


# ── Lazy imports (keep cheap commands fast) ─────────────────────────────────
def _failsafe():
    from . import failsafe

    return failsafe


def _macro():
    from . import macro

    return macro


def _actions():
    from . import actions

    return actions


def _screen():
    from . import screen

    return screen


def _ocr():
    from . import ocr

    return ocr


def _uia():
    from . import uia

    return uia


def _has_module(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


# ── Output ───────────────────────────────────────────────────────────────────
def _json_default(obj):
    np = sys.modules.get("numpy")
    if np is not None:
        if isinstance(obj, np.integer):
            return int(obj)
        if isinstance(obj, np.floating):
            return float(obj)
        if isinstance(obj, np.ndarray):
            return obj.tolist()
    if hasattr(obj, "to_dict"):
        return obj.to_dict()
    if isinstance(obj, (set, frozenset, tuple)):
        return list(obj)
    return str(obj)


def _emit(payload: dict) -> None:
    stream = _REAL_STDOUT or sys.__stdout__
    if stream is None:
        return
    stream.write(json.dumps(payload, ensure_ascii=False, default=_json_default) + "\n")
    stream.flush()


def _setup_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def _win_brief(window: Optional[win.WindowInfo]) -> Optional[dict]:
    if window is None:
        return None
    return {"hwnd": window.hwnd, "title": window.title, "exe": window.exe, "rect": list(window.rect)}


# ── Arguments ────────────────────────────────────────────────────────────────
_MSYS_PATH = re.compile(r"^/([a-zA-Z])(/.*)?$")


def _path(text: str) -> str:
    """Accepts Git Bash paths (/c/Users/...) as well as Windows paths."""
    match = _MSYS_PATH.match(text)
    if match:
        return f"{match.group(1).upper()}:{match.group(2) or '/'}"
    return os.path.expanduser(text)


def _point(text: str) -> Tuple[int, int]:
    try:
        x, y = (int(round(float(v))) for v in text.replace(" ", "").split(","))
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected X,Y, got {text!r}") from None
    return x, y


def _hsv(values: Sequence[int]) -> Tuple[int, ...]:
    if len(values) != 6:
        raise CliError("--hsv needs 6 numbers: HMIN HMAX SMIN SMAX VMIN VMAX.", code="usage")
    hmin, hmax, smin, smax, vmin, vmax = values
    if not (0 <= hmin <= 179 and 0 <= hmax <= 179):
        raise CliError("Hue goes from 0 to 179 (OpenCV scale).", code="usage")
    if not all(0 <= v <= 255 for v in (smin, smax, vmin, vmax)):
        raise CliError("Saturation and value go from 0 to 255.", code="usage")
    return tuple(values)


def _mods(text: str) -> List[str]:
    return [m.strip() for m in (text or "").split(",") if m.strip()]


def _text_arg(args, name: str = "text") -> str:
    value = getattr(args, name, None)
    if getattr(args, "stdin", False):
        if value is not None:
            raise CliError("Give the text as an argument or with --stdin, not both.", code="usage")
        data = sys.stdin.buffer.read().decode("utf-8-sig")
        if not args.keep_newline:
            if data.endswith("\r\n"):
                data = data[:-2]
            elif data.endswith("\n"):
                data = data[:-1]
        return data
    if value is None:
        raise CliError(f"Missing {name} (give it as an argument or with --stdin).", code="usage")
    return value


# ── Safety: STOP file, guardian, failsafe, protected windows ────────────────
def _stop_info() -> Optional[dict]:
    path = state.stop_file()
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"time": None, "by": "unknown"}


def _check_stop() -> None:
    info = _stop_info()
    if info is not None:
        when = f" at {info['time']}" if info.get("time") else ""
        raise CliError(
            f"deskctl is stopped: the person pressed F6{when}. Ask them whether to "
            "continue; only if they say so, run `deskctl resume`.",
            code="stopped",
            exit_code=EXIT_STOPPED,
        )


def _guardian_alive() -> bool:
    try:
        return time.time() - state.guardian_pid_file().stat().st_mtime < 5
    except OSError:
        return False


def _start_guardian() -> bool:
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    command = [str(pythonw if pythonw.exists() else exe), "-m", "deskctl.guardian"]
    env = dict(os.environ)
    package_root = str(Path(__file__).resolve().parent.parent)
    env["PYTHONPATH"] = package_root + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    detached = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    # Leave the caller's job object when allowed, so the guardian outlives
    # the shell command that started it.
    for flags in (detached | 0x01000000, detached):  # CREATE_BREAKAWAY_FROM_JOB
        try:
            subprocess.Popen(
                command,
                creationflags=flags,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                cwd=str(state.home()),
                env=env,
            )
            return True
        except OSError:
            continue
    return False


def _ensure_guardian() -> None:
    if not _guardian_alive():
        _start_guardian()


def _arm(args) -> None:
    """Right before sending input: guardian up and F6 armed in this process."""
    state.touch_activity()
    _ensure_guardian()

    def on_trigger():
        from .guardian import write_stop

        write_stop("deskctl")
        _emit({
            "ok": False,
            "code": "stopped",
            "error": "Stopped: the person pressed F6. Ask them whether to continue; "
                     "only if they say so, run `deskctl resume`.",
        })
        _log_action(args, ok=False, code="stopped")

    _failsafe().enable_failsafe(on_trigger=on_trigger, exit_code=EXIT_STOPPED)


def _refuse_if_unsafe(window: Optional[win.WindowInfo], allow_protected: bool, what: str) -> None:
    if window is None:
        return
    if window.input_blocked:
        raise CliError(
            f"{what} ({window.title!r}, {window.exe}) runs as administrator and Windows "
            "blocks input from deskctl to it. Ask the person to do this step, or to run "
            "the terminal as administrator.",
            code="elevated",
            exit_code=EXIT_REFUSED,
        )
    if window.protected and not allow_protected:
        raise CliError(
            f"{what} is {window.exe} ({window.title!r}). deskctl does not send input to "
            "editors and terminals, so it cannot type into Claude's own session. Bring the "
            "target app to the front (--window or deskctl focus); use --allow-protected only "
            "if the person explicitly asked to control that window.",
            code="protected",
            exit_code=EXIT_REFUSED,
        )


def _guard_window(args) -> Optional[win.WindowInfo]:
    """STOP check, then find, check and focus --window (if given)."""
    _check_stop()
    spec = getattr(args, "window", None)
    if not spec:
        return None
    target = win.find_window(spec)
    _refuse_if_unsafe(target, args.allow_protected, "The target window")
    if not args.dry_run:
        if not win.focus_window(target):
            raise CliError(
                f"Could not bring {target.title!r} to the front (Windows refused the switch). "
                "Ask the person to click on it, then retry.",
                code="focus_failed",
            )
        target = win.window_info(target.hwnd)  # fresh rect (it may have been minimized)
    return target


def _check_on_screen(x: int, y: int) -> None:
    left, top, width, height = _screen().virtual_screen().as_tuple()
    if not (left <= x < left + width and top <= y < top + height):
        raise CliError(
            f"Point ({x}, {y}) is outside the screen ({left}, {top}, {width}x{height}).",
            code="off_screen",
        )


def _guard_points(args, target: Optional[win.WindowInfo], points: Iterable[Tuple[int, int]],
                  inside: bool = True) -> None:
    """Each point is on screen, over a safe window and (with --window and
    *inside*) over the target window or another window of its process."""
    for x, y in points:
        _check_on_screen(x, y)
        if args.dry_run and target is not None and target.contains(x, y):
            under = target  # a real run focuses the target first, so it will be on top
        else:
            under = win.window_at(x, y)
        if target is not None and inside:
            if not (under is not None and (under.hwnd == target.hwnd or under.pid == target.pid)):
                over = f": it is over {under.title!r} ({under.exe})" if under is not None else ""
                raise CliError(
                    f"Point ({x}, {y}) is not on {target.title!r}{over}. Take a new screenshot.",
                    code="outside_window",
                    exit_code=EXIT_REFUSED,
                )
        _refuse_if_unsafe(under, args.allow_protected, f"The window under ({x}, {y})")


def _guard_keyboard(args, target: Optional[win.WindowInfo]) -> None:
    """The window that will receive the keys is safe."""
    receiver = target if (args.dry_run and target is not None) else win.foreground_window()
    _refuse_if_unsafe(receiver, args.allow_protected, "The window in front (it would receive the keys)")


def _dry(result: dict, target: Optional[win.WindowInfo]) -> dict:
    result["dry_run"] = True
    if target is not None:
        result["window"] = _win_brief(target)
    return result


def _finish(args, result: dict, target: Optional[win.WindowInfo] = None) -> dict:
    if target is not None:
        result["window"] = _win_brief(target)
    if getattr(args, "shot", False):
        screen = _screen()
        screen.wait_stable(None, stable_for=0.3, timeout=max(0.0, args.settle))
        result["shot"] = screen.screenshot()
    return result


@contextmanager
def _watchdog(seconds: float, payload: dict):
    """If the block has not finished after *seconds*, report *payload* and exit."""
    done = threading.Event()

    def watch():
        if not done.wait(seconds):
            _emit(payload)
            os._exit(EXIT_OK)

    threading.Thread(target=watch, daemon=True).start()
    try:
        yield
    finally:
        done.set()


# ── Action log ───────────────────────────────────────────────────────────────
_UNLOGGED = {"func", "kind", "text", "value", "stdin", "keep_newline"}


def _log_action(args, ok: bool, code: Optional[str] = None) -> None:
    entry = {
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "command": args.command,
        "args": {k: v for k, v in vars(args).items() if k not in _UNLOGGED and v not in (None, False, [], "")},
        "ok": ok,
    }
    if code:
        entry["code"] = code
    path = state.log_file()
    try:
        if path.exists() and path.stat().st_size > LOG_LIMIT:
            path.replace(path.with_name(path.name + ".1"))
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False, default=_json_default) + "\n")
    except OSError:
        pass


# ── Regions and targets ──────────────────────────────────────────────────────
def _region(args, target: Optional[win.WindowInfo] = None):
    """The region chosen with --region / --monitor / --window (or the desktop)."""
    screen = _screen()
    if getattr(args, "region", None):
        return screen.clip_region(tuple(args.region))
    if getattr(args, "monitor", None):
        found = screen.monitors()
        if not 1 <= args.monitor <= len(found):
            raise CliError(f"There are {len(found)} monitor(s).", code="not_found", exit_code=EXIT_NOT_FOUND)
        return screen.clip_region(tuple(found[args.monitor - 1]["rect"]))
    spec = getattr(args, "window", None)
    if target is not None or spec:
        window = target or win.find_window(spec)
        if window.minimized:
            raise CliError(f"{window.title!r} is minimized: run deskctl focus first.", code="minimized")
        return screen.clip_region(window.rect)
    return screen.clip_region(None)


def _region_list(region) -> List[int]:
    return [region.left, region.top, region.width, region.height]


def _cover_warning(args) -> Optional[str]:
    """Warns when the --window of an observation is covered by another window."""
    spec = getattr(args, "window", None)
    if not spec or getattr(args, "region", None) or getattr(args, "monitor", None):
        return None
    window = win.find_window(spec)
    left, top, width, height = window.rect
    under = win.window_at(left + width // 2, top + height // 2)
    if under is None or (under.hwnd != window.hwnd and under.pid != window.pid):
        return "Another window covers it, so the capture shows what is in front. Run deskctl focus first."
    return None


def _save_targets(source: str, items: List[dict]) -> None:
    data = {"created": time.time(), "source": source, "targets": items}
    try:
        state.targets_file().write_text(
            json.dumps(data, ensure_ascii=False, default=_json_default), encoding="utf-8"
        )
    except OSError:
        pass


def _target(number: int) -> dict:
    try:
        data = json.loads(state.targets_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise CliError(
            "There are no saved targets: run find-color, find-image, find-text or ui first.",
            code="no_targets",
            exit_code=EXIT_NOT_FOUND,
        ) from None
    age = time.time() - float(data.get("created", 0))
    if age > TARGET_TTL:
        raise CliError(
            f"The saved targets are {age:.0f} s old (limit {TARGET_TTL:.0f} s): search again.",
            code="expired_targets",
            exit_code=EXIT_NOT_FOUND,
        )
    for item in data.get("targets", []):
        if item.get("id") == number:
            return item
    raise CliError(
        f"There is no target {number}: the last {data.get('source')} found {len(data.get('targets', []))}.",
        code="not_found",
        exit_code=EXIT_NOT_FOUND,
    )


def _annotate(args, region, items: List[dict]) -> Optional[dict]:
    if not getattr(args, "annotate", False):
        return None
    boxes = [{"id": item["id"], "box": item["box"]} for item in items]
    return _screen().screenshot(region, boxes=boxes, cursor=False)


def _numbered(items: Iterable[dict]) -> List[dict]:
    return [{"id": i, **item} for i, item in enumerate(items, 1)]


# ── Observation commands ─────────────────────────────────────────────────────
def cmd_info(args) -> dict:
    screen = _screen()
    foreground = win.foreground_window()
    result = {
        "version": __version__,
        "python": sys.executable,
        "home": str(state.home()),
        "screen": list(screen.virtual_screen().as_tuple()),
        "monitors": screen.monitors(),
        "cursor": list(_si.cursor_position()),
        "foreground": _win_brief(foreground),
        "foreground_protected": bool(foreground and foreground.protected),
        "integrity": win.integrity_name(win.self_integrity()),
        "stopped": _stop_info(),
        "guardian": _guardian_alive(),
        "ocr": _has_module("winrt.windows.media.ocr"),
        "uia": _has_module("uiautomation"),
    }
    if result["ocr"]:
        try:
            result["ocr_languages"] = _ocr().available_languages()
        except Exception as exc:  # the packages exist but do not load
            result["ocr"] = False
            result["ocr_error"] = str(exc)
    return result


def cmd_windows(args) -> dict:
    found = win.find_windows(args.title, args.exe, args.all)
    return {"count": len(found), "windows": [w.to_dict() for w in found]}


def _new_file(text: str, overwrite: bool) -> str:
    """Output path for a file deskctl writes; existing files need --overwrite."""
    path = _path(text)
    if os.path.exists(path) and not overwrite:
        raise CliError(f"{path} already exists: choose another name or pass --overwrite.",
                       code="file_exists")
    return path


def cmd_screenshot(args) -> dict:
    region = _region(args)
    result = _screen().screenshot(
        region,
        path=_new_file(args.out, args.overwrite) if args.out else None,
        max_side=args.max_side,
        scale=args.scale,
        grid=args.grid,
        cursor=not args.no_cursor,
        marks=args.mark or (),
    )
    warning = _cover_warning(args)
    if warning:
        result["warning"] = warning
    return result


def cmd_pixel(args) -> dict:
    result = _screen().pixel_color(args.x, args.y)
    result["window"] = _win_brief(win.window_at(args.x, args.y))
    return result


def cmd_color(args) -> dict:
    return _screen().color_stats(_region(args), k=args.k)


def _detect_color(region, hsv, merge: int, min_area: float) -> List[dict]:
    screen = _screen()
    found = screen.find_color(screen.HSVRange(*hsv), region, min_area=min_area, merge=merge)
    return [{"box": list(d["box"]), "center": list(d["center"]), "area": round(d["area"], 1)} for d in found]


def cmd_find_color(args) -> dict:
    region = _region(args)
    found = _detect_color(region, _hsv(args.hsv), args.merge, args.min_area)
    items = _numbered(found[: args.max])
    _save_targets("find-color", items)
    result = {"region": _region_list(region), "count": len(found), "matches": items}
    shot = _annotate(args, region, items)
    if shot:
        result["annotated"] = shot
    return result


def cmd_find_image(args) -> dict:
    screen = _screen()
    region = _region(args)
    needle = screen.load_image(_path(args.image))
    limit = 100 if args.all else args.max
    matches = screen.find_image(needle, region, confidence=args.confidence,
                                grayscale=args.grayscale, max_results=limit)
    items = _numbered(m.to_dict() for m in matches)
    _save_targets("find-image", items)
    result = {"region": _region_list(region), "count": len(items), "matches": items}
    if screen.is_flat(needle):
        result["hint"] = "The template is a single colour; find-color usually works better for it."
    shot = _annotate(args, region, items)
    if shot:
        result["annotated"] = shot
    return result


def cmd_find_text(args) -> dict:
    region = _region(args)
    matches = _ocr().find_text(args.text, region, lang=args.lang, exact=args.exact)
    items = _numbered(matches)
    _save_targets("find-text", items)
    result = {"region": _region_list(region), "count": len(items), "matches": items}
    warning = _cover_warning(args)
    if warning:
        result["warning"] = warning
    shot = _annotate(args, region, items)
    if shot:
        result["annotated"] = shot
    return result


def cmd_read_text(args) -> dict:
    data = _ocr().read_text(_region(args), lang=args.lang)
    lines = data["lines"] if args.words else [{"text": l["text"], "box": l["box"]} for l in data["lines"]]
    result = {"region": data["region"], "lang": data["lang"], "text": data["text"], "lines": lines}
    warning = _cover_warning(args)
    if warning:
        result["warning"] = warning
    return result


def cmd_ui(args) -> dict:
    found = _uia().list_elements(
        args.window,
        name=args.name,
        type=args.type,
        automation_id=args.automation_id,
        exact=args.exact,
        all_types=args.all_types,
        include_offscreen=args.offscreen,
        depth=args.depth,
        max_items=args.max,
        timeout=args.timeout,
    )
    items = [e.to_dict() for e in found["elements"]]
    _save_targets("ui", [
        {"id": e["id"], "box": e["box"], "center": e["center"], "label": f"{e['type']}: {e['name']}"}
        for e in items
    ])
    result = {
        "window": _win_brief(found["window"]),
        "count": len(items),
        "truncated": found["truncated"],
        "elements": items,
    }
    if not items and found["scanned"] < 30:
        result["hint"] = ("This window exposes little UI Automation information; "
                          "use find-text (OCR) or a screenshot instead.")
    if args.annotate:
        region = _screen().clip_region(found["window"].rect)
        result["annotated"] = _screen().screenshot(
            region, boxes=[{"id": e["id"], "box": e["box"]} for e in items], cursor=False
        )
    return result


def cmd_save_template(args) -> dict:
    if not (args.region or args.window or args.monitor):
        raise CliError("Give the area to save with --region (or --window).", code="usage")
    return _screen().save_template(_region(args), _new_file(args.out, args.overwrite))


def _wait(args, probe, what: str) -> dict:
    timeout = min(max(args.timeout, 0.0), MAX_WAIT)
    start = time.monotonic()
    while True:
        found = probe()
        if (found is not None) != args.gone:
            result = {"waited": round(time.monotonic() - start, 2)}
            if args.gone:
                result["gone"] = True
            else:
                result["match"] = found
            return result
        if time.monotonic() - start >= timeout:
            raise CliError(
                f"Timed out after {timeout:g} s waiting for the {what} to "
                f"{'disappear' if args.gone else 'appear'}.",
                code="timeout",
                exit_code=EXIT_NOT_FOUND,
            )
        time.sleep(max(args.poll, 0.05))


def cmd_wait_image(args) -> dict:
    screen = _screen()
    region = _region(args)
    needle = screen.load_image(_path(args.image))

    def probe():
        found = screen.find_image(needle, region, confidence=args.confidence)
        return found[0].to_dict() if found else None

    return _wait(args, probe, "image")


def cmd_wait_color(args) -> dict:
    region = _region(args)
    hsv = _hsv(args.hsv)

    def probe():
        found = _detect_color(region, hsv, args.merge, args.min_area)
        return found[0] if found else None

    return _wait(args, probe, "colour")


def cmd_wait_text(args) -> dict:
    ocr = _ocr()
    region = _region(args)

    def probe():
        found = ocr.find_text(args.text, region, lang=args.lang, exact=args.exact)
        return found[0] if found else None

    return _wait(args, probe, f"text {args.text!r}")


def cmd_wait_window(args) -> dict:
    def probe():
        try:
            return _win_brief(win.find_window(args.spec))
        except win.WindowNotFoundError:
            return None

    return _wait(args, probe, f"window {args.spec!r}")


def cmd_wait_change(args) -> dict:
    timeout = min(max(args.timeout, 0.0), MAX_WAIT)
    took = _screen().wait_change(_region(args), timeout=timeout, threshold=args.threshold, poll=args.poll)
    if took is None:
        raise CliError(f"The screen did not change in {timeout:g} s.", code="timeout", exit_code=EXIT_NOT_FOUND)
    return {"waited": round(took, 2)}


def cmd_wait_stable(args) -> dict:
    timeout = min(max(args.timeout, 0.0), MAX_WAIT)
    took = _screen().wait_stable(_region(args), stable_for=args.stable_for, timeout=timeout,
                                 threshold=args.threshold, poll=args.poll)
    if took is None:
        raise CliError(f"The screen kept changing for {timeout:g} s.", code="timeout", exit_code=EXIT_NOT_FOUND)
    return {"waited": round(took, 2)}


def cmd_print_macro(args) -> dict:
    recorder = _macro().Recorder(record=False, filename=_path(args.csv))
    events = recorder.events
    start = events[0].timestamp if events else 0.0
    items = []
    for ev in events:
        item = {"at": round(ev.timestamp - start, 3), "type": ev.event_type}
        if ev.event_type == "key":
            item["key"] = ev.key
            if ev.duration:
                item["held"] = round(ev.duration, 3)
        else:
            item.update({"x": ev.x, "y": ev.y, "button": ev.button or "left"})
        items.append(item)
    return {"file": _path(args.csv), "count": len(items), "events": items}


# ── Action commands ──────────────────────────────────────────────────────────
def _move(x: int, y: int, speed: str) -> None:
    if speed == "instant":
        _actions().move_to(x, y, duration=0)
        time.sleep(0.04)
    else:
        _actions().move_to(x, y, duration=0.15)


def _do_click(args, x: int, y: int) -> None:
    clicks = 2 if args.double else args.clicks
    if args.speed == "instant":
        _move(x, y, "instant")
    _actions().click(
        x, y,
        button=args.button,
        clicks=clicks,
        modifiers=_mods(args.mods),
        duration=0 if args.speed == "instant" else 0.15,
    )


def _validate_mouse(args) -> None:
    if args.clicks < 1:
        raise CliError("--clicks must be at least 1.", code="usage")
    for mod in _mods(args.mods):
        try:
            name = _si.canonical_key(mod)
        except ValueError:
            name = None
        if name not in _si.MODIFIER_KEYS:
            raise CliError(f"{mod!r} is not a modifier key (use ctrl, shift, alt or win).", code="usage")


def cmd_click(args) -> dict:
    if args.target is not None:
        if args.x is not None:
            raise CliError("Give X Y or --target, not both.", code="usage")
        item = _target(args.target)
        x, y = item["center"]
    elif args.x is None or args.y is None:
        raise CliError("Give X Y or --target N.", code="usage")
    else:
        x, y = args.x, args.y
    _validate_mouse(args)
    target = _guard_window(args)
    _guard_points(args, target, [(x, y)])
    result = {"point": [x, y], "button": args.button, "clicks": 2 if args.double else args.clicks}
    if args.dry_run:
        return _dry(result, target)
    _arm(args)
    _do_click(args, x, y)
    return _finish(args, result, target)


def cmd_move(args) -> dict:
    target = _guard_window(args)
    _guard_points(args, target, [(args.x, args.y)])
    result = {"point": [args.x, args.y]}
    if args.dry_run:
        return _dry(result, target)
    _arm(args)
    _move(args.x, args.y, args.speed)
    return _finish(args, result, target)


def cmd_drag(args) -> dict:
    start, end = (args.x1, args.y1), (args.x2, args.y2)
    via = args.via or []
    _validate_mouse(args)
    target = _guard_window(args)
    _guard_points(args, target, [start])
    _guard_points(args, target, [*via, end], inside=False)  # may drop on another window
    result = {"from": list(start), "to": list(end), "via": [list(p) for p in via], "button": args.button}
    if args.dry_run:
        return _dry(result, target)
    _arm(args)
    _actions().drag(start, end, via=via, button=args.button, duration=args.duration, modifiers=_mods(args.mods))
    return _finish(args, result, target)


def cmd_scroll(args) -> dict:
    if args.amount < 1:
        raise CliError("The amount must be at least 1.", code="usage")
    target = _guard_window(args)
    if args.at:
        x, y = args.at
    elif target is not None:
        left, top, width, height = target.rect
        x, y = left + width // 2, top + height // 2
    else:
        x, y = _si.cursor_position()
    _guard_points(args, target, [(x, y)])
    sign = 1 if args.direction in ("up", "right") else -1
    horizontal = args.direction in ("left", "right")
    result = {"direction": args.direction, "amount": args.amount, "point": [x, y]}
    if args.dry_run:
        return _dry(result, target)
    _arm(args)
    _actions().scroll(sign * args.amount, x, y, horizontal=horizontal)
    return _finish(args, result, target)


def cmd_key(args) -> dict:
    actions = _actions()
    combos = [actions.parse_combo(c) for c in args.combos]
    if args.times < 1:
        raise CliError("--times must be at least 1.", code="usage")
    target = _guard_window(args)
    # Win+ shortcuts go to Windows itself, not to the window in front.
    if not all(combo[0] in ("win", "win_r") for combo in combos):
        _guard_keyboard(args, target)
    result = {"keys": ["+".join(c) for c in combos], "times": args.times}
    if args.hold is not None:
        result["held"] = args.hold
    if args.dry_run:
        return _dry(result, target)
    _arm(args)
    for i, combo in enumerate(combos):
        actions.hotkey(combo, times=args.times, hold_time=args.hold, hold_down=args.hold is not None)
        if i < len(combos) - 1:
            time.sleep(args.interval)
    return _finish(args, result, target)


def cmd_type(args) -> dict:
    text = _text_arg(args)
    target = _guard_window(args)
    _guard_keyboard(args, target)
    result = {"characters": len(text)}
    if args.dry_run:
        return _dry(result, target)
    _arm(args)
    _actions().type_text(text, interval=args.interval)
    return _finish(args, result, target)


def cmd_paste(args) -> dict:
    text = _text_arg(args)
    target = _guard_window(args)
    _guard_keyboard(args, target)
    result = {"characters": len(text), "clipboard_restored": not args.no_restore}
    if args.dry_run:
        return _dry(result, target)
    _arm(args)
    _actions().paste_text(text, restore=not args.no_restore)
    return _finish(args, result, target)


def cmd_clipboard_get(args) -> dict:
    text = _actions().get_clipboard()
    limit = 100_000
    return {"text": text[:limit], "characters": len(text), "truncated": len(text) > limit}


def cmd_clipboard_set(args) -> dict:
    text = _text_arg(args)
    _check_stop()
    _actions().set_clipboard(text)
    return {"characters": len(text)}


def cmd_focus(args) -> dict:
    _check_stop()
    target = win.find_window(args.spec)
    if args.dry_run:
        return _dry({}, target)
    if not win.focus_window(target):
        raise CliError(
            f"Could not bring {target.title!r} to the front (Windows refused the switch). "
            "Ask the person to click on it.",
            code="focus_failed",
        )
    return {"window": win.window_info(target.hwnd).to_dict()}


def cmd_window(args) -> dict:
    _check_stop()
    target = win.find_window(args.spec)
    if args.action == "close":
        _refuse_if_unsafe(target, args.allow_protected, "The window to close")
    if args.action == "move" and not args.to:
        raise CliError("window move needs --to LEFT TOP (and optionally --size WIDTH HEIGHT).", code="usage")
    result = {"action": args.action, "window": _win_brief(target)}
    if args.dry_run:
        result["dry_run"] = True
        return result
    if args.action == "minimize":
        win.minimize_window(target)
    elif args.action == "maximize":
        win.maximize_window(target)
    elif args.action == "restore":
        win.restore_window(target)
    elif args.action == "close":
        win.close_window(target)
    else:
        width, height = args.size if args.size else (None, None)
        win.move_window(target, args.to[0], args.to[1], width, height)
    time.sleep(0.2)
    if args.action != "close":
        try:
            result["window"] = _win_brief(win.window_info(target.hwnd))
        except win.WindowNotFoundError:
            pass
    return result


def cmd_click_text(args) -> dict:
    _validate_mouse(args)
    target = _guard_window(args)
    region = _region(args, target)
    items = _numbered(_ocr().find_text(args.text, region, lang=args.lang, exact=args.exact))
    _save_targets("click-text", items)
    if not items:
        raise CliError(
            f"The text {args.text!r} is not on screen (OCR). Check with read-text, or narrow --region.",
            code="not_found",
            exit_code=EXIT_NOT_FOUND,
        )
    if args.nth is not None:
        if not 1 <= args.nth <= len(items):
            raise CliError(f"There are {len(items)} matches; --nth {args.nth} is out of range.",
                           code="not_found", exit_code=EXIT_NOT_FOUND, matches=items)
        chosen = items[args.nth - 1]
    elif len(items) > 1:
        raise CliError(
            f"{len(items)} matches for {args.text!r}: choose one with --nth N (or click --target N).",
            code="ambiguous",
            exit_code=EXIT_NOT_FOUND,
            matches=items,
        )
    else:
        chosen = items[0]
    x, y = chosen["center"]
    _guard_points(args, target, [(x, y)])
    result = {"match": chosen, "point": [x, y], "button": args.button}
    if args.dry_run:
        return _dry(result, target)
    _arm(args)
    _do_click(args, x, y)
    return _finish(args, result, target)


def _find_element(args, target: Optional[win.WindowInfo]):
    uia = _uia()
    if not (args.name or args.type or args.automation_id):
        raise CliError("Give --name, --type or --automation-id.", code="usage")
    try:
        return uia.find_element(
            target if target is not None else None,
            name=args.name,
            type=args.type,
            automation_id=args.automation_id,
            nth=args.nth,
            exact=args.exact,
        )
    except uia.AmbiguousElementError as exc:
        candidates = [e.to_dict() for e in exc.candidates[:30]]
        _save_targets("ui", [
            {"id": c["id"], "box": c["box"], "center": c["center"], "label": f"{c['type']}: {c['name']}"}
            for c in candidates
        ])
        raise CliError(
            f"{len(exc.candidates)} elements match: choose one with --nth N (or click --target N).",
            code="ambiguous",
            exit_code=EXIT_NOT_FOUND,
            candidates=candidates,
        ) from None
    except uia.ElementNotFoundError as exc:
        raise CliError(f"{exc} List the elements with deskctl ui.", code="not_found",
                       exit_code=EXIT_NOT_FOUND) from None


def cmd_ui_click(args) -> dict:
    target = _guard_window(args)
    owner = target or win.foreground_window()
    _refuse_if_unsafe(owner, args.allow_protected, "The window of the element")
    element = _find_element(args, owner)
    uses_mouse = args.mouse or not any(p in element.patterns for p in ("invoke", "toggle", "select", "expand"))
    if uses_mouse:
        _guard_points(args, owner, [tuple(element.center)])
    result = {"element": element.to_dict()}
    if args.dry_run:
        return _dry(result, target)
    _arm(args)
    blocked = dict(result, ok=True, command=args.command, method="invoke",
                   note=f"The app had not returned after {INVOKE_GRACE:g} s; the action probably "
                        "opened a dialog. Take a screenshot.")
    with _watchdog(INVOKE_GRACE, blocked):
        result["method"] = _uia().invoke(element, mouse=uses_mouse)
    return _finish(args, result, target)


def cmd_ui_set(args) -> dict:
    value = _text_arg(args, "value")
    target = _guard_window(args)
    owner = target or win.foreground_window()
    _refuse_if_unsafe(owner, args.allow_protected, "The window of the element")
    element = _find_element(args, owner)
    _guard_keyboard(args, owner)  # the fallback types into it
    result = {"element": element.to_dict(), "characters": len(value)}
    if args.dry_run:
        return _dry(result, target)
    _arm(args)
    result["method"] = _uia().set_value(element, value)
    return _finish(args, result, target)


def _wait_for_shift(timeout: float, count: int) -> List[Tuple[int, int]]:
    from pynput import keyboard

    points: List[Tuple[int, int]] = []
    done = threading.Event()

    def on_press(key):
        if key in (keyboard.Key.shift, keyboard.Key.shift_r):
            points.append(tuple(_si.cursor_position()))
            print(f"Point {len(points)}: {points[-1]}", file=sys.stderr)
            if len(points) >= count:
                done.set()
                return False
        return None

    listener = keyboard.Listener(on_press=on_press, win32_event_filter=_failsafe().ignore_injected)
    listener.start()
    try:
        if not done.wait(timeout):
            raise CliError(f"Nobody pressed Shift within {timeout:g} s.", code="timeout",
                           exit_code=EXIT_NOT_FOUND)
    finally:
        listener.stop()
    return points


def cmd_pick_point(args) -> dict:
    print("Point the mouse at the spot and press Shift.", file=sys.stderr)
    (x, y), = _wait_for_shift(args.timeout, 1)
    result = {"x": x, "y": y, "window": _win_brief(win.window_at(x, y))}
    result["color"] = _screen().pixel_color(x, y)
    return result


def cmd_pick_region(args) -> dict:
    print("Point at one corner and press Shift, then at the opposite corner and press Shift.",
          file=sys.stderr)
    (x1, y1), (x2, y2) = _wait_for_shift(args.timeout, 2)
    left, top = min(x1, x2), min(y1, y2)
    width, height = abs(x1 - x2), abs(y1 - y2)
    if width == 0 or height == 0:
        raise CliError("The two corners must differ in X and in Y.", code="invalid")
    return {"region": [left, top, width, height]}


def cmd_tune_color(args) -> dict:
    screen = _screen()
    if args.region:
        region = _region(args)
    else:
        cx, cy = _si.cursor_position()
        region = screen.clip_region((cx - 200, cy - 150, 400, 300))
    start = screen.HSVRange(*_hsv(args.hsv)) if args.hsv else None
    print("Adjust the sliders until only the objects are visible, then press q in the "
          f"{screen.PREVIEW_WINDOW!r} window.", file=sys.stderr)
    reg, hsv, merge = screen.tune_color(region, start, args.merge)
    return {
        "region": list(reg.as_tuple()),
        "hsv": [hsv.hue_min, hsv.hue_max, hsv.sat_min, hsv.sat_max, hsv.val_min, hsv.val_max],
        "merge": merge,
    }


def cmd_record(args) -> dict:
    path = _path(args.csv)
    recorder = _macro().Recorder(record=True, filename=path)
    print("Recording: do the task, then press Esc to stop.", file=sys.stderr)
    recorder.record_and_save(record_keys=args.keys)
    return {"file": os.path.abspath(path), "events": len(recorder.events)}


def cmd_replay(args) -> dict:
    path = _path(args.csv)
    recorder = _macro().Recorder(record=False, filename=path)
    if not recorder.events:
        raise CliError("The recording has no events.", code="invalid")
    if args.iterations < 1:
        raise CliError("--iterations must be at least 1.", code="usage")
    points = sorted({(ev.x, ev.y) for ev in recorder.events if ev.event_type == "click"})
    has_keys = any(ev.event_type == "key" for ev in recorder.events)
    target = _guard_window(args)
    _guard_points(args, target, points)
    if has_keys:
        _guard_keyboard(args, target)
    result = {"file": os.path.abspath(path), "events": len(recorder.events), "iterations": args.iterations}
    if args.dry_run:
        return _dry(result, target)
    _arm(args)
    recorder.reproduce(iterations=args.iterations, verbose=False)
    return _finish(args, result, target)


def cmd_resume(args) -> dict:
    path = state.stop_file()
    was = path.exists()
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    return {"resumed": was}


def cmd_guardian(args) -> dict:
    if args.stop:
        state.guardian_quit_file().touch()
        return {"guardian": "stopping"}
    if args.status:
        return {"guardian": _guardian_alive()}
    state.touch_activity()
    started = False
    if not _guardian_alive():
        started = _start_guardian()
        deadline = time.monotonic() + 5
        while not _guardian_alive() and time.monotonic() < deadline:
            time.sleep(0.1)
    return {"guardian": _guardian_alive(), "started": started}


# ── Parser ───────────────────────────────────────────────────────────────────
WINDOW_HELP = ("window: part of its title (case and accents ignored), exe:NAME.exe, "
               "pid:N or hwnd:N")


def _region_args(parser, window: bool = True) -> None:
    group = parser.add_argument_group("area")
    group.add_argument("--region", nargs=4, type=int, metavar=("LEFT", "TOP", "WIDTH", "HEIGHT"),
                       help="area of the screen, in pixels")
    if window:
        group.add_argument("--window", metavar="WINDOW", help=f"the area of a {WINDOW_HELP}")
    group.add_argument("--monitor", type=int, metavar="N", help="a whole monitor (1 = first)")


def build_parser() -> JsonArgumentParser:
    parser = JsonArgumentParser(
        prog="deskctl",
        description="Control the Windows desktop: see, find, click and type. Prints JSON.",
    )
    parser.add_argument("--version", action="store_true", help="print the version and exit")
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    # Shared option groups.
    act = JsonArgumentParser(add_help=False)
    act.add_argument("--window", metavar="WINDOW",
                     help=f"focus this {WINDOW_HELP}, and check the action lands on it")
    act.add_argument("--allow-protected", action="store_true",
                     help="allow input to editors and terminals (only if the person asked)")
    act.add_argument("--dry-run", action="store_true", help="check everything but send nothing")
    act.add_argument("--shot", action="store_true",
                     help="after acting, wait for the screen to settle and take a screenshot")
    act.add_argument("--settle", type=float, default=2.0, metavar="S",
                     help="longest wait for the screen to settle with --shot (default 2)")

    mouse = JsonArgumentParser(add_help=False)
    mouse.add_argument("--button", choices=("left", "right", "middle"), default="left")
    mouse.add_argument("--double", action="store_true", help="double click")
    mouse.add_argument("--clicks", type=int, default=1, help="number of clicks")
    mouse.add_argument("--mods", default="", metavar="KEYS",
                       help="keys held while clicking, e.g. ctrl or ctrl,shift")
    mouse.add_argument("--speed", choices=("fast", "instant"), default="fast",
                       help="fast: 0.15 s straight move (hover effects work); instant: jump")

    text = JsonArgumentParser(add_help=False)
    text.add_argument("--stdin", action="store_true", help="read the text from stdin (UTF-8)")
    text.add_argument("--keep-newline", action="store_true",
                      help="with --stdin, keep the final newline")

    annotate = JsonArgumentParser(add_help=False)
    annotate.add_argument("--annotate", action="store_true",
                          help="also save a screenshot with the matches numbered")

    waiting = JsonArgumentParser(add_help=False)
    waiting.add_argument("--timeout", type=float, default=DEFAULT_WAIT, metavar="S",
                         help=f"seconds to wait (default {DEFAULT_WAIT:g}, at most {MAX_WAIT:g})")
    waiting.add_argument("--gone", action="store_true", help="wait until it disappears instead")

    def add(name, func, kind, help_text, parents=()):
        p = sub.add_parser(name, help=help_text, description=help_text, parents=list(parents))
        p.set_defaults(func=func, kind=kind)
        return p

    # Observation.
    add("info", cmd_info, "observe", "version, screens, cursor, window in front, F6 state")

    p = add("windows", cmd_windows, "observe", "list the open windows (front to back)")
    p.add_argument("--title", help="only titles containing this")
    p.add_argument("--exe", help="only this program, e.g. notepad.exe")
    p.add_argument("--all", action="store_true", help="include hidden and tool windows")

    p = add("screenshot", cmd_screenshot, "observe", "save a screenshot (PNG) and print its path")
    _region_args(p)
    p.add_argument("--grid", type=int, metavar="PX", help="draw a labelled grid every PX screen pixels")
    p.add_argument("--scale", type=float, help="zoom factor (e.g. 2 for a small region)")
    p.add_argument("--max-side", type=int, default=1280, help="longest side of the image (default 1280)")
    p.add_argument("--mark", type=_point, action="append", metavar="X,Y",
                   help="draw a crosshair at this screen point (repeatable)")
    p.add_argument("--no-cursor", action="store_true", help="do not draw the cursor")
    p.add_argument("--out", help="save to this file instead of the shots folder")
    p.add_argument("--overwrite", action="store_true", help="replace --out if it exists")

    p = add("pixel", cmd_pixel, "observe", "colour of one screen pixel (RGB, HSV, suggested range)")
    p.add_argument("x", type=int)
    p.add_argument("y", type=int)

    p = add("color", cmd_color, "observe", "dominant colours of an area")
    _region_args(p)
    p.add_argument("--k", type=int, default=3, help="number of colours (default 3)")

    p = add("find-color", cmd_find_color, "observe", "find objects of a colour (HSV range)",
            [annotate])
    _region_args(p)
    p.add_argument("--hsv", nargs=6, type=int, required=True,
                   metavar=("HMIN", "HMAX", "SMIN", "SMAX", "VMIN", "VMAX"),
                   help="OpenCV HSV range; HMIN > HMAX wraps around red")
    p.add_argument("--merge", type=int, default=0, metavar="PX", help="merge blobs closer than PX")
    p.add_argument("--min-area", type=float, default=0.0, metavar="PX2", help="ignore smaller blobs")
    p.add_argument("--max", type=int, default=20, help="most matches to return (default 20)")

    p = add("find-image", cmd_find_image, "observe", "find a template image on screen", [annotate])
    p.add_argument("image", help="PNG of what to find (see save-template)")
    _region_args(p)
    p.add_argument("--confidence", type=float, default=0.8, help="minimum score 0-1 (default 0.8)")
    p.add_argument("--max", type=int, default=1, help="most matches to return (default 1)")
    p.add_argument("--all", action="store_true", help="return up to 100 matches")
    p.add_argument("--grayscale", action="store_true", help="ignore colour (faster)")

    p = add("find-text", cmd_find_text, "observe", "find text on screen (OCR)", [annotate])
    p.add_argument("text")
    _region_args(p)
    p.add_argument("--lang", default="es", help="OCR language: es, en, en-US... (default es)")
    p.add_argument("--exact", action="store_true", help="whole words, case and accents count")

    p = add("read-text", cmd_read_text, "observe", "read the text of an area (OCR)")
    _region_args(p)
    p.add_argument("--lang", default="es", help="OCR language (default es)")
    p.add_argument("--words", action="store_true", help="include the box of every word")

    p = add("ui", cmd_ui, "observe", "list the controls of a window (UI Automation)", [annotate])
    p.add_argument("--window", metavar="WINDOW", help=f"the {WINDOW_HELP} (default: the one in front)")
    p.add_argument("--name", help="names containing this (case and accents ignored)")
    p.add_argument("--type", help="control types, e.g. Button or Edit,ComboBox")
    p.add_argument("--automation-id")
    p.add_argument("--exact", action="store_true", help="the name must match exactly")
    p.add_argument("--all-types", action="store_true", help="also texts, panes, groups...")
    p.add_argument("--offscreen", action="store_true", help="include hidden and scrolled-out ones")
    p.add_argument("--depth", type=int, default=12)
    p.add_argument("--max", type=int, default=150, help="most elements (default 150)")
    p.add_argument("--timeout", type=float, default=8.0, metavar="S")

    p = add("save-template", cmd_save_template, "observe", "save an area as a PNG for find-image")
    _region_args(p)
    p.add_argument("--out", required=True, help="PNG file to write")
    p.add_argument("--overwrite", action="store_true", help="replace the file if it exists")

    p = add("wait-image", cmd_wait_image, "observe", "wait for an image to appear (or --gone)", [waiting])
    p.add_argument("image")
    _region_args(p)
    p.add_argument("--confidence", type=float, default=0.8)
    p.add_argument("--poll", type=float, default=0.25, metavar="S")

    p = add("wait-color", cmd_wait_color, "observe", "wait for a colour to appear (or --gone)", [waiting])
    _region_args(p)
    p.add_argument("--hsv", nargs=6, type=int, required=True,
                   metavar=("HMIN", "HMAX", "SMIN", "SMAX", "VMIN", "VMAX"))
    p.add_argument("--merge", type=int, default=0, metavar="PX")
    p.add_argument("--min-area", type=float, default=0.0, metavar="PX2")
    p.add_argument("--poll", type=float, default=0.2, metavar="S")

    p = add("wait-text", cmd_wait_text, "observe", "wait for a text to appear (or --gone)", [waiting])
    p.add_argument("text")
    _region_args(p)
    p.add_argument("--lang", default="es")
    p.add_argument("--exact", action="store_true")
    p.add_argument("--poll", type=float, default=0.5, metavar="S")

    p = add("wait-window", cmd_wait_window, "observe", "wait for a window to open (or --gone)", [waiting])
    p.add_argument("spec", metavar="WINDOW", help=WINDOW_HELP)
    p.add_argument("--poll", type=float, default=0.25, metavar="S")

    p = add("wait-change", cmd_wait_change, "observe", "wait until an area changes")
    _region_args(p)
    p.add_argument("--timeout", type=float, default=DEFAULT_WAIT, metavar="S")
    p.add_argument("--threshold", type=float, default=0.005, help="share of pixels that must change")
    p.add_argument("--poll", type=float, default=0.1, metavar="S")

    p = add("wait-stable", cmd_wait_stable, "observe", "wait until an area stops changing")
    _region_args(p)
    p.add_argument("--for", dest="stable_for", type=float, default=0.5, metavar="S",
                   help="seconds without changes (default 0.5)")
    p.add_argument("--timeout", type=float, default=DEFAULT_WAIT, metavar="S")
    p.add_argument("--threshold", type=float, default=0.002)
    p.add_argument("--poll", type=float, default=0.1, metavar="S")

    p = add("print-macro", cmd_print_macro, "observe", "show the events of a recorded macro")
    p.add_argument("csv")

    # Actions.
    p = add("click", cmd_click, "act", "click at X Y or on a numbered target", [act, mouse])
    p.add_argument("x", type=int, nargs="?")
    p.add_argument("y", type=int, nargs="?")
    p.add_argument("--target", type=int, metavar="N", help="a match of the last find-*/ui command")

    p = add("move", cmd_move, "act", "move the mouse to X Y", [act])
    p.add_argument("x", type=int)
    p.add_argument("y", type=int)
    p.add_argument("--speed", choices=("fast", "instant"), default="fast")

    p = add("drag", cmd_drag, "act", "drag from X1 Y1 to X2 Y2", [act])
    for name in ("x1", "y1", "x2", "y2"):
        p.add_argument(name, type=int)
    p.add_argument("--via", type=_point, action="append", metavar="X,Y", help="intermediate point")
    p.add_argument("--button", choices=("left", "right", "middle"), default="left")
    p.add_argument("--mods", default="", metavar="KEYS", help="keys held while dragging")
    p.add_argument("--duration", type=float, default=0.5, metavar="S")
    p.set_defaults(clicks=1)

    p = add("scroll", cmd_scroll, "act", "turn the mouse wheel", [act])
    p.add_argument("direction", choices=("up", "down", "left", "right"))
    p.add_argument("amount", type=int, nargs="?", default=3, help="wheel notches (default 3)")
    p.add_argument("--at", type=_point, metavar="X,Y", help="scroll over this point")

    p = add("key", cmd_key, "act", "press keys or shortcuts: enter, ctrl+s, alt+f4, win+r", [act])
    p.add_argument("combos", nargs="+", metavar="KEYS")
    p.add_argument("--times", type=int, default=1)
    p.add_argument("--hold", type=float, metavar="S", help="hold the last key S seconds")
    p.add_argument("--interval", type=float, default=0.1, metavar="S", help="pause between shortcuts")

    p = add("type", cmd_type, "act", "type text (any characters; \\n is Enter)", [act, text])
    p.add_argument("text", nargs="?")
    p.add_argument("--interval", type=float, default=0.008, metavar="S")

    p = add("paste", cmd_paste, "act", "paste text through the clipboard (Ctrl+V)", [act, text])
    p.add_argument("text", nargs="?")
    p.add_argument("--no-restore", action="store_true", help="leave the text on the clipboard")

    add("clipboard-get", cmd_clipboard_get, "act", "read the clipboard text")

    p = add("clipboard-set", cmd_clipboard_set, "act", "put text on the clipboard", [text])
    p.add_argument("text", nargs="?")

    p = add("focus", cmd_focus, "act", "bring a window to the front")
    p.add_argument("spec", metavar="WINDOW", help=WINDOW_HELP)
    p.add_argument("--dry-run", action="store_true")

    p = add("window", cmd_window, "act", "minimize, maximize, restore, close or move a window")
    p.add_argument("action", choices=("minimize", "maximize", "restore", "close", "move"))
    p.add_argument("spec", metavar="WINDOW", help=WINDOW_HELP)
    p.add_argument("--to", nargs=2, type=int, metavar=("LEFT", "TOP"))
    p.add_argument("--size", nargs=2, type=int, metavar=("WIDTH", "HEIGHT"))
    p.add_argument("--allow-protected", action="store_true")
    p.add_argument("--dry-run", action="store_true")

    p = add("click-text", cmd_click_text, "act", "click on a text found by OCR", [act, mouse])
    p.add_argument("text")
    _region_args(p, window=False)
    p.add_argument("--lang", default="es")
    p.add_argument("--exact", action="store_true")
    p.add_argument("--nth", type=int, help="which match, when there are several (1 = first)")

    ui_find = JsonArgumentParser(add_help=False)
    ui_find.add_argument("--name", help="name containing this (case and accents ignored)")
    ui_find.add_argument("--type", help="control type, e.g. Button")
    ui_find.add_argument("--automation-id")
    ui_find.add_argument("--exact", action="store_true")
    ui_find.add_argument("--nth", type=int, help="which match, when there are several")

    p = add("ui-click", cmd_ui_click, "act", "press a control by its name (UI Automation)", [act, ui_find])
    p.add_argument("--mouse", action="store_true", help="click it with the mouse instead of invoking it")

    p = add("ui-set", cmd_ui_set, "act", "set the text of a field by its name (UI Automation)",
            [act, ui_find, text])
    p.add_argument("--value", help="the new text (or --stdin)")

    p = add("pick-point", cmd_pick_point, "act", "the person points with the mouse and presses Shift")
    p.add_argument("--timeout", type=float, default=60.0, metavar="S")

    p = add("pick-region", cmd_pick_region, "act", "the person marks two corners with Shift")
    p.add_argument("--timeout", type=float, default=90.0, metavar="S")

    p = add("tune-color", cmd_tune_color, "act", "the person tunes an HSV range with sliders")
    _region_args(p, window=False)
    p.add_argument("--hsv", nargs=6, type=int, metavar=("HMIN", "HMAX", "SMIN", "SMAX", "VMIN", "VMAX"))
    p.add_argument("--merge", type=int, default=0)

    p = add("record", cmd_record, "act", "record the person's clicks (and keys) until Esc")
    p.add_argument("csv")
    p.add_argument("--keys", action="store_true", help="also record key presses")

    p = add("replay", cmd_replay, "act", "replay a recorded macro", [act])
    p.add_argument("csv")
    p.add_argument("--iterations", type=int, default=1)

    add("resume", cmd_resume, "act", "allow actions again after F6 (only when the person agrees)")

    p = add("guardian", cmd_guardian, "act", "start the F6 guardian (or --stop / --status)")
    p.add_argument("--stop", action="store_true")
    p.add_argument("--status", action="store_true")

    return parser


# ── Entry point ──────────────────────────────────────────────────────────────
def _error_payload(exc: BaseException) -> Tuple[int, dict]:
    name = type(exc).__name__
    if isinstance(exc, CliError):
        return exc.exit_code, {"ok": False, "code": exc.code, "error": str(exc), **exc.extra}
    if isinstance(exc, win.WindowNotFoundError):
        return EXIT_NOT_FOUND, {"ok": False, "code": "window_not_found",
                                "error": f"{exc} List them with deskctl windows."}
    if name in ("OcrUnavailableError", "UiaUnavailableError"):
        return EXIT_ERROR, {"ok": False, "code": "unavailable", "error": str(exc)}
    if isinstance(exc, FileNotFoundError):
        return EXIT_ERROR, {"ok": False, "code": "file_not_found", "error": str(exc)}
    if isinstance(exc, ValueError):
        return EXIT_ERROR, {"ok": False, "code": "invalid", "error": str(exc)}
    if isinstance(exc, KeyboardInterrupt):
        return EXIT_ERROR, {"ok": False, "code": "interrupted", "error": "Interrupted."}
    return EXIT_ERROR, {"ok": False, "code": "error", "error": f"{name}: {exc}"}


def main(argv: Optional[Sequence[str]] = None) -> int:
    global _REAL_STDOUT
    _setup_streams()
    _REAL_STDOUT = sys.stdout
    logging.getLogger("deskctl").setLevel(logging.WARNING)

    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except CliError as exc:
        exit_code, payload = _error_payload(exc)
        _emit(payload)
        return exit_code
    if args.version:
        _emit({"ok": True, "version": __version__})
        return EXIT_OK
    if not args.command:
        parser.print_help()
        return EXIT_OK

    state.touch_activity()
    # Anything a library prints goes to stderr: stdout carries only the JSON.
    sys.stdout = sys.stderr
    try:
        result = args.func(args)
        exit_code, payload = EXIT_OK, {"ok": True, "command": args.command, **result}
    except SystemExit:
        raise
    except BaseException as exc:  # noqa: BLE001 - every error becomes JSON
        exit_code, payload = _error_payload(exc)
        payload["command"] = args.command
    finally:
        sys.stdout = _REAL_STDOUT
    if args.kind == "act" and args.command not in ("guardian", "clipboard-get"):
        _log_action(args, ok=payload["ok"], code=payload.get("code"))
    _emit(payload)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())

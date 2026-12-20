"""Template for a long or repetitive desktop task with the deskctl library.

Copy it, fill in WINDOW, the work list and do_item(), and run it with the
Python of deskctl's venv (the "python" field of `deskctl info`).

Safety, as in deskctl:
- F6 stops it at any moment and marks deskctl as stopped.
- It does not start while deskctl is stopped.
- It refuses editors/terminals and administrator windows, and stops if
  another window comes to the front.
Test it on a few items first (LIMIT), then raise LIMIT.
"""

import sys
import time

from deskctl import actions, enable_failsafe, screen, state, windows
from deskctl.guardian import write_stop

WINDOW = "Bloc de notas"  # part of the title, or "exe:notepad.exe"
LIMIT = 3                 # items to process in this run

ITEMS = ["uno", "dos", "tres", "cuatro"]  # the work list (rows, files, names...)


def wait_for_image(path: str, region, timeout: float = 30.0, poll: float = 0.25) -> screen.Match:
    """Waits until *path* appears inside *region*; returns the best match."""
    deadline = time.monotonic() + timeout
    while True:
        found = screen.find_image(path, region)
        if found:
            return found[0]
        if time.monotonic() > deadline:
            raise TimeoutError(f"{path} did not appear within {timeout:g} s.")
        time.sleep(poll)


def do_item(win: windows.WindowInfo, item: str) -> None:
    """One unit of work. Useful building blocks:

    Keyboard and text (layout independent, Unicode):
        actions.type_text("ñandú\\n")            # \\n = Enter
        actions.paste_text(long_text)           # via the clipboard
        actions.hotkey("ctrl+s")                # any combination
    Mouse:
        actions.click(x, y)                     # straight 0.15 s move, then a left click
        actions.click(x, y, button="right", clicks=2, modifiers=["ctrl"])
        actions.drag((x1, y1), (x2, y2))
        actions.scroll(-5, x, y)                # 5 notches down over (x, y)
    Finding things (screen coordinates):
        from deskctl import ocr, uia
        hits = ocr.find_text("Guardar", win.rect)          # [{"center": [x, y], ...}]
        element = uia.find_element(win, name="Guardar", type="Button")
        uia.invoke(element); uia.set_value(field, "texto")
        matches = screen.find_image("icono.png", win.rect)  # [Match(...)], .center
    Waiting:
        screen.wait_stable(win.rect, stable_for=0.3, timeout=5)
        wait_for_image("listo.png", win.rect, timeout=30)  # best Match, or TimeoutError
    """
    actions.type_text(item)
    actions.hotkey("enter")
    screen.wait_stable(win.rect, stable_for=0.3, timeout=5)


def main() -> int:
    if state.stop_file().exists():
        print("deskctl is stopped (F6). Run `deskctl resume` once the person agrees.")
        return 4
    enable_failsafe(on_trigger=lambda: write_stop("script"), exit_code=4)

    win = windows.find_window(WINDOW)
    if win.protected or win.input_blocked:
        print(f"Refusing to send input to {win.title!r} ({win.exe}).")
        return 3
    if not windows.focus_window(win):
        print("Could not bring the window to the front: click on it and retry.")
        return 1

    todo = ITEMS[:LIMIT]
    for number, item in enumerate(todo, 1):
        front = windows.foreground_window()
        if front is None or front.hwnd != win.hwnd:
            title = front.title if front else None
            print(f"Stopped: another window came to the front ({title!r}).")
            return 1
        do_item(win, item)
        print(f"{number}/{len(todo)} done: {item}", flush=True)
    print("Finished.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

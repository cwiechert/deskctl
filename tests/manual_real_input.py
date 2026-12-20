"""Real-input test of deskctl: sends REAL keys and clicks, only to its own window.

Run it when nothing else needs the screen (it takes about a minute):

    .venv\\Scripts\\python.exe tests\\manual_real_input.py [--f6]

- Every action goes through the deskctl command line with ``--window hwnd:N``,
  so deskctl focuses the test window and refuses points outside it.
- F6 stops everything.  With ``--f6`` there is a step where you press F6
  yourself, to check that STOP blocks actions and ``resume`` allows them again.
- deskctl keeps its state in a temporary folder (DESKCTL_HOME).  The text on
  your clipboard is put back at the end (an image on it would be lost).

Not part of the unit tests: the file name does not start with "test".
"""

import argparse
import ctypes
import json
import os
import queue
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import traceback

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

import deskctl as _package  # noqa: E402,F401  (per-monitor DPI awareness before the window exists)
import pyperclip  # noqa: E402
import tkinter as tk  # noqa: E402
from pynput import keyboard, mouse  # noqa: E402


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


u32 = ctypes.WinDLL("user32", use_last_error=True)
u32.GetForegroundWindow.restype = ctypes.c_void_p
u32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
u32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
u32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]

VK_PACKET = 0xE7                      # KEYEVENTF_UNICODE input arrives with this key
LLKHF_INJECTED, LLKHF_UP = 0x10, 0x80
LLMHF_INJECTED = 0x01
WM_MOUSEWHEEL, WM_MOUSEHWHEEL = 0x020A, 0x020E
TK_CONTROL = 0x0004                   # Control bit of a Tk event's state

TEXT = "ñandú ¿Qué tal? €😀"
TEXT_BMP = "ñandú ¿Qué tal? €"        # what Tk 8.6 surely shows (emoji support varies)
PASTE = "pegado con deskctl ✓"
EMOJI = "emoji 😀 ok"

# ── Results ──────────────────────────────────────────────────────────────────
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   [{detail}]" if detail != "" else ""), flush=True)


def skip(name, why):
    print(f"SKIP  {name}   [{why}]", flush=True)


class Abort(Exception):
    pass


# ── deskctl ──────────────────────────────────────────────────────────────────
HOME = tempfile.mkdtemp(prefix="deskctl-real-")
ENV = dict(os.environ, DESKCTL_HOME=HOME, PYTHONIOENCODING="utf-8")


def deskctl(*args, stdin=None):
    """Runs one deskctl command; returns (exit code, JSON result)."""
    command = [sys.executable, "-m", "deskctl", *(str(a) for a in args)]
    extra = {"input": stdin} if stdin is not None else {"stdin": subprocess.DEVNULL}
    proc = subprocess.run(command, cwd=REPO, env=ENV, capture_output=True, encoding="utf-8",
                          errors="replace", timeout=120, **extra)
    lines = proc.stdout.strip().splitlines()
    try:
        out = json.loads(lines[-1]) if lines else {}
    except ValueError:
        out = {"raw": proc.stdout.strip()}
    if proc.returncode != 0:
        print(f"      deskctl {' '.join(str(a) for a in args)} -> {proc.returncode}: "
              f"{out.get('error') or out.get('raw') or proc.stderr.strip()[-300:]}", flush=True)
    return proc.returncode, out


# ── What really reached Windows (low-level hooks) ───────────────────────────
raw_keys = []    # (vk, scan, up) of injected keyboard input
raw_wheel = []   # ("v" | "h", delta) of injected wheel input


def key_filter(msg, data):
    if data.flags & LLKHF_INJECTED:
        raw_keys.append((data.vkCode, data.scanCode, bool(data.flags & LLKHF_UP)))
    return True


def mouse_filter(msg, data):
    if msg in (WM_MOUSEWHEEL, WM_MOUSEHWHEEL) and data.flags & LLMHF_INJECTED:
        delta = ctypes.c_short((data.mouseData >> 16) & 0xFFFF).value
        raw_wheel.append(("h" if msg == WM_MOUSEHWHEEL else "v", delta))
    return True


# ── The test window ──────────────────────────────────────────────────────────
uiq = queue.Queue()
finished = threading.Event()
events = []      # Tk events: dicts with kind, widget, x, y, state, num, delta


def ui(fn):
    """Runs fn on the Tk thread and returns its result."""
    done, box = threading.Event(), []

    def run():
        try:
            box.append(fn())
        except Exception as exc:  # noqa: BLE001  (re-raised in the caller)
            box.append(exc)
        finally:
            done.set()

    uiq.put(run)
    if not done.wait(10):
        raise Abort("the test window stopped responding")
    if box and isinstance(box[0], Exception):
        raise box[0]
    return box[0] if box else None


def logger(kind, widget):
    def handler(e):
        events.append({
            "kind": kind, "widget": widget, "x": e.x_root, "y": e.y_root,
            "state": e.state if isinstance(e.state, int) else 0,
            "num": e.num if isinstance(e.num, int) else 0,
            "delta": e.delta if isinstance(e.delta, int) else 0,
        })
    return handler


root = tk.Tk()
root.title("deskctl - prueba con input real")
W, H = 900, 600
SW, SH = root.winfo_screenwidth(), root.winfo_screenheight()
root.geometry(f"{W}x{H}+{(SW - W) // 2}+{(SH - H) // 2}")
root.attributes("-topmost", True)
root.configure(bg="white")

title = tk.Label(root, text="Guardar cambios", font=("Segoe UI", 26, "bold"), bg="white", fg="black")
title.place(x=20, y=10)
tk.Label(root, text="Prueba de deskctl con input real: no toques el teclado ni el mouse. F6 detiene todo.",
         font=("Segoe UI", 10), bg="white", fg="#404040").place(x=20, y=62)
entry = tk.Entry(root, font=("Segoe UI", 16), width=36)
entry.place(x=20, y=92)
lines = tk.Text(root, width=28, height=16, font=("Consolas", 11))
lines.place(x=20, y=150)
lines.insert("1.0", "\n".join(f"línea {i}" for i in range(1, 201)))
canvas = tk.Canvas(root, width=500, height=400, bg="#c8c8c8", highlightthickness=0, bd=0)
canvas.place(x=380, y=150)
RED = (30, 30, 100, 100)                  # canvas coordinates
canvas.create_rectangle(*RED, fill="#e01b1b", outline="")
PATTERN = (160, 30, 260, 100)             # a textured template for find-image
canvas.create_rectangle(160, 30, 210, 65, fill="#2040d0", outline="")
canvas.create_rectangle(210, 30, 260, 65, fill="#e0d020", outline="")
canvas.create_rectangle(160, 65, 210, 100, fill="#00b0b0", outline="")
canvas.create_rectangle(210, 65, 260, 100, fill="#b000b0", outline="")
canvas.create_line(160, 30, 260, 100, fill="black", width=3)
canvas.create_line(160, 100, 260, 30, fill="white", width=3)
GREEN = (420, 300, 480, 360)              # appears later, for wait-color
prompt = tk.Label(root, text="", font=("Segoe UI", 14, "bold"), bg="white", fg="#1030a0")
prompt.place(x=20, y=560)

for widget, name in ((canvas, "canvas"), (title, "title"), (entry, "entry")):
    widget.bind("<ButtonPress>", logger("press", name), add="+")
    widget.bind("<ButtonRelease>", logger("release", name), add="+")
canvas.bind("<Double-Button-1>", logger("double", "canvas"), add="+")
canvas.bind("<B1-Motion>", logger("motion", "canvas"), add="+")
lines.bind("<MouseWheel>", logger("wheel", "lines"), add="+")


# Explicit Ctrl+A / Ctrl+C / Ctrl+V, so the test does not depend on Tk's defaults.
def select_all(_e):
    entry.select_range(0, "end")
    entry.icursor("end")
    return "break"


def copy(_e):
    if entry.selection_present():
        text = entry.get()[entry.index("sel.first"):entry.index("sel.last")]
        root.clipboard_clear()
        root.clipboard_append(text)
    return "break"


def paste(_e):
    try:
        data = root.clipboard_get()
    except tk.TclError:
        return "break"
    if entry.selection_present():
        entry.delete("sel.first", "sel.last")
    entry.insert("insert", data)
    return "break"


entry.bind("<Control-a>", select_all)
entry.bind("<Control-c>", copy)
entry.bind("<Control-v>", paste)


def pump():
    try:
        while True:
            uiq.get_nowait()()
    except queue.Empty:
        pass
    if finished.is_set():
        root.destroy()
        return
    root.after(10, pump)


# ── Helpers ──────────────────────────────────────────────────────────────────
def screen_box(widget):
    return ui(lambda: (widget.winfo_rootx(), widget.winfo_rooty(), widget.winfo_width(), widget.winfo_height()))


def canvas_box(rect):
    cx, cy, _, _ = screen_box(canvas)
    x1, y1, x2, y2 = rect
    return cx + x1, cy + y1, x2 - x1, y2 - y1


def middle(box):
    x, y, w, h = box
    return x + w // 2, y + h // 2


def inside(point, box):
    x, y, w, h = box
    return point is not None and x <= point[0] < x + w and y <= point[1] < y + h


def near(event, point, tol=2):
    return bool(event) and abs(event["x"] - point[0]) <= tol and abs(event["y"] - point[1]) <= tol


def since(n, kind=None, widget=None, num=None):
    return [e for e in events[n:] if (kind is None or e["kind"] == kind)
            and (widget is None or e["widget"] == widget) and (num is None or e["num"] == num)]


def fg_ours():
    pid = ctypes.c_ulong(0)
    hwnd = u32.GetForegroundWindow()
    if hwnd:
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value == os.getpid()


def settle(seconds=0.3):
    time.sleep(seconds)


def utf16_units(text):
    data = text.encode("utf-16-le")
    return list(struct.unpack(f"<{len(data) // 2}H", data))


# ── The steps ────────────────────────────────────────────────────────────────
def steps(hwnd, with_f6):
    win = ("--window", f"hwnd:{hwnd}")

    print("== 0. info y foco ==", flush=True)
    code, out = deskctl("info")
    check("info responde", code == 0 and out.get("ok"), out.get("version", ""))
    code, out = deskctl("focus", f"hwnd:{hwnd}")
    settle()
    check("focus pone la ventana de prueba al frente", code == 0 and fg_ours())
    if not fg_ours():
        raise Abort("la ventana de prueba no quedó al frente")

    print("\n== 1. Texto ==", flush=True)
    ex, ey = middle(screen_box(entry))
    n = len(events)
    code, _ = deskctl("click", ex, ey, *win)
    settle()
    check("click en el campo le da el foco",
          code == 0 and ui(lambda: root.focus_get() is entry) and near((since(n, "press", "entry") or [None])[0], (ex, ey)))

    k = len(raw_keys)
    code, _ = deskctl("type", "--stdin", *win, stdin=TEXT)
    settle()
    sent = [scan for vk, scan, up in raw_keys[k:] if vk == VK_PACKET and not up]
    want = utf16_units(TEXT)
    check("type envía cada carácter como Unicode, emoji incluido (par sustituto)",
          code == 0 and sent == want, f"{len(sent)} de {len(want)} unidades UTF-16")
    shown = ui(entry.get)
    check("el campo muestra el texto", shown.startswith(TEXT_BMP), repr(shown))

    code, _ = deskctl("key", "ctrl+a", "ctrl+c", *win)
    settle()
    code2, out = deskctl("clipboard-get")
    copied = out.get("text", "")
    check("key ctrl+a ctrl+c copia y clipboard-get lo lee", code == 0 and code2 == 0 and copied.startswith(TEXT_BMP),
          repr(copied))

    ui(lambda: entry.delete(0, "end"))
    code, _ = deskctl("paste", "--stdin", *win, stdin=PASTE)
    settle()
    check("paste escribe con ctrl+v", code == 0 and ui(entry.get) == PASTE, repr(ui(entry.get)))
    code, out = deskctl("clipboard-get")
    check("paste deja el portapapeles como estaba", out.get("text", "").startswith(TEXT_BMP), repr(out.get("text")))

    code, _ = deskctl("clipboard-set", "--stdin", stdin=EMOJI)
    code2, out = deskctl("clipboard-get")
    check("clipboard-set y clipboard-get conservan un emoji", code == 0 and code2 == 0 and out.get("text") == EMOJI,
          repr(out.get("text")))

    print("\n== 2. Rueda ==", flush=True)
    lx, ly = middle(screen_box(lines))
    w, n = len(raw_wheel), len(events)
    code, _ = deskctl("scroll", "down", 3, "--at", f"{lx},{ly}", *win)
    settle()
    check("scroll down 3: tres pasos de -120", code == 0 and raw_wheel[w:] == [("v", -120)] * 3, raw_wheel[w:])
    wheel = since(n, "wheel")
    check("la lista recibe la rueda hacia abajo", len(wheel) == 3 and all(e["delta"] < 0 for e in wheel),
          [e["delta"] for e in wheel])
    check("y bajó", ui(lambda: lines.yview()[0]) > 0)
    w = len(raw_wheel)
    code, _ = deskctl("scroll", "up", 2, "--at", f"{lx},{ly}", *win)
    settle()
    check("scroll up 2: dos pasos de +120", code == 0 and raw_wheel[w:] == [("v", 120)] * 2, raw_wheel[w:])
    w = len(raw_wheel)
    code, _ = deskctl("scroll", "right", 2, "--at", f"{lx},{ly}", *win)
    settle()
    check("scroll right 2: dos pasos horizontales de +120", code == 0 and raw_wheel[w:] == [("h", 120)] * 2,
          raw_wheel[w:])

    print("\n== 3. Mouse ==", flush=True)
    cbox = screen_box(canvas)
    cx, cy = cbox[0], cbox[1]
    start, end = (cx + 60, cy + 250), (cx + 380, cy + 330)
    n = len(events)
    code, _ = deskctl("drag", *start, *end, *win)
    settle()
    press, release = since(n, "press", "canvas", 1), since(n, "release", "canvas", 1)
    motion = since(n, "motion")
    check("drag aprieta en el inicio, se mueve y suelta en el final",
          code == 0 and len(press) == 1 and len(release) == 1 and near(press[0], start) and near(release[-1], end)
          and len(motion) >= 3, f"{len(press)} press, {len(motion)} motion, {len(release)} release")

    point = (cx + 300, cy + 200)
    for extra, kind, num, what in (((), "press", 1, "clic izquierdo"),
                                   (("--double",), "double", 1, "doble clic"),
                                   (("--button", "right"), "press", 3, "clic derecho"),
                                   (("--button", "middle"), "press", 2, "clic medio")):
        settle(0.6)  # longer than the double-click time, so clicks do not pair up
        n = len(events)
        code, _ = deskctl("click", *point, *extra, *win)
        settle()
        got = since(n, kind, "canvas", num)
        check(f"{what} llega al punto", code == 0 and len(got) == 1 and near(got[0], point), got[:1])
    settle(0.6)
    n = len(events)
    code, _ = deskctl("click", *point, "--mods", "ctrl", *win)
    settle()
    got = since(n, "press", "canvas", 1)
    check("clic con ctrl llega con Ctrl presionado", code == 0 and got and got[0]["state"] & TK_CONTROL,
          got[:1])

    print("\n== 4. Seguridad ==", flush=True)
    wx, wy = ui(lambda: (root.winfo_rootx(), root.winfo_rooty()))
    outside = (max(wx - 40, 0), wy + 200)
    n = len(events)
    code, out = deskctl("click", *outside, *win)
    settle()
    check("rechaza un clic fuera de la ventana (código 3) y no hace clic",
          code == 3 and out.get("code") == "outside_window" and not since(n, "press"), out.get("code"))

    print("\n== 5. Buscar ==", flush=True)
    red = canvas_box(RED)
    code, out = deskctl("find-color", "--hsv", 170, 10, 120, 255, 120, 255, "--min-area", 500,
                        "--region", *cbox)
    found = out.get("matches", [])
    check("find-color (rojo que cruza 0) encuentra el cuadrado", code == 0 and len(found) == 1
          and inside(found[0]["center"], red), found[:1])
    n = len(events)
    code, _ = deskctl("click", "--target", 1, *win)
    settle()
    got = since(n, "press", "canvas", 1)
    check("click --target 1 hace clic en el cuadrado", code == 0 and got and inside((got[0]["x"], got[0]["y"]), red))

    pattern = canvas_box(PATTERN)
    template = os.path.join(HOME, "patron.png")
    code, out = deskctl("save-template", "--region", *pattern, "--out", template)
    check("save-template guarda el recorte", code == 0 and os.path.isfile(template))
    code, out = deskctl("find-image", template, *win)
    found = out.get("matches", [])
    check("find-image lo encuentra en su lugar", code == 0 and found and found[0]["score"] > 0.95
          and abs(found[0]["center"][0] - middle(pattern)[0]) <= 1
          and abs(found[0]["center"][1] - middle(pattern)[1]) <= 1, found[:1])

    tbox = screen_box(title)
    code, out = deskctl("find-text", "Guardar cambios", *win)
    found = out.get("matches", [])
    check("find-text encuentra el título", code == 0 and len(found) == 1 and inside(found[0]["center"], tbox),
          found[:1])
    n = len(events)
    code, out = deskctl("click-text", "guardar cambios", *win)
    settle()
    check("click-text hace clic sobre el texto", code == 0 and since(n, "press", "title", 1))
    code, out = deskctl("read-text", *win)
    check("read-text lee el título", code == 0 and "Guardar cambios" in out.get("text", ""))
    code, out = deskctl("screenshot", *win, "--grid", 100)
    check("screenshot --window --grid guarda un PNG", code == 0 and os.path.isfile(out.get("path", "")))

    print("\n== 6. Esperas ==", flush=True)
    green = canvas_box(GREEN)
    ui(lambda: root.after(1500, lambda: canvas.create_rectangle(*GREEN, fill="#10c010", outline="", tags="late")))
    t0 = time.perf_counter()
    code, out = deskctl("wait-color", "--hsv", 50, 70, 150, 255, 120, 255, "--region", *cbox, "--timeout", 10)
    took = time.perf_counter() - t0
    match = out.get("match") or {}
    check("wait-color espera a que aparezca el verde", code == 0 and took >= 1.2 and inside(match.get("center"), green),
          f"{took:.1f} s")
    # 2.5 s: deskctl must have taken its first frame before the change.
    ui(lambda: root.after(2500, lambda: canvas.create_oval(300, 280, 360, 340, fill="#2040d0", tags="late")))
    code, out = deskctl("wait-change", "--region", *cbox, "--timeout", 10)
    check("wait-change detecta el cambio", code == 0 and out.get("waited", 0) >= 0.3, out.get("waited"))
    code, out = deskctl("wait-text", "no aparece nunca", *win, "--timeout", 1)
    check("wait-text termina con código 2 al agotar el tiempo", code == 2 and out.get("code") == "timeout")

    print("\n== 7. F6 ==", flush=True)
    if not with_f6:
        skip("F6 → STOP → resume", "corre con --f6 para probarlo")
        return
    code, out = deskctl("guardian", "--status")
    check("el guardián de F6 está corriendo", code == 0 and out.get("guardian"))
    stop = os.path.join(HOME, "STOP")
    ui(lambda: prompt.config(text="Presiona F6 ahora (tienes 20 s)"))
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline and not os.path.exists(stop):
        time.sleep(0.1)
    ui(lambda: prompt.config(text=""))
    if not os.path.exists(stop):
        skip("F6 → STOP → resume", "no se presionó F6")
        return
    check("F6 crea STOP", True)
    n = len(events)
    code, out = deskctl("click", *point, *win)
    settle()
    check("con STOP las acciones se rechazan (código 4) sin hacer clic", code == 4 and not since(n, "press"))
    code, out = deskctl("resume")
    check("resume las vuelve a permitir", code == 0 and not os.path.exists(stop))
    n = len(events)
    code, out = deskctl("click", *point, *win)
    settle()
    check("y el clic vuelve a funcionar", code == 0 and since(n, "press", "canvas", 1))


def main():
    parser = argparse.ArgumentParser(description="Real-input test of deskctl on its own window.")
    parser.add_argument("--f6", action="store_true", help="include the step where you press F6")
    args = parser.parse_args()

    saved_clipboard = pyperclip.paste()
    cursor = POINT()
    u32.GetCursorPos(ctypes.byref(cursor))
    key_listener = keyboard.Listener(win32_event_filter=key_filter)
    mouse_listener = mouse.Listener(win32_event_filter=mouse_filter)
    key_listener.start()
    mouse_listener.start()

    root.update()
    hwnd = int(root.wm_frame(), 16)
    print(f"Ventana de prueba hwnd:{hwnd}, estado de deskctl en {HOME}\n", flush=True)

    def worker():
        try:
            steps(hwnd, args.f6)
        except Abort as exc:
            check(f"ABORTADO: {exc}", False)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            check("excepción inesperada", False)
        finally:
            deskctl("guardian", "--stop")
            finished.set()

    threading.Thread(target=worker, daemon=True).start()
    root.after(10, pump)
    root.mainloop()

    key_listener.stop()
    mouse_listener.stop()
    if saved_clipboard:
        pyperclip.copy(saved_clipboard)
    u32.SetCursorPos(cursor.x, cursor.y)

    passed, total = sum(results), len(results)
    print(f"\n{passed}/{total} pruebas OK")
    time.sleep(1.5)  # let the guardian see its quit file and exit
    if passed == total:
        shutil.rmtree(HOME, ignore_errors=True)
    else:
        print(f"Capturas y registro en {HOME}")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())

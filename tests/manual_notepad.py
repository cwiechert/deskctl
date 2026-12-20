"""Real flow on Notepad through deskctl: open it on a new temporary file, write
with ui-set, read the text back with read-text, close the tab and answer
"Don't save" with ui-click.

    .venv\\Scripts\\python.exe tests\\manual_notepad.py

Sends REAL input, only to the Notepad window this script opens.  It refuses
to run while Notepad is open or running, so your own notes are never touched.
deskctl keeps its state in a temporary folder (DESKCTL_HOME).

Not part of the unit tests: the file name does not start with "test".
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

from deskctl._text import normalize_text  # noqa: E402

TEXT = "Hola desde deskctl: ñandú, ¿qué tal?"
DONT_SAVE = ("No guardar", "Don't save", "Don’t save")

HOME = tempfile.mkdtemp(prefix="deskctl-notepad-")
ENV = dict(os.environ, DESKCTL_HOME=HOME, PYTHONIOENCODING="utf-8")
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   [{detail}]" if detail != "" else ""), flush=True)


def skip(name, why):
    print(f"SKIP  {name}   [{why}]", flush=True)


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


class Refused(Exception):
    pass


def notepad_running() -> bool:
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq Notepad.exe", "/FO", "CSV", "/NH"],
                         capture_output=True, text=True, errors="replace").stdout
    return "notepad.exe" in out.lower()


def find_dont_save(win):
    """Name of the "Don't save" button once the dialog is up, else None."""
    for name in DONT_SAVE:
        code, out = deskctl("ui", *win, "--name", name, "--type", "Button", "--timeout", 3)
        if code == 0 and out.get("elements"):
            return name
    return None


def flow() -> None:
    code, out = deskctl("windows", "--exe", "Notepad.exe")
    if code != 0 or out.get("count") or notepad_running():
        raise Refused("El Bloc de notas está abierto o corriendo: ciérralo y vuelve a correr la prueba "
                      "(no toco tus notas).")

    path = os.path.join(HOME, "deskctl-prueba.txt")
    open(path, "w", encoding="utf-8").close()
    subprocess.Popen(["notepad.exe", path])
    code, out = deskctl("wait-window", "deskctl-prueba", "--timeout", 20)
    window = out.get("match") or {}
    check("wait-window ve el Bloc de notas con el archivo de prueba",
          code == 0 and window.get("exe", "").lower() == "notepad.exe", window.get("title"))
    if code != 0:
        return
    win = ("--window", f"hwnd:{window['hwnd']}")

    code, out = deskctl("ui", *win, "--type", "Document")
    editors = out.get("elements", [])
    check("ui encuentra el área de texto (Document)", code == 0 and len(editors) >= 1,
          [e.get("name") for e in editors])
    nth = ("--nth", 1) if len(editors) > 1 else ()

    code, out = deskctl("ui-set", *win, "--type", "Document", *nth, "--stdin", stdin=TEXT)
    check("ui-set escribe el texto", code == 0, out.get("method"))
    time.sleep(0.5)
    code, out = deskctl("read-text", *win)
    read = out.get("text", "")
    check("read-text lo lee en la ventana", code == 0 and "hola desde deskctl" in normalize_text(read),
          read.replace("\n", " | ")[:120])

    code, out = deskctl("key", "ctrl+w", *win)
    check("ctrl+w cierra la pestaña", code == 0)
    name = None
    deadline = time.monotonic() + 8
    while name is None and time.monotonic() < deadline:
        name = find_dont_save(win)
    if name is None:
        skip("ui-click en \"No guardar\"", "no apareció el diálogo de guardar")
    else:
        code, out = deskctl("ui-click", *win, "--name", name, "--type", "Button", "--exact")
        check(f"ui-click en \"{name}\"", code == 0, out.get("method"))

    code, out = deskctl("wait-window", f"hwnd:{window['hwnd']}", "--gone", "--timeout", 10)
    if code == 0:
        check("el Bloc de notas se cerró", True)
    else:
        skip("cerrar el Bloc de notas", "quedó abierto con otras pestañas (sesión restaurada); lo dejo así")
    check("el archivo no se guardó", os.path.getsize(path) == 0)


def main() -> int:
    refused = None
    try:
        flow()
    except Refused as exc:
        refused = exc
    finally:
        deskctl("guardian", "--stop")  # a no-op when no action started it
    if refused:
        print(refused)
        shutil.rmtree(HOME, ignore_errors=True)
        return 2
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

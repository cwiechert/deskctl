# deskctl

See and operate the Windows desktop from Python or from the command line:
screenshots, colour and image search, OCR, UI Automation, keyboard, mouse,
clipboard and windows.

The repository has three parts:

- **`deskctl` the library**: a Python package for scripts.
- **`deskctl` the command line**: every call prints one JSON object, so other
  programs (and Claude) can use it.
- **`desktop-control`**: a Claude Code plugin whose skill teaches Claude to
  operate Windows apps with the command line. See
  [plugins/desktop-control/README.md](plugins/desktop-control/README.md).

Input goes through Win32 `SendInput` with hardware scan codes, so it also
reaches apps that read DirectInput. Movement is a straight line with a smooth
start and stop, or an instant jump; replays repeat the exact positions and
timing that were recorded.

## Installation

```bash
pip install "deskctl @ git+https://github.com/cwiechert/deskctl.git"
pip install "deskctl[desktop] @ git+https://github.com/cwiechert/deskctl.git"   # + OCR and UI Automation
```

### As a Claude Code plugin

In a terminal:

```
claude plugin marketplace add cwiechert/deskctl
claude plugin install desktop-control@cwiechert-tools
```

Then restart Claude Code and ask it to "set up desktop-control". Its installer
puts the command line in a virtual environment of its own and on your PATH;
afterwards close every VS Code window (or the terminal with Claude Code) and
open it again, so it sees the new PATH. Other ways to install it (the
`/plugin` dialog in VS Code), updating and uninstalling:
[the plugin's README](plugins/desktop-control/README.md).

## Requirements

- Windows 10 or 11, Python 3.10+
- `mss` (screen capture), `numpy`, `opencv-python` (colour masks, template
  matching), `pynput` (keyboard and mouse listeners), `pyperclip` (clipboard)
- Optional extras: `ocr` (the `winrt` packages for the OCR engine built into
  Windows), `uia` (`uiautomation`), `desktop` (both)

Importing `deskctl` makes the process per-monitor DPI aware, so cursor
positions, window rectangles and screenshots all use physical pixels of the
virtual desktop (negative coordinates on a monitor left of the primary one).

## Emergency stop

```python
from deskctl import enable_failsafe

enable_failsafe()          # a physical press of F6 ends the process
```

It runs in a daemon thread, so it works while the main thread is busy. Every
key and mouse button deskctl is holding is released before the process exits.
Key presses injected by software are ignored. Parameters: `key` (default
`pynput.keyboard.Key.f6`), `on_trigger` (called just before exiting) and
`exit_code` (default 1).

Keys and buttons that are still held are also released on a normal exit or an
unhandled exception.

## Keyboard, mouse and clipboard

```python
from deskctl import click, hotkey, type_text, paste_text, get_clipboard, set_clipboard
from deskctl import move_to, drag, scroll, mouse_down, mouse_up

click(800, 400)                                     # straight 0.15 s move, then a left click
click(800, 400, button="right", clicks=2, modifiers=["ctrl"], duration=0)
hotkey("ctrl+s")                     # any combination: "alt+f4", "win+r", "ctrl+shift+esc"
hotkey("down", times=3)
hotkey("shift+right", hold_down=True, hold_time=1.0)   # hold the last key, with auto-repeat
type_text("ñandú ¿Qué tal? 😀\n")    # Unicode, independent of the keyboard layout; \n = Enter
paste_text(long_text)                # via the clipboard (Ctrl+V), restoring the previous text
set_clipboard("hola"); get_clipboard()
move_to(800, 400)                    # straight 0.15 s move; duration=0 jumps
drag((100, 200), (600, 200), via=[(350, 300)], modifiers=["ctrl"])
scroll(-5, x=800, y=400)             # 5 notches down over (800, 400); horizontal=True for sideways
```

Key names include letters, digits, `f1`–`f24`, navigation keys, `win`, the
numeric keypad (`num0`–`num9`) and the right-hand modifiers (`ctrl_r`,
`alt_r`), with aliases such as `escape`, `return`, `page_down` and `cmd`.

## Screen

Regions are a `Region`, a `(left, top, width, height)` tuple, a dict, or
`None` for the whole desktop.

```python
from deskctl import screenshot, pixel_color, color_stats, find_image, save_template
from deskctl import wait_stable, wait_change, monitors

info = screenshot(grid=100, marks=[(400, 300)])   # PNG reduced to 1280 px; returns path, region, scale
info = screenshot((100, 100, 300, 200), scale=2)  # zoomed region
pixel_color(10, 10)        # {"rgb", "hex", "hsv", "suggested_hsv": [hmin, hmax, smin, smax, vmin, vmax]}
color_stats((0, 0, 200, 200), k=3)                # dominant colours with suggested HSV ranges
save_template((132, 44, 40, 30), "icon.png")
for m in find_image("icon.png", confidence=0.8, max_results=5):
    print(m.center, m.score)
wait_stable((0, 0, 800, 600), stable_for=0.5, timeout=10)   # seconds taken, or None
```

### Finding objects by colour

```python
from deskctl import HSVRange, find_color, tune_color

red = HSVRange(170, 10, 100, 255, 100, 255)   # hue_min > hue_max wraps around 0 (reds)
for obj in find_color(red, (0, 0, 800, 600), min_area=20, merge=4):
    print(obj["center"], obj["box"], obj["area"])   # largest first
```

- HSV uses the OpenCV scale: hue 0–179, saturation and value 0–255.
  `HSVRange()` matches every colour.
- `min_area` drops blobs smaller than that many pixels (noise).
- `merge` joins blobs separated by gaps of up to that many pixels, such as the
  letters of a word, so each word gives one center.
- `tune_color(region, hsv, merge)` opens a preview with sliders to adjust the
  range by eye, and returns `(region, hsv, merge)` when you press `q`.

## Windows

A window is chosen by part of its title (case and accents ignored),
`"exe:notepad.exe"`, `"pid:1234"` or `"hwnd:0x1A2B"`.

```python
from deskctl import list_windows, find_window, focus_window, window_at, foreground_window

for w in list_windows():          # front to back
    print(w.title, w.exe, w.rect, w.integrity)
note = find_window("exe:notepad.exe")
focus_window(note)                # True once it is in front
window_at(500, 400).exe           # the window under a point
```

Also `minimize_window`, `maximize_window`, `restore_window`, `close_window`
and `move_window`. `WindowInfo.input_blocked` is `True` for windows running as
administrator, which Windows protects from input sent by normal programs.

## OCR and UI Automation

Optional extras (`pip install "deskctl[desktop]"`), imported only when used.

```python
from deskctl import ocr, uia

ocr.read_text((0, 0, 800, 600), lang="es")        # {"text", "lines": [{"text", "box", "words"}]}
ocr.find_text("Guardar", lang="es")               # case and accents ignored; boxes in screen pixels

found = uia.list_elements("exe:notepad.exe", type="Button")
button = uia.find_element("Guardar como", name="Guardar", type="Button")
uia.invoke(button)                                # pattern (works if covered) or a click
uia.set_value(uia.find_element("Guardar como", name="Nombre de archivo", type="Edit"), "nota.txt")
```

OCR uses the engine built into Windows 10/11 and its installed languages
(`ocr.available_languages()`). UI Automation reads the accessibility tree that
most apps expose; apps that draw their own interface expose little.

## Recording and replaying

```python
from deskctl import Recorder

Recorder(record=True, filename="task.csv").record_and_save(record_keys=True)  # Esc stops
Recorder(record=False, filename="task.csv").print_events()
Recorder(record=False, filename="task.csv").reproduce(iterations=3)
```

A recording is a CSV file with one row per click (left, right or middle) or
key press, with how long each key was held, so it can be read or edited by
hand. A replay moves to the exact recorded positions and keeps the original
timing: keys play on their own timeline, so a key held during a click is still
held when the click is replayed.

## The command line

```bash
deskctl info
deskctl windows --exe notepad.exe
deskctl screenshot --window "Bloc de notas" --grid 100
deskctl find-text "Guardar" --window "Bloc de notas"
deskctl click --target 1 --window "Bloc de notas" --shot
deskctl type --window "Bloc de notas" --stdin <<'EOF'
Hola
EOF
deskctl --help
```

Exit codes: 0 ok, 1 error, 2 not found or timed out, 3 refused for safety,
4 stopped with F6.

Safety built in:

- F6 stops it, also between commands, through a small background watcher
  (`deskctl guardian`). Later actions are refused until `deskctl resume`.
- It refuses input to editors and terminals, and reports administrator
  windows instead of failing silently.
- `--dry-run` checks an action without sending anything.
- Actions are logged without the typed text, in `%LOCALAPPDATA%\deskctl\actions.log`
  (or `DESKCTL_HOME`).

## Tests

```bash
python -m unittest discover -s tests -t tests
```

The suite runs offline and sends no input. Two scripts send real input and are
run by hand, when nothing else needs the screen: `tests/manual_real_input.py
[--f6]` works on a test window of its own, and `tests/manual_notepad.py` on a
Notepad it opens on a temporary file.

## Project structure

```
deskctl/
├── deskctl/
│   ├── __init__.py        # public API (loaded on first use)
│   ├── _sendinput.py      # Win32 SendInput: scan codes, buttons, cursor, held-input tracking
│   ├── actions.py         # click, hotkeys, Unicode typing, clipboard, drag, scroll
│   ├── failsafe.py        # F6 emergency stop
│   ├── macro.py           # Recorder: record and replay clicks and keys
│   ├── screen.py          # capture, screenshots, colours, template matching, waits
│   ├── windows.py         # window listing, focus and management
│   ├── ocr.py             # Windows OCR (extra "ocr")
│   ├── uia.py             # UI Automation (extra "uia")
│   ├── cli.py             # the deskctl command line
│   ├── guardian.py        # background F6 watcher used by the command line
│   └── state.py, _dpi.py, _text.py, _version.py, __main__.py
├── .claude-plugin/marketplace.json
├── plugins/desktop-control/   # Claude Code plugin: skill, references, installer
├── tests/                 # offline unit tests + manual_*.py scripts that send real input
├── LICENSE                # MIT
├── pyproject.toml
└── README.md
```

## License

[MIT](LICENSE) © Cristobal Wiechert.

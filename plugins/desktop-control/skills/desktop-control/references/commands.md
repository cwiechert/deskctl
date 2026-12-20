# deskctl command reference

Every command prints one JSON object. Success: `{"ok": true, "command": "...", ...}`.
Failure: `{"ok": false, "code": "...", "error": "...", "command": "..."}`.
Exit codes: 0 ok, 1 error, 2 not found or timeout, 3 refused for safety,
4 stopped with F6. `deskctl <command> --help` lists the options of a command.

Contents: [conventions](#conventions) · [look](#look) · [find](#find) ·
[wait](#wait) · [act](#act) · [windows](#window-actions) ·
[with the person](#with-the-person) · [state](#state-and-safety)

## Conventions

- **Coordinates**: physical pixels of the whole desktop. With several
  monitors, the ones left of or above the main one are negative. Points
  are `X Y` positionals or `X,Y` options (`--mark 120,45`).
- **Areas**: `--region LEFT TOP WIDTH HEIGHT`, `--window W` (the window's
  frame) or `--monitor N` (1 = first). Default: the whole desktop.
- **Windows (`W`)**: part of the title (case and accents ignored),
  `exe:notepad.exe`, `pid:1234` or `hwnd:0x1A2B`. The topmost match wins.
- **Boxes**: `[left, top, width, height]`; `center` is `[x, y]`.
- **Targets**: find-color, find-image, find-text, ui (and the failed
  click-text / ui-click with several matches) save their numbered results;
  `click --target N` clicks the center of result N for 120 s.
- **Files**: screenshots go to `%LOCALAPPDATA%\deskctl\shots` (the newest
  100 are kept). `--out` never overwrites an existing file without
  `--overwrite`. Git Bash paths (`/c/Users/...`) are accepted.
- **Text**: `type`, `paste`, `clipboard-set` and `ui-set` read UTF-8 text
  from stdin with `--stdin` (one final newline is dropped unless
  `--keep-newline`).

## Look

### `info`
Version, screens, cursor, foreground window, F6 state, optional features.

```json
{"ok": true, "command": "info", "version": "0.1.1",
 "python": "C:\\Users\\me\\AppData\\Local\\deskctl\\venv\\Scripts\\python.exe",
 "home": "C:\\Users\\me\\AppData\\Local\\deskctl", "screen": [0, 0, 2560, 1600],
 "monitors": [{"index": 1, "rect": [0, 0, 2560, 1600], "primary": true, "scale": 1.0}],
 "cursor": [1495, 360], "foreground": {"hwnd": 66818, "title": "...", "exe": "Code.exe", "rect": [0, 0, 2560, 1552]},
 "foreground_protected": true, "integrity": "medium", "stopped": null, "guardian": false,
 "ocr": true, "uia": true, "ocr_languages": ["en-US", "es-ES", "es-MX"]}
```

### `windows [--title T] [--exe E] [--all]`
Visible top-level windows, front to back. `--all` adds hidden and tool windows.

```json
{"ok": true, "command": "windows", "count": 1, "windows": [
  {"hwnd": 66894, "title": "Sin título: Bloc de notas", "class_name": "Notepad", "pid": 18700,
   "exe": "Notepad.exe", "exe_path": "C:\\...\\Notepad.exe", "rect": [100, 80, 1200, 800],
   "minimized": false, "maximized": false, "foreground": true, "integrity": "medium",
   "input_blocked": false, "protected": false}]}
```

`input_blocked` means the window runs as administrator: Windows blocks
deskctl's input to it. `protected` marks editors and terminals.

### `screenshot [area] [--grid PX] [--scale S] [--max-side N] [--mark X,Y]... [--no-cursor] [--out PNG [--overwrite]]`
Saves a PNG and returns its path. Read it to see it.

- The image is reduced so its long side is at most `--max-side` (1280).
  `--scale 2` zooms instead (useful with a small `--region`).
- `--grid 100` draws magenta lines every 100 screen pixels, labelled with
  screen coordinates (along the top and left edges).
- `--mark X,Y` draws a green crosshair labelled `X,Y`: check a point before
  clicking it. The cursor is a red circle.
- With `--window`, a `warning` says when another window covers it.

```json
{"ok": true, "command": "screenshot", "path": "C:\\...\\shots\\shot-20261220-133153-433.png",
 "region": [0, 0, 2560, 1600], "scale": 0.5, "size": [1280, 800], "cursor": [1495, 360]}
```

Image point (ix, iy) → screen point `(region[0] + ix / scale, region[1] + iy / scale)`.

### `pixel X Y`
Colour of one pixel and the window under it.

```json
{"ok": true, "command": "pixel", "x": 10, "y": 10, "rgb": [40, 41, 70], "hex": "#282946",
 "hsv": [119, 109, 70], "suggested_hsv": [111, 127, 49, 169, 10, 130],
 "window": {"hwnd": 2427030, "title": "...", "exe": "...", "rect": [0, 0, 2560, 1600]}}
```

HSV uses the OpenCV scale (H 0-179, S and V 0-255). `suggested_hsv` is a
range for find-color: `[HMIN, HMAX, SMIN, SMAX, VMIN, VMAX]`. Reds get
`HMIN > HMAX` (the range wraps around 0); very dark colours and greys
ignore the hue.

### `color [area] [--k N]`
The N dominant colours of an area (default 3), largest first, each with
`fraction` and `suggested_hsv`.

## Find

All find commands accept an area and `--annotate` (adds `"annotated"`:
a screenshot with the numbered boxes). They save their results as targets.
Finding nothing is not an error: `count` is 0.

### `find-text TEXT [area] [--lang es|en|...] [--exact]`
OCR with the engine built into Windows. Case and accents are ignored and
the text can be part of a word, unless `--exact` (whole words, exact case).
Phrases are matched within one line. Default language `es`; `info` lists
the installed ones.

```json
{"ok": true, "command": "find-text", "region": [0, 0, 2560, 1600], "count": 2, "matches": [
  {"id": 1, "text": "Guardar", "line": "Guardar como...", "box": [120, 186, 78, 18], "center": [159, 195]},
  {"id": 2, "text": "Guardar", "line": "Guardar", "box": [310, 186, 78, 18], "center": [349, 195]}]}
```

### `read-text [area] [--lang L] [--words]`
All the text of an area, line by line (`--words` adds each word's box).
Smaller areas read faster and better.

```json
{"ok": true, "command": "read-text", "region": [100, 100, 700, 220], "lang": "es-ES",
 "text": "Archivo Edición Ver\nGuardar como...", "lines": [
  {"text": "Archivo Edición Ver", "box": [120, 126, 250, 18]}, {"text": "Guardar como...", "box": [120, 186, 140, 18]}]}
```

### `ui [--window W] [--name N] [--type T] [--automation-id A] [--exact] [--all-types] [--offscreen] [--max N] [--depth D] [--timeout S]`
The controls of a window through UI Automation (default: the window in
front, so pass `--window`). By default only interactive types are listed:
Button, SplitButton, Edit, Document, ComboBox, CheckBox, RadioButton,
Hyperlink, MenuItem, ListItem, TabItem, TreeItem, DataItem, Slider,
Spinner. `--type` takes one or more types (`Edit,ComboBox`); `--all-types`
lists everything (texts, panes, groups).

```json
{"ok": true, "command": "ui", "window": {"hwnd": 66894, "title": "...", "exe": "Notepad.exe", "rect": [100, 80, 1200, 800]},
 "count": 2, "truncated": false, "elements": [
  {"id": 1, "name": "Guardar", "type": "Button", "automation_id": "1", "class_name": "Button",
   "box": [900, 700, 90, 30], "center": [945, 715], "enabled": true, "patterns": ["invoke"]},
  {"id": 2, "name": "Nombre de archivo:", "type": "Edit", "automation_id": "1001", "class_name": "Edit",
   "box": [300, 640, 500, 24], "center": [550, 652], "enabled": true, "patterns": ["value"], "value": "*.txt"}]}
```

`patterns` says what `ui-click`/`ui-set` can do without the mouse:
`invoke` (press), `toggle` (checkbox, with `checked`), `select` (list
item, with `selected`), `expand` (menus, combo boxes), `value` (text, with
its current `value`; password fields never show it). A `hint` appears when
the window exposes almost nothing (games, some Electron apps): use OCR.

### `find-image PNG [area] [--confidence C] [--max N | --all] [--grayscale]`
Template matching. `score` is 0-1 (default minimum 0.8). Overlapping
matches are merged. A single-colour template is compared by colour
difference and returns a `hint` to prefer find-color.

```json
{"ok": true, "command": "find-image", "region": [0, 0, 400, 300], "count": 1,
 "matches": [{"id": 1, "box": [139, 49, 40, 30], "center": [159, 64], "score": 1.0}]}
```

### `find-color --hsv HMIN HMAX SMIN SMAX VMIN VMAX [area] [--merge PX] [--min-area PX2] [--max N]`
Objects of a colour, largest first (default 20). `--merge 4` joins blobs
closer than 4 px (one result per word instead of per letter).
`--min-area` ignores noise.

```json
{"ok": true, "command": "find-color", "region": [0, 0, 800, 600], "count": 14, "matches": [
  {"id": 1, "box": [301, 59, 178, 25], "center": [395, 70], "area": 3874.5}]}
```

### `save-template [area] --out PNG [--overwrite]`
Saves an area (usually a small `--region`) as a template for find-image.

## Wait

All waits return `{"waited": seconds, "match": {...}}` (or `"gone": true`
with `--gone`) and fail with code `timeout` (exit 2). `--timeout` defaults
to 30 s, at most 120 s.

| Command | Waits for |
|---|---|
| `wait-window W [--gone]` | a window to open (or close) |
| `wait-text TEXT [area] [--lang] [--exact] [--gone]` | a text (OCR, every 0.5 s) |
| `wait-image PNG [area] [--confidence C] [--gone]` | an image |
| `wait-color --hsv ... [area] [--merge] [--min-area] [--gone]` | a colour |
| `wait-stable [area] [--for S] [--threshold F]` | the area to stop changing for S seconds (0.5) |
| `wait-change [area] [--threshold F]` | the area to change |

`--threshold` is the share of pixels that must change (wait-change, 0.005)
or that may change while still counting as stable (wait-stable, 0.002).

## Act

Every action checks first, and refuses if: deskctl is stopped (F6), the
window that would get the input is an editor or terminal (`protected`),
it runs as administrator (`elevated`) or, with `--window`, the point is
not on that window (`outside_window`). Common options:

- `--window W`: focus W first and check the action lands on it.
- `--shot`: afterwards, wait up to `--settle` seconds (2) for the screen to
  settle and add `"shot"` (a full screenshot) to the result.
- `--dry-run`: run every check, send nothing.
- `--allow-protected`: allow input to editors and terminals (only when the
  person asked for it).

### `click X Y | --target N [--button left|right|middle] [--double] [--clicks N] [--mods ctrl,shift] [--speed fast|instant]`
Moves in a straight line (0.15 s, so hover effects work; `instant` jumps)
and clicks. `--mods` holds keys during the click (Ctrl+click, Shift+click).

```json
{"ok": true, "command": "click", "point": [945, 715], "button": "left", "clicks": 1,
 "window": {"hwnd": 66894, "title": "...", "exe": "Notepad.exe", "rect": [100, 80, 1200, 800]}}
```

### `click-text TEXT [area] [--lang L] [--exact] [--nth N] [mouse options]`
OCR, then a click on the match. With several matches it fails with code
`ambiguous` and lists them (also saved as targets): repeat with `--nth N`.

### `ui-click [--name N] [--type T] [--automation-id A] [--exact] [--nth N] [--mouse]`
Presses a control: uses its UI Automation pattern (works even if covered;
`method` says which: invoke, toggle, select, expand, collapse) or a mouse
click when it has none or with `--mouse`. If the app does not return
within 8 s (the button opened a modal dialog), the result has a `note`.
Several matches: an exact name match wins; otherwise `ambiguous`.

### `ui-set [--name N] [--type T] [...] --value TEXT | --stdin`
Replaces the text of a field: through its ValuePattern (`method: value`)
or, if it has none, focus + Ctrl+A + typing (`type`, or `paste` for long
text).

### `move X Y [--speed fast|instant]`, `drag X1 Y1 X2 Y2 [--via X,Y]... [--button B] [--mods KEYS] [--duration S]`
`drag` presses at the start, moves through the `--via` points and releases
at the end (drop targets may be another window; they are checked too).

### `scroll up|down|left|right [AMOUNT] [--at X,Y]`
Wheel notches (default 3) over `--at`, the center of `--window`, or the
cursor. The wheel goes to the window under that point.

### `key KEYS [KEYS...] [--times N] [--hold S] [--interval S]`
Keys and shortcuts joined with `+`: `enter`, `esc`, `tab`, `ctrl+s`,
`alt+f4`, `ctrl+shift+esc`, `win+r`. Several are pressed in order
(`deskctl key ctrl+a ctrl+c`). `--hold 2` holds the last key 2 s with
auto-repeat. Names: letters, digits, `f1`-`f24`, `space`, `enter`, `esc`,
`tab`, `backspace`, `delete`, `insert`, `home`, `end`, `pageup`,
`pagedown`, arrows (`up`...), `shift`, `ctrl`, `alt`, `win`, the right-hand
`shift_r`, `ctrl_r`, `alt_r`, `menu`, `capslock`, `printscreen`, keypad
`num0`-`num9`, `numadd`, `numenter`... Symbols (`-`, `/`, `@`) are typed
with `type`, not `key`. `win+...` shortcuts are allowed while an editor is
in front, since Windows itself handles them.

### `type TEXT | --stdin [--interval S]`
Types any Unicode text whatever the keyboard layout (ñ, accents, emoji);
`\n` is Enter and `\t` is Tab. The result has only the character count.
Some apps that read raw input (games, remote desktops) ignore it: use
`paste`.

### `paste TEXT | --stdin [--no-restore]`
Puts the text on the clipboard, presses Ctrl+V and restores the previous
clipboard text (images on the clipboard are not kept). Faster for long
text.

### `clipboard-get`, `clipboard-set TEXT | --stdin`
Read or replace the clipboard text. The clipboard can hold private data.

## Window actions

### `focus W`
Brings W to the front (restoring it if minimized) and returns its info.
Fails with `focus_failed` when Windows refuses: ask the person to click it.

### `window minimize|maximize|restore|close|move W [--to LEFT TOP] [--size WIDTH HEIGHT]`
`close` asks the app to close (it may ask to save); closing editors and
terminals is refused without `--allow-protected`. `move` places the
visible frame at `--to` and optionally resizes it.

## With the person

These wait for the person (Claude's command times out after 2 minutes by
default; tell them what to do first).

- `pick-point [--timeout S]`: they point with the mouse and press Shift.
  Returns `x`, `y`, the window and the colour there.
- `pick-region [--timeout S]`: they press Shift at two opposite corners.
  Returns `region`.
- `tune-color [--region ...] [--hsv ...] [--merge PX]`: opens sliders to
  tune an HSV range on a live preview; they press `q` to finish. Returns
  `region`, `hsv` and `merge` for find-color.
- `record CSV [--keys]`: records their clicks (and keys with `--keys`) until
  Esc. `print-macro CSV` shows it; `replay CSV [--iterations N]` plays it
  (checked like any action).

## State and safety

- `resume`: allow actions again after F6. Only when the person says so.
- `guardian [--status | --stop]`: the background F6 watcher. Actions start
  it automatically; it exits after 15 minutes without deskctl activity.
- `%LOCALAPPDATA%\deskctl\actions.log`: one JSON line per action (typed
  text and values are never logged).
- `DESKCTL_HOME` changes the state folder.

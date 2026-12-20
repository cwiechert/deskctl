# deskctl recipes

Each recipe is a sequence of single deskctl calls (one per Bash call).
`W` stands for the window (`"Bloc de notas"`, `exe:excel.exe`...).

## Open an app and write in it

```bash
cmd //c start "" notepad                 # or PowerShell: Start-Process notepad
deskctl wait-window exe:notepad.exe
deskctl focus exe:notepad.exe
deskctl type --window exe:notepad.exe --shot --stdin <<'EOF'
Lista de compras:
- pan
- café
EOF
```

Read the `shot` to confirm the text is there. Apps from the Start menu
without a known command: `deskctl key win+s`, `deskctl type "nombre de la app"`
(the Start menu is not a protected window), `deskctl key enter`.

## Save a file (Save As dialog)

```bash
deskctl key ctrl+s --window W
deskctl wait-window "Guardar como"          # English Windows: "Save As"
deskctl ui --window "Guardar como" --type Edit
deskctl ui-set --window "Guardar como" --name "Nombre de archivo" --type Edit --value "C:/Users/me/Documents/nota.txt"
deskctl ui-click --window "Guardar como" --name "Guardar" --type Button --shot
```

If the file exists, a confirmation dialog appears: show it to the person
before answering. To close without saving, the dialog's buttons are "No
guardar" / "Don't save": confirm with the person first.

## Fill in a form

1. `deskctl ui --window W` to see the fields (`Edit`, `ComboBox`,
   `CheckBox`) with their names and current `value`.
2. For each field: `deskctl ui-set --window W --name "Correo" --value "..."`.
   Without names (custom UIs): click the field, `key ctrl+a`, `type`.
   `key tab` moves to the next field in most forms.
3. Checkboxes: `deskctl ui-click --window W --name "Acepto"` (toggles; the
   element's `checked` shows the state). Combo boxes: `ui-click` expands
   it, then `ui-click` the `ListItem`, or `type` the first letters and `key enter`.
4. Take a screenshot and show the person what will be sent. Submit only
   after they confirm.

## Menus and ribbons

- Keyboard first: `deskctl key alt` shows the access keys in most apps
  (ribbons show letters), then press them: `deskctl key alt+a` (Archivo).
- `deskctl ui --window W --type MenuItem` lists the visible menu items;
  `ui-click` on a closed menu expands it, then list again.
- Context menu: `deskctl click X Y --button right --window W`, then
  `deskctl ui --type MenuItem` (the popup is a separate window of the
  same app; `ui` without `--window` uses the one in front).

## Wait for something instead of sleeping

| Situation | Command |
|---|---|
| A window opens / closes | `wait-window "Título"` / `wait-window "Título" --gone` |
| A text appears ("Listo", "Completed") | `wait-text "Listo" --window W --timeout 60` |
| A spinner or progress image disappears | `wait-image spinner.png --gone` |
| The app finished redrawing after a click | `wait-stable --window W` (or `--shot` on the action) |
| Something must change (e.g. a list refreshes) | `wait-change --region L T W H` |

Longer than 120 s: loop with several `wait-*` calls, or write a script.

## Find things by colour

1. Point at the thing: `deskctl screenshot --grid 100`, then `deskctl pixel X Y`
   on it (or the person uses `deskctl pick-point`).
2. Use its `suggested_hsv`: `deskctl find-color --hsv 0 10 120 255 120 255 --window W --annotate`.
3. Too many matches: add `--min-area 50`, narrow `--region`, or tighten the
   range. Letters of one word split apart: `--merge 4`. For hard cases the
   person can tune the range with sliders: `deskctl tune-color --region ...`.

## Find an icon or picture

```bash
deskctl screenshot --region 0 0 400 300 --scale 2 --grid 20   # locate it precisely
deskctl save-template --region 132 44 40 30 --out "C:/Users/me/deskctl/icono.png"
deskctl find-image "C:/Users/me/deskctl/icono.png" --all --annotate
deskctl click --target 1 --window W
```

Templates break when the theme, zoom or DPI changes: prefer `ui` and
`find-text` when they work. Keep templates small and distinctive.

## Spreadsheets and grids

- Navigate with keys: `ctrl+home`, arrows, `ctrl+down` (end of data),
  `ctrl+g` (Go to, in Excel).
- Paste many cells at once: tab-separated columns and newline-separated
  rows through `deskctl paste --window W --stdin`.
- Read cells: select them, `deskctl key ctrl+c --window W`, then
  `deskctl clipboard-get` (tab-separated text).

## Copy text out of an app

`deskctl key ctrl+a ctrl+c --window W` then `deskctl clipboard-get`. When
copying is not possible, `deskctl read-text --window W` (OCR; check
numbers and names, OCR can misread them).

## Record and replay what the person does

1. `deskctl record C:/Users/me/deskctl/tarea.csv --keys`: tell the person to
   do the task once and press Esc.
2. `deskctl print-macro C:/Users/me/deskctl/tarea.csv` to review the events.
3. `deskctl replay C:/Users/me/deskctl/tarea.csv --iterations 3`: positions
   are absolute, so the windows must be where they were when recording.

## Long or repetitive tasks: a script

When the task needs dozens of steps or a loop, write a script from
`script_template.py` (next to this file) and run it with the `python` shown
by `deskctl info` (the venv where deskctl is installed):

```bash
"C:/Users/me/AppData/Local/deskctl/venv/Scripts/python.exe" "C:/Users/me/deskctl/procesar_filas.py"
```

The template arms F6 and refuses to start when deskctl is stopped. Test it
first on a few items.

## Common problems

| Problem | What to do |
|---|---|
| `protected` | The input would reach VS Code or a terminal (usually the one Claude runs in). Pass `--window` with the target app, or `deskctl focus` it first. |
| `focus_failed` | Windows blocks stealing the focus in some cases: ask the person to click on the window once. |
| `elevated` | The app runs as administrator; Windows blocks input from normal programs. The person does that step (or runs VS Code as administrator, not recommended). |
| UAC prompt, lock screen, Ctrl+Alt+Del screen | Secure desktop: nothing can be sent or captured. Ask the person. Win+L cannot be sent. |
| `type` produces nothing (games, remote desktops, some Java apps) | Use `paste`, or `key` for single keys. |
| `ui` lists almost nothing | The app draws its own UI (games, some Electron apps like VS Code). Use `find-text`, `find-image` or coordinates. |
| OCR misreads | Read a smaller `--region`, try `--lang en` for English UIs, check against a zoomed screenshot. |
| Clicked the wrong place | Coordinates came from a reduced screenshot: convert with `scale`, zoom in (`--scale 2`), confirm with `--mark X,Y`. |
| A text argument starting with `/` became a path | Git Bash converts it: use `--stdin` with a heredoc. |
| Non-ASCII text from PowerShell arrives as `?` | Use the Bash tool for `--stdin`, or pass it as an argument. |
| `stopped` | The person pressed F6: ask before `deskctl resume`. |

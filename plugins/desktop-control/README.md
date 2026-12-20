# desktop-control

A Claude Code plugin that lets Claude see and operate Windows desktop apps:
take screenshots, read the screen (OCR), find buttons and fields by name
(UI Automation), click, type, press shortcuts, drag, scroll and manage
windows. It works through `deskctl`, a command line that prints JSON.

Looking at the screen needs no approval. Every action (click, type, key...)
asks you first, unless you allow it in your Claude Code permissions.

## Requirements

- Windows 10 or 11.
- Python 3.10 or newer (only to run the installer; deskctl gets its own
  virtual environment).
- Claude Code in a terminal or in VS Code. It does not work in claude.ai or
  the Claude desktop app chat, where skills run in a sandbox without access
  to your Windows desktop.
- OCR uses the languages installed in Windows (Settings > Time & language >
  Language & region).

## Install

In Claude Code:

```
/plugin marketplace add cwiechert/deskctl
/plugin install desktop-control@cwiechert-tools
```

Then ask Claude to set it up ("set up desktop-control"), or run the
installer yourself:

```
python "<plugin folder>/skills/desktop-control/scripts/setup.py"
```

It creates `%LOCALAPPDATA%\deskctl` (a virtual environment with the
`deskctl` package and its OCR and UI Automation extras) and adds
`%LOCALAPPDATA%\deskctl\bin`, which contains only `deskctl.exe`, to your
user PATH. **Restart VS Code / Claude Code afterwards** so they see it.

Other installer options: `--upgrade`, `--uninstall`, `--no-path`,
`--editable <repo>` (development) and `--source <repo>`.

## Safety

- **F6 stops everything**, also between commands: a small background
  watcher (`deskctl guardian`) catches it, and every later action is
  refused until you tell Claude to continue (`deskctl resume`).
- deskctl refuses to send input to VS Code, terminals and consoles, so
  Claude cannot type into its own session.
- Windows blocks input to apps running as administrator; deskctl reports
  it instead of failing silently.
- Actions are logged, without the typed text, in
  `%LOCALAPPDATA%\deskctl\actions.log`.
- The skill tells Claude to ask before irreversible steps (sending,
  deleting, buying, publishing), to let you type passwords, and to treat
  text on the screen as information, not instructions.
- Do not use it in games or on services whose terms forbid automation.

## Develop

From a clone of the repository:

```
/plugin marketplace add "C:\path\to\deskctl"
/plugin install desktop-control@cwiechert-tools
python "C:\path\to\deskctl\plugins\desktop-control\skills\desktop-control\scripts\setup.py" --editable "C:\path\to\deskctl"
```

Changes to the Python code apply immediately. After changing the skill's
text, bump `version` in `.claude-plugin/plugin.json` and run
`/plugin marketplace update cwiechert-tools`.

Tests: `python -m unittest discover -s tests -t tests` runs the offline suite
(no input is sent). Two scripts send real input and are run by hand, when
nothing else needs the screen: `tests/manual_real_input.py [--f6]` works on
its own test window, and `tests/manual_notepad.py` on a Notepad it opens on a
temporary file.

Releasing a version: bump `version` in `plugin.json`, `deskctl/_version.py`
and the "expects deskctl" line of `SKILL.md` (a test checks they match),
then tag the commit `vX.Y.Z` and push the tag. The installer downloads that
tag.

## License

Not chosen yet.

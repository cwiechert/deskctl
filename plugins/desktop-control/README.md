# desktop-control

A Claude Code plugin that lets Claude see and operate Windows desktop apps:
take screenshots, read the screen (OCR), find buttons and fields by name
(UI Automation), click, type, press shortcuts, drag, scroll and manage
windows. It works through `deskctl`, a command line that prints JSON.

Looking at the screen needs no approval. Every action (click, type, key...)
asks you first, unless you allow it in your Claude Code permissions.

## Requirements

- Windows 10 or 11.
- Python 3.10 or newer. The installer builds deskctl's virtual environment
  on this Python, so keep it installed after setup.
- Claude Code in a terminal or in VS Code. It does not work in claude.ai or
  the Claude desktop app chat, where skills run in a sandbox without access
  to your Windows desktop.
- OCR uses the languages installed in Windows (Settings > Time & language >
  Language & region).

## Install

### 1. Add the plugin

Choose one of the two ways.

**In a terminal** (PowerShell, cmd or Git Bash), with Claude Code installed:

```
claude plugin marketplace add cwiechert/deskctl
claude plugin install desktop-control@cwiechert-tools
```

If the terminal does not know the `claude` command (for example, when you
only have the VS Code extension), use the other way.

**In Claude Code's chat** (VS Code panel or the `claude` terminal app):

1. Send `/plugin` on its own. Typing the whole command
   (`/plugin marketplace add ...`) in the VS Code panel does not run it.
2. In the dialog that opens, add the marketplace `cwiechert/deskctl`.
3. Install the plugin `desktop-control` from the `cwiechert-tools`
   marketplace.

### 2. Install deskctl

Restart Claude Code (in VS Code: *Developer: Reload Window*), open a new
conversation and ask Claude:

```
set up desktop-control
```

Claude runs the plugin's installer, `scripts/setup.py`, after asking you. The
installer creates `%LOCALAPPDATA%\deskctl` (a virtual environment with the
`deskctl` package and its OCR and UI Automation extras) and adds
`%LOCALAPPDATA%\deskctl\bin`, which contains only `deskctl.exe`, to your
user PATH. It downloads deskctl from this repository's GitHub release tag,
so it needs internet access once.

### 3. Restart again

**Close every VS Code window** (or the terminal running Claude Code) and open
it again, so that it picks up the new PATH; reloading the window is not
enough this time. Until then Claude calls deskctl by its full path. Then try
it out: "look at my screen and tell me which windows are open".

Installer options: `--upgrade`, `--uninstall`, `--no-path`,
`--editable <repo>` (development) and `--source <repo>`.

## Update

```
claude plugin marketplace update cwiechert-tools
claude plugin update desktop-control@cwiechert-tools
```

Restart Claude Code. The next time Claude uses the skill, it sees that
deskctl is older than the plugin expects and offers to upgrade it
(`setup.py --upgrade`).

## Uninstall

First ask Claude to "uninstall desktop-control". It runs `setup.py
--uninstall`, which stops the F6 watcher, deletes the virtual environment and
`deskctl.exe`, and takes them off your PATH. Screenshots and the action log
stay in `%LOCALAPPDATA%\deskctl`; delete that folder to remove them too.
Then remove the plugin:

```
claude plugin uninstall desktop-control@cwiechert-tools
claude plugin marketplace remove cwiechert-tools
```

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
claude plugin marketplace add "C:\path\to\deskctl"
claude plugin install desktop-control@cwiechert-tools
python "C:\path\to\deskctl\plugins\desktop-control\skills\desktop-control\scripts\setup.py" --editable "C:\path\to\deskctl"
```

Run these in a terminal. In the `/plugin` dialog, type the folder path
without quotes. The local marketplace and the GitHub one have the same name,
`cwiechert-tools`: remove one (`claude plugin marketplace remove
cwiechert-tools`) before adding the other.

Changes to the Python code apply immediately. After changing the skill's
text, bump `version` in `.claude-plugin/plugin.json` and run
`claude plugin marketplace update cwiechert-tools`.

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

[MIT](../../LICENSE) © Cristobal Wiechert.

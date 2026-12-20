#!/usr/bin/env python3
"""Installs deskctl, the command line the desktop-control skill uses.

Creates %LOCALAPPDATA%\\deskctl\\venv, installs ``deskctl[desktop]`` in it,
copies deskctl.exe to %LOCALAPPDATA%\\deskctl\\bin and adds that folder to the
user PATH (the folder holds only deskctl.exe, so it shadows no other
program).  Needs only the standard library: any Python 3.10+ can run it.

    python setup.py                 install the version this skill expects (from GitHub)
    python setup.py --upgrade       reinstall or update it
    python setup.py --editable DIR  for development: your clone of the repo, editable
    python setup.py --source DIR    a local copy of the repo (not editable)
    python setup.py --no-path       do not touch PATH
    python setup.py --uninstall     remove the venv, deskctl.exe and the PATH entry

After the first install, restart VS Code / Claude Code so they see the new PATH.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional, Tuple

EXPECTED_VERSION = "0.1.1"
REPO = "https://github.com/cwiechert/deskctl"
PACKAGE = "deskctl"
EXTRAS = "desktop"
GUARDIAN_PID = "guardian.pid"    # deskctl.state.guardian_pid_file(), in state_home()
GUARDIAN_QUIT = "guardian.quit"  # deskctl.state.guardian_quit_file()


# ── PATH editing (pure functions, tested without touching the registry) ─────
def _norm(entry: str) -> str:
    return os.path.normcase(os.path.normpath(os.path.expandvars(entry.strip().strip('"')))).rstrip("\\/")


def path_contains(path_value: str, folder: str) -> bool:
    """Whether *folder* is already one of the entries of *path_value*."""
    target = _norm(folder)
    return any(_norm(part) == target for part in path_value.split(";") if part.strip())


def add_to_path(path_value: str, folder: str) -> Optional[str]:
    """*path_value* with *folder* appended, or ``None`` if it is already there."""
    if path_contains(path_value, folder):
        return None
    if not path_value.strip():
        return folder
    return path_value.rstrip(";") + ";" + folder


def remove_from_path(path_value: str, folder: str) -> Optional[str]:
    """*path_value* without *folder*, or ``None`` if it was not there."""
    target = _norm(folder)
    parts = path_value.split(";")
    kept = [p for p in parts if not (p.strip() and _norm(p) == target)]
    if len(kept) == len(parts):
        return None
    return ";".join(kept)


class UserEnvironment:
    """HKCU\\Environment, where Windows keeps the user's PATH."""

    KEY = "Environment"

    def read_path(self) -> Tuple[str, int]:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.KEY) as key:
            try:
                value, kind = winreg.QueryValueEx(key, "Path")
            except FileNotFoundError:
                return "", winreg.REG_EXPAND_SZ
        return value, kind

    def write_path(self, value: str, kind: int) -> None:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, "Path", 0, kind, value)
        self.broadcast()

    @staticmethod
    def broadcast() -> None:
        """Tells running programs (Explorer) that the environment changed."""
        import ctypes

        result = ctypes.c_ulong()
        ctypes.windll.user32.SendMessageTimeoutW(
            0xFFFF, 0x001A, 0, "Environment", 0x0002, 5000, ctypes.byref(result)
        )  # HWND_BROADCAST, WM_SETTINGCHANGE, SMTO_ABORTIFHUNG


def ensure_on_path(folder: str, env=None) -> bool:
    """Adds *folder* to the user PATH; returns ``True`` if it changed it."""
    env = env or UserEnvironment()
    value, kind = env.read_path()
    updated = add_to_path(value, folder)
    if updated is None:
        return False
    env.write_path(updated, kind)
    return True


def drop_from_path(folder: str, env=None) -> bool:
    """Removes *folder* from the user PATH; returns ``True`` if it changed it."""
    env = env or UserEnvironment()
    value, kind = env.read_path()
    updated = remove_from_path(value, folder)
    if updated is None:
        return False
    env.write_path(updated, kind)
    return True


# ── Install ──────────────────────────────────────────────────────────────────
def default_home() -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return Path(base) / "deskctl"


def state_home() -> Path:
    """Where deskctl keeps screenshots and its log (deskctl.state.home())."""
    custom = os.environ.get("DESKCTL_HOME")
    return Path(custom) if custom else default_home()


def expected_version() -> str:
    """The plugin's version (plugin.json), which is the git tag installed."""
    manifest = Path(__file__).resolve().parents[3] / ".claude-plugin" / "plugin.json"
    try:
        return json.loads(manifest.read_text(encoding="utf-8"))["version"]
    except (OSError, ValueError, KeyError):
        return EXPECTED_VERSION


def _run(command, **kwargs) -> None:
    print("+ " + " ".join(f'"{c}"' if " " in str(c) else str(c) for c in command), flush=True)
    subprocess.run([str(c) for c in command], check=True, **kwargs)


def _requirement(args) -> Tuple[list, str]:
    """pip arguments for what to install, and a description of it."""
    if args.editable:
        folder = Path(args.editable).resolve()
        return ["-e", f"{folder}[{EXTRAS}]"], f"editable install of {folder}"
    if args.source:
        folder = Path(args.source).resolve()
        return [f"{folder}[{EXTRAS}]"], f"local copy of {folder}"
    version = expected_version()
    url = f"{REPO}/archive/refs/tags/v{version}.zip"
    return [f"{PACKAGE}[{EXTRAS}] @ {url}"], f"version {version} from GitHub"


def install(args) -> int:
    home = Path(args.home) if args.home else default_home()
    venv = home / "venv"
    bin_dir = home / "bin"
    python = venv / "Scripts" / "python.exe"
    requirement, what = _requirement(args)

    print(f"Installing deskctl ({what}) in {home}", flush=True)
    if not python.exists():
        _run([sys.executable, "-m", "venv", venv])
    pip = [python, "-m", "pip", "install", "--disable-pip-version-check"]
    if args.upgrade:
        pip.append("--upgrade")
    if args.source and args.upgrade:
        pip.append("--force-reinstall")  # same version number, new code
    _run(pip + requirement)

    launcher = venv / "Scripts" / "deskctl.exe"
    if not launcher.exists():
        print(f"ERROR: {launcher} was not created by the install.", file=sys.stderr)
        return 1
    bin_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(launcher, bin_dir / "deskctl.exe")

    changed = False
    if not args.no_path:
        changed = ensure_on_path(str(bin_dir))
    print(flush=True)
    result = subprocess.run([str(bin_dir / "deskctl.exe"), "info"], capture_output=True, text=True,
                            encoding="utf-8", errors="replace")
    print(result.stdout.strip() or result.stderr.strip())
    print()
    print(f"deskctl: {bin_dir / 'deskctl.exe'}")
    if args.no_path:
        print("PATH not changed (--no-path): call deskctl with the full path above.")
    elif changed:
        print(f"Added {bin_dir} to your user PATH.")
        print("Restart VS Code / Claude Code (close every window) so they see it.")
    else:
        print(f"{bin_dir} was already on your user PATH.")
    found = shutil.which("deskctl")
    if found and _norm(os.path.dirname(found)) != _norm(str(bin_dir)):
        print(f"Note: another deskctl comes first on PATH right now: {found}")
    return 0 if result.returncode == 0 else 1


def stop_guardian(folder: Optional[Path] = None, timeout: float = 10.0) -> bool:
    """Asks a running F6 guardian to exit and waits until it has.

    The guardian runs the venv's pythonw.exe for up to 15 minutes after the
    last deskctl command, and Windows does not delete a running program.
    Returns ``True`` if one was running.
    """
    folder = folder or state_home()
    pid_file = folder / GUARDIAN_PID
    try:
        alive = time.time() - pid_file.stat().st_mtime < 5  # the heartbeat test deskctl uses
    except OSError:
        return False
    if not alive:
        return False
    (folder / GUARDIAN_QUIT).touch()
    deadline = time.monotonic() + timeout
    while pid_file.exists() and time.monotonic() < deadline:
        time.sleep(0.2)
    return True


def remove_folder(folder: Path, attempts: int = 20, wait: float = 0.5) -> None:
    """shutil.rmtree, retried while a program that is closing still holds a file."""
    for attempt in range(attempts):
        try:
            shutil.rmtree(folder)
            return
        except FileNotFoundError:
            return
        except PermissionError:
            if attempt + 1 == attempts:
                raise
            time.sleep(wait)


def uninstall(args) -> int:
    home = Path(args.home) if args.home else default_home()
    bin_dir = home / "bin"
    if stop_guardian():
        print("Stopped the F6 guardian.")
    if not args.no_path and drop_from_path(str(bin_dir)):
        print(f"Removed {bin_dir} from your user PATH.")
    for folder in (home / "venv", bin_dir):
        if folder.exists():
            try:
                remove_folder(folder)
            except PermissionError as exc:
                print(f"ERROR: could not delete {folder}: {exc}", file=sys.stderr)
                print("A program from it is still running, such as a deskctl command. Close it "
                      "(or sign out of Windows and back in) and run --uninstall again.", file=sys.stderr)
                return 1
            print(f"Deleted {folder}")
    print(f"Screenshots and the action log stay in {state_home()}; delete that folder to remove them too.")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Install deskctl for the desktop-control skill.")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--editable", metavar="DIR", help="install this clone of the repo in editable mode")
    source.add_argument("--source", metavar="DIR", help="install a local copy of the repo")
    parser.add_argument("--upgrade", action="store_true", help="reinstall or update")
    parser.add_argument("--uninstall", action="store_true", help="remove deskctl")
    parser.add_argument("--no-path", action="store_true", help="do not change the user PATH")
    parser.add_argument("--home", help="folder for the venv and bin (default %%LOCALAPPDATA%%\\deskctl); "
                        "screenshots and the log stay in %%LOCALAPPDATA%%\\deskctl, or DESKCTL_HOME if set")
    args = parser.parse_args(argv)

    if sys.platform != "win32":
        print("deskctl works only on Windows.", file=sys.stderr)
        return 1
    if sys.version_info < (3, 10):
        print("deskctl needs Python 3.10 or newer.", file=sys.stderr)
        return 1
    try:
        return uninstall(args) if args.uninstall else install(args)
    except subprocess.CalledProcessError as exc:
        print(f"ERROR: the command failed with exit code {exc.returncode}.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

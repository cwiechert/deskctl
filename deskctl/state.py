"""Where deskctl keeps its state: screenshots, targets, the STOP flag and logs.

The folder is ``%LOCALAPPDATA%\\deskctl`` unless the ``DESKCTL_HOME``
environment variable points elsewhere (the tests use that).
"""

import os
import time
from pathlib import Path


def home() -> Path:
    """The state folder (created on first use)."""
    base = os.environ.get("DESKCTL_HOME")
    if not base:
        root = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        base = os.path.join(root, "deskctl")
    path = Path(base)
    path.mkdir(parents=True, exist_ok=True)
    return path


def shots_dir() -> Path:
    """Folder for screenshots taken by ``screen.screenshot``."""
    path = home() / "shots"
    path.mkdir(exist_ok=True)
    return path


def stop_file() -> Path:
    """Exists while deskctl is stopped (F6 was pressed); ``resume`` removes it."""
    return home() / "STOP"


def targets_file() -> Path:
    """Results of the last find-* / ui command, for ``--target N``."""
    return home() / "targets.json"


def log_file() -> Path:
    """JSON-lines log of the actions deskctl performed."""
    return home() / "actions.log"


def guardian_pid_file() -> Path:
    """PID of the running guardian (F6 watcher)."""
    return home() / "guardian.pid"


def guardian_quit_file() -> Path:
    """Created to ask the guardian to exit."""
    return home() / "guardian.quit"


def activity_file() -> Path:
    """Touched by every deskctl command; the guardian exits when it goes stale."""
    return home() / "activity"


def touch_activity() -> None:
    """Marks deskctl as in use now."""
    path = activity_file()
    try:
        path.touch()
        now = time.time()
        os.utime(path, (now, now))
    except OSError:
        pass

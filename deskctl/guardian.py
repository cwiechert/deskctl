"""F6 guardian for deskctl.

A small background process (``pythonw -m deskctl.guardian``) that watches
for a physical F6 press *between* deskctl commands and then creates the
STOP file, so every later deskctl action is refused until ``deskctl
resume``.  (While a command runs, the command's own failsafe also stops it
on F6.)

deskctl starts it on demand.  It exits after 15 minutes without deskctl
activity, when ``deskctl guardian --stop`` asks, or when a newer guardian
replaces it.  It imports only pynput, not OpenCV, to stay small.
"""

import json
import os
import sys
import time

from pynput import keyboard

from . import state

IDLE_LIMIT = 15 * 60   # seconds without deskctl activity before exiting
HEARTBEAT = 1.0        # seconds between heartbeats (pid file mtime)
STOP_KEY = keyboard.Key.f6

_LLKHF_INJECTED = 0x10


def _ignore_injected(msg, data) -> bool:
    """Only physical key presses reach the callback (as in failsafe.py)."""
    return not (data.flags & _LLKHF_INJECTED)


def write_stop(by: str) -> None:
    """Creates the STOP file (deskctl refuses actions while it exists)."""
    payload = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "by": by}
    try:
        state.stop_file().write_text(json.dumps(payload), encoding="utf-8")
    except OSError:
        pass


def _idle_seconds() -> float:
    try:
        return time.time() - state.activity_file().stat().st_mtime
    except OSError:
        return float("inf")


def main() -> int:
    pid_path = state.guardian_pid_file()
    quit_path = state.guardian_quit_file()
    try:
        quit_path.unlink()
    except FileNotFoundError:
        pass
    me = str(os.getpid())
    pid_path.write_text(me, encoding="utf-8")

    def on_press(key):
        if key == STOP_KEY:
            write_stop("guardian")

    listener = keyboard.Listener(on_press=on_press, win32_event_filter=_ignore_injected)
    listener.daemon = True
    listener.start()
    try:
        while True:
            time.sleep(HEARTBEAT)
            if quit_path.exists():
                try:
                    quit_path.unlink()
                except OSError:
                    pass
                break
            try:
                if pid_path.read_text(encoding="utf-8").strip() != me:
                    break  # another guardian took over
            except OSError:
                break
            if _idle_seconds() > IDLE_LIMIT:
                break
            try:
                os.utime(pid_path)  # heartbeat: deskctl checks this mtime
            except OSError:
                break
    finally:
        listener.stop()
        try:
            if pid_path.read_text(encoding="utf-8").strip() == me:
                pid_path.unlink()
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())

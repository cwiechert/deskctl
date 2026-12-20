"""Emergency stop: a physical press of F6 ends the process at once."""

import logging
import os
from typing import Callable, Optional

from pynput import keyboard

from . import _sendinput as _si

__all__ = ["enable_failsafe", "ignore_injected"]

logger = logging.getLogger(__name__)

_LLKHF_INJECTED = 0x10
_listener: Optional[keyboard.Listener] = None


def ignore_injected(msg, data) -> bool:
    """pynput ``win32_event_filter`` that drops key events injected by software.

    Returning ``False`` keeps the event from reaching the listener callbacks
    (it still reaches the other applications).
    """
    return not (data.flags & _LLKHF_INJECTED)


def enable_failsafe(
    key: keyboard.Key = keyboard.Key.f6,
    on_trigger: Optional[Callable[[], None]] = None,
    exit_code: int = 1,
) -> None:
    """Ends the process as soon as the person presses *key* (default F6).

    Runs in a daemon thread, so it works even while the main thread is busy.
    Every key or mouse button deskctl is holding is released before the
    process exits, so nothing stays stuck.  Only a physical press counts:
    presses injected by software are ignored.  Calling it again does nothing.

    Args:
        key: The key that stops the process.
        on_trigger: Optional callable run just before exiting, after the
            inputs are released.  Errors in it are logged and ignored.
        exit_code: Exit code of the process on an emergency stop.
    """
    global _listener
    if _listener is not None:
        return

    def on_press(pressed):
        if pressed == key:
            logger.warning("EMERGENCY STOP (%s): ending the process.", key)
            _si.release_all(final=True)
            if on_trigger is not None:
                try:
                    on_trigger()
                except Exception:
                    logger.exception("on_trigger failed during the emergency stop.")
            os._exit(exit_code)

    _listener = keyboard.Listener(on_press=on_press, win32_event_filter=ignore_injected)
    _listener.daemon = True
    _listener.start()
    logger.info("Failsafe enabled: press %s to stop.", key)

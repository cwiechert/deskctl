"""Shared helpers: every test that could send input records it instead."""

import os
import shutil
import tempfile
import unittest
from unittest import mock

import deskctl  # noqa: F401  (sets DPI awareness first)
from deskctl import _sendinput as si
from deskctl import actions, windows

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class NoInputTestCase(unittest.TestCase):
    """Replaces every Win32 input call with recorders.

    ``self.keys``: ``(scan, key_up, extended)`` tuples.
    ``self.mouse``: ``(flags, data)`` tuples.
    ``self.unicode``: ``(unit, key_up)`` tuples from KEYEVENTF_UNICODE input.
    ``self.cursor``: positions given to SetCursorPos.
    """

    def setUp(self):
        super().setUp()
        self.keys, self.mouse, self.unicode, self.cursor = [], [], [], []

        def fake_scan(scan, key_up, extended):
            self.keys.append((scan, key_up, extended))

        def fake_mouse(flags, data=0):
            self.mouse.append((flags, data))

        def fake_inputs(inputs):
            for inp in inputs:
                self.unicode.append((inp.ki.wScan, bool(inp.ki.dwFlags & si.KEYEVENTF_KEYUP)))
            return len(inputs)

        def fake_cursor(x, y):
            self.cursor.append((x, y))

        patches = [
            mock.patch.object(si, "send_scan_raw", fake_scan),
            mock.patch.object(si, "send_mouse_raw", fake_mouse),
            mock.patch.object(actions, "_send_inputs", fake_inputs),
            mock.patch.object(si, "set_cursor", fake_cursor),
            mock.patch.object(si, "cursor_position", lambda: (0, 0)),
            mock.patch.object(si, "virtual_screen", lambda: (0, 0, 1920, 1080)),
            mock.patch.object(si, "typematic_settings", lambda: (0.25, 0.03)),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        # Start and end with nothing held.
        si._held_scans.clear()
        si._held_buttons.clear()
        self.addCleanup(si._held_scans.clear)
        self.addCleanup(si._held_buttons.clear)

    def scan(self, name):
        return si.resolve_key(name)[0]

    def assertNothingHeld(self):
        self.assertEqual(si._held_scans, set())
        self.assertEqual(si._held_buttons, set())


class TempHomeMixin:
    """Points DESKCTL_HOME at a temporary folder."""

    def setUp(self):
        super().setUp()
        self.home = tempfile.mkdtemp(prefix="deskctl-test-")
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        patcher = mock.patch.dict(os.environ, {"DESKCTL_HOME": self.home})
        patcher.start()
        self.addCleanup(patcher.stop)


def fake_window(title="Bloc de notas", exe="notepad.exe", rect=(100, 100, 800, 600),
                hwnd=1234, pid=99, integrity="medium", input_blocked=False, foreground=False):
    return windows.WindowInfo(
        hwnd=hwnd, title=title, class_name="Test", pid=pid, exe=exe,
        exe_path=f"C:\\Apps\\{exe}", rect=tuple(rect), minimized=False, maximized=False,
        foreground=foreground, integrity=integrity, input_blocked=input_blocked,
    )

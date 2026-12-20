"""Keyboard and mouse input (_sendinput + actions + macro), with SendInput recorded."""

import time
import unittest
from unittest import mock

from deskctl import _sendinput as si
from deskctl import actions, macro
from support import NoInputTestCase

DOWN, UP = False, True


class KeyNamesTest(unittest.TestCase):
    def test_aliases(self):
        self.assertEqual(si.canonical_key("Escape"), "esc")
        self.assertEqual(si.canonical_key("page_down"), "pagedown")
        self.assertEqual(si.canonical_key("cmd"), "win")
        self.assertEqual(si.canonical_key(" Return "), "enter")
        self.assertEqual(si.canonical_key("alt_gr"), "alt_r")

    def test_unknown_key(self):
        with self.assertRaises(ValueError):
            si.canonical_key("notakey")

    def test_extended_flags(self):
        self.assertEqual(si.resolve_key("delete"), (0x53, True))
        self.assertEqual(si.resolve_key("num3"), (0x51, False))   # same scan, not extended
        self.assertEqual(si.resolve_key("ctrl_r"), (0x1D, True))
        self.assertEqual(si.resolve_key("f24"), (0x76, False))

    def test_parse_combo(self):
        self.assertEqual(actions.parse_combo("Ctrl+Shift+Escape"), ["ctrl", "shift", "esc"])
        self.assertEqual(actions.parse_combo(["alt", "f4"]), ["alt", "f4"])
        for bad in ("ctrl+", "+s", "ctrl++s", ""):
            with self.assertRaises(ValueError):
                actions.parse_combo(bad)


class HotkeyTest(NoInputTestCase):
    def test_order(self):
        actions.hotkey("ctrl+shift+s")
        ctrl, shift, s = self.scan("ctrl"), self.scan("shift"), self.scan("s")
        self.assertEqual(
            [(k[0], k[1]) for k in self.keys],
            [(ctrl, DOWN), (shift, DOWN), (s, DOWN), (s, UP), (shift, UP), (ctrl, UP)],
        )
        self.assertNothingHeld()

    def test_times(self):
        actions.hotkey("tab", times=3, interval=0)
        self.assertEqual(len(self.keys), 6)

    def test_released_on_error(self):
        real_sleep = time.sleep
        calls = []

        def failing_sleep(seconds):
            calls.append(seconds)
            if len(calls) == 2:  # while the main key is down
                raise KeyboardInterrupt
            real_sleep(0)

        with mock.patch.object(actions.time, "sleep", failing_sleep):
            with self.assertRaises(KeyboardInterrupt):
                actions.hotkey("ctrl+alt+t")
        self.assertNothingHeld()
        downs = [k for k in self.keys if not k[1]]
        ups = [k for k in self.keys if k[1]]
        self.assertEqual(sorted(k[0] for k in downs), sorted(k[0] for k in ups))

    def test_hold_down_repeats(self):
        actions.hotkey("shift+right", hold_down=True, hold_time=0.35)
        right = self.scan("right")
        right_downs = [k for k in self.keys if k[0] == right and not k[1]]
        self.assertGreater(len(right_downs), 1)  # auto-repeat after 0.25 s
        self.assertNothingHeld()

    def test_bad_times(self):
        with self.assertRaises(ValueError):
            actions.hotkey("a", times=0)
        self.assertEqual(self.keys, [])


class TypeTextTest(NoInputTestCase):
    def test_unicode_bmp(self):
        actions.type_text("ñ", interval=0)
        self.assertEqual(self.unicode, [(ord("ñ"), DOWN), (ord("ñ"), UP)])

    def test_surrogate_pair(self):
        actions.type_text("😀", interval=0)
        high, low = 0xD83D, 0xDE00
        self.assertEqual(self.unicode, [(high, DOWN), (low, DOWN), (high, UP), (low, UP)])

    def test_newline_and_tab_are_keys(self):
        actions.type_text("a\r\nb\tc", interval=0)
        self.assertEqual([u for u, up in self.unicode if not up], [ord("a"), ord("b"), ord("c")])
        tapped = [k[0] for k in self.keys if not k[1]]
        self.assertEqual(tapped, [self.scan("enter"), self.scan("tab")])

    def test_rejected_input_raises(self):
        with mock.patch.object(actions, "_send_inputs", lambda inputs: 0):
            with self.assertRaises(OSError):
                actions.type_text("x", interval=0)


class ClipboardTest(NoInputTestCase):
    def test_paste_restores_previous_text(self):
        clipboard = ["anterior"]
        with mock.patch.object(actions, "get_clipboard", lambda: clipboard[0]), \
                mock.patch.object(actions, "set_clipboard", lambda t: clipboard.__setitem__(0, t)):
            actions.paste_text("nuevo", settle=0)
        self.assertEqual(clipboard[0], "anterior")
        v = self.scan("v")
        self.assertIn((v, DOWN, False), self.keys)

    def test_paste_without_restore(self):
        clipboard = ["anterior"]
        with mock.patch.object(actions, "get_clipboard", lambda: clipboard[0]), \
                mock.patch.object(actions, "set_clipboard", lambda t: clipboard.__setitem__(0, t)):
            actions.paste_text("nuevo", restore=False, settle=0)
        self.assertEqual(clipboard[0], "nuevo")


class MouseTest(NoInputTestCase):
    def test_scroll_values(self):
        actions.scroll(-2, interval=0)
        self.assertEqual(self.mouse, [(0x0800, -120), (0x0800, -120)])
        self.mouse.clear()
        actions.scroll(1, horizontal=True)
        self.assertEqual(self.mouse, [(0x1000, 120)])

    def test_scroll_at_point(self):
        actions.scroll(3, 500, 400, interval=0)
        self.assertEqual(self.cursor[-1], (500, 400))
        with self.assertRaises(ValueError):
            actions.scroll(1, 500, None)

    def test_drag_releases_on_error(self):
        moves = []

        def failing_move(x, y, duration=0.15, steps_per_second=120):
            moves.append((x, y))
            if len(moves) == 2:  # first move with the button held
                raise RuntimeError("boom")

        with mock.patch.object(si, "move_to", failing_move):
            with self.assertRaises(RuntimeError):
                actions.drag((10, 10), (200, 200), modifiers=["ctrl"], hold_before=0)
        self.assertEqual(self.mouse[-1], (si.MOUSEEVENTF_LEFTUP, 0))
        self.assertEqual(self.keys[-1][:2], (self.scan("ctrl"), UP))
        self.assertNothingHeld()

    def test_drag_path(self):
        moves = []
        with mock.patch.object(si, "move_to", lambda x, y, **kw: moves.append((x, y))):
            actions.drag((10, 10), (300, 10), via=[(150, 80)], button="right", hold_before=0, hold_after=0)
        self.assertEqual(moves, [(10, 10), (150, 80), (300, 10)])
        self.assertEqual(self.mouse, [(si.MOUSEEVENTF_RIGHTDOWN, 0), (si.MOUSEEVENTF_RIGHTUP, 0)])

    def test_mouse_down_up_tracked(self):
        actions.mouse_down("middle")
        self.assertEqual(si._held_buttons, {si.MOUSEEVENTF_MIDDLEUP})
        actions.mouse_up("middle")
        self.assertNothingHeld()
        with self.assertRaises(ValueError):
            actions.mouse_down("side")


class ClickTest(NoInputTestCase):
    def setUp(self):
        super().setUp()
        self.moves = []
        patcher = mock.patch.object(si, "move_to", lambda x, y, **kw: self.moves.append((x, y)))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_double_right_click_with_modifier(self):
        actions.click(300, 200, duration=0, button="right", clicks=2, modifiers=["ctrl"])
        self.assertEqual(self.moves, [(300, 200)])
        rd, ru = si.MOUSEEVENTF_RIGHTDOWN, si.MOUSEEVENTF_RIGHTUP
        self.assertEqual([m[0] for m in self.mouse], [rd, ru, rd, ru])
        ctrl = self.scan("ctrl")
        self.assertEqual([k[:2] for k in self.keys], [(ctrl, DOWN), (ctrl, UP)])
        self.assertNothingHeld()

    def test_shift_click(self):
        actions.click(10, 10, duration=0, modifiers=["shift"])
        shift = self.scan("shift")
        self.assertEqual([k[:2] for k in self.keys], [(shift, DOWN), (shift, UP)])
        self.assertEqual([m[0] for m in self.mouse], [si.MOUSEEVENTF_LEFTDOWN, si.MOUSEEVENTF_LEFTUP])

    def test_middle_button(self):
        actions.click(10, 10, duration=0, button="middle")
        self.assertEqual([m[0] for m in self.mouse],
                         [si.MOUSEEVENTF_MIDDLEDOWN, si.MOUSEEVENTF_MIDDLEUP])

    def test_validation(self):
        for kwargs in ({"button": "side"}, {"clicks": 0}, {"modifiers": ["a"]}):
            with self.assertRaises(ValueError):
                actions.click(10, 10, duration=0, **kwargs)
        with self.assertRaises(ValueError):
            actions.click(5000, 10, duration=0)
        self.assertEqual(self.mouse, [])
        self.assertEqual(self.keys, [])
        self.assertEqual(self.moves, [])

    def test_modifier_released_when_click_fails(self):
        with mock.patch.object(si, "click_button", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                actions.click(10, 10, duration=0, modifiers=["ctrl", "alt"])
        ctrl, alt = self.scan("ctrl"), self.scan("alt")
        self.assertEqual([k[:2] for k in self.keys], [(ctrl, DOWN), (alt, DOWN), (alt, UP), (ctrl, UP)])
        self.assertNothingHeld()


class MoveTest(NoInputTestCase):
    def test_zero_duration_jumps(self):
        si.move_to(640.4, 480.6, duration=0)
        self.assertEqual(self.cursor, [(640, 481)])

    def test_straight_line_ends_on_target(self):
        # The fake cursor starts at (0, 0).
        si.move_to(300, 150, duration=0.05, steps_per_second=200)
        self.assertGreater(len(self.cursor), 2)
        self.assertEqual(self.cursor[-1], (300, 150))
        for x, y in self.cursor:
            self.assertLessEqual(abs(2 * y - x), 1)  # on the line y = x / 2
        xs = [x for x, _ in self.cursor]
        self.assertEqual(xs, sorted(xs))

    def test_already_there(self):
        with mock.patch.object(si, "cursor_position", lambda: (25, 30)):
            si.move_to(25, 30, duration=0.2)
        self.assertEqual(self.cursor, [])


class RecorderKeysTest(unittest.TestCase):
    def test_new_keys_are_recorded_and_unknown_skipped(self):
        from pynput import keyboard

        rec = macro.Recorder(record=True, filename="unused.csv")
        rec._on_press_record(keyboard.Key.delete)
        rec._on_release_record(keyboard.Key.delete)
        rec._on_press_record(keyboard.Key.page_down)
        rec._on_press_record(keyboard.Key.cmd)
        rec._on_press_record(keyboard.KeyCode.from_char("ñ"))  # not in the scan-code table
        self.assertEqual([e.key for e in rec.events], ["delete", "pagedown", "win"])



class ReplayTest(NoInputTestCase):
    def test_replay_repeats_exact_positions(self):
        rec = macro.Recorder(record=True, filename="unused.csv")
        rec.events = [
            macro.MacroEvent(timestamp=10.0, x=100, y=200, button="left"),
            macro.MacroEvent(timestamp=10.05, x=0, y=0, button="", event_type="key", key="a",
                             duration=0.02),
            macro.MacroEvent(timestamp=10.1, x=640, y=480, button="right"),
        ]
        moves = []
        with mock.patch.object(si, "move_to", lambda x, y, **kw: moves.append((x, y))):
            rec.reproduce(iterations=2, verbose=False)
        self.assertEqual(moves, [(100, 200), (640, 480)] * 2)
        downs = [m[0] for m in self.mouse if m[0] in (si.MOUSEEVENTF_LEFTDOWN, si.MOUSEEVENTF_RIGHTDOWN)]
        self.assertEqual(downs, [si.MOUSEEVENTF_LEFTDOWN, si.MOUSEEVENTF_RIGHTDOWN] * 2)
        a = self.scan("a")
        self.assertEqual([k[1] for k in self.keys if k[0] == a], [DOWN, UP, DOWN, UP])
        self.assertNothingHeld()

    def test_unknown_key_fails_before_any_input(self):
        rec = macro.Recorder(record=True, filename="unused.csv")
        rec.events = [
            macro.MacroEvent(timestamp=0.0, x=10, y=10, button="left"),
            macro.MacroEvent(timestamp=0.1, x=0, y=0, button="", event_type="key", key="notakey"),
        ]
        with self.assertRaises(ValueError):
            rec.reproduce(verbose=False)
        self.assertEqual((self.mouse, self.keys, self.cursor), ([], [], []))


if __name__ == "__main__":
    unittest.main()

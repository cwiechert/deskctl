"""deskctl: JSON output, exit codes and the safety checks (nothing is sent)."""

import io
import json
import os
import sys
import time
import types
import unittest
from contextlib import redirect_stdout
from unittest import mock

from deskctl import cli, guardian, screen, state
from deskctl import windows as win
from deskctl._version import __version__
from deskctl.screen import Region
from support import NoInputTestCase, TempHomeMixin, fake_window


class CliTestCase(TempHomeMixin, NoInputTestCase):
    def setUp(self):
        super().setUp()
        self.notepad = fake_window("Sin título: Bloc de notas", "notepad.exe", rect=(100, 100, 800, 600))
        self.vscode = fake_window("project - Visual Studio Code", "Code.exe", rect=(0, 0, 1920, 1040), hwnd=77)
        self.desktop = fake_window("Program Manager", "explorer.exe", rect=(0, 0, 1920, 1080), hwnd=5, pid=5)
        self.under = self.notepad  # the window on top, where its rect reaches
        self.front = self.notepad
        self.found = self.notepad
        self.focused = []

        def find_window(spec):
            if self.found is None:
                raise win.WindowNotFoundError(f"No visible window matches {spec!r}.")
            return self.found

        def window_at(x, y):
            return self.under if self.under.contains(x, y) else self.desktop

        patches = [
            mock.patch.object(win, "window_at", window_at),
            mock.patch.object(win, "foreground_window", lambda: self.front),
            mock.patch.object(win, "find_window", find_window),
            mock.patch.object(win, "focus_window", lambda w, timeout=2.0: self.focused.append(w) or True),
            mock.patch.object(screen, "virtual_screen", lambda: Region(0, 0, 1920, 1080)),
            mock.patch.object(cli, "_arm", self._fail_arm),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)

    def _fail_arm(self, args):
        raise AssertionError("a test tried to arm a real action")

    def run_cli(self, *argv, stdin=None):
        out = io.StringIO()
        stdin_patch = mock.patch.object(sys, "stdin", types.SimpleNamespace(buffer=io.BytesIO(stdin or b"")))
        with stdin_patch, redirect_stdout(out):
            code = cli.main([str(a) for a in argv])
        lines = out.getvalue().strip().splitlines()
        self.assertEqual(len(lines), 1, out.getvalue())
        return code, json.loads(lines[0])

    def assertNothingSent(self):
        self.assertEqual((self.keys, self.mouse, self.unicode, self.cursor), ([], [], [], []))


class OutputTest(CliTestCase):
    def test_version(self):
        code, out = self.run_cli("--version")
        self.assertEqual((code, out), (0, {"ok": True, "version": __version__}))

    def test_usage_errors_are_json(self):
        code, out = self.run_cli("click")
        self.assertEqual((code, out["ok"], out["code"]), (1, False, "usage"))
        code, out = self.run_cli("nosuchcommand")
        self.assertEqual((code, out["code"]), (1, "usage"))
        code, out = self.run_cli("click", "10", "10", "--target", "1")
        self.assertEqual(out["code"], "usage")

    def test_window_not_found(self):
        self.found = None
        code, out = self.run_cli("click", "150", "150", "--window", "nope", "--dry-run")
        self.assertEqual((code, out["code"]), (2, "window_not_found"))

    def test_hsv_validation(self):
        code, out = self.run_cli("find-color", "--hsv", "200", "10", "0", "255", "0", "255")
        self.assertEqual((code, out["code"]), (1, "usage"))

    def test_existing_output_file(self):
        existing = os.path.join(self.home, "existing.png")
        open(existing, "wb").close()
        code, out = self.run_cli("screenshot", "--region", "0", "0", "10", "10", "--out", existing)
        self.assertEqual((code, out["code"]), (1, "file_exists"))

    def test_msys_paths(self):
        self.assertEqual(cli._path("/c/Users/me/x.png"), "C:/Users/me/x.png")
        self.assertEqual(cli._path("/d"), "D:/")
        self.assertEqual(cli._path("C:\\a\\b.png"), "C:\\a\\b.png")


class SafetyTest(CliTestCase):
    def test_stop_file_blocks_actions(self):
        guardian.write_stop("test")
        code, out = self.run_cli("click", "150", "150", "--dry-run")
        self.assertEqual((code, out["code"]), (4, "stopped"))
        code, out = self.run_cli("resume")
        self.assertEqual((code, out["resumed"]), (0, True))
        code, out = self.run_cli("click", "150", "150", "--dry-run")
        self.assertEqual(code, 0)

    def test_protected_window_under_point(self):
        self.under = self.vscode
        code, out = self.run_cli("click", "150", "150", "--dry-run")
        self.assertEqual((code, out["code"]), (3, "protected"))
        code, out = self.run_cli("click", "150", "150", "--dry-run", "--allow-protected")
        self.assertEqual(code, 0)

    def test_elevated_window(self):
        self.under = fake_window("Admin tool", "regedit.exe", integrity="high", input_blocked=True)
        code, out = self.run_cli("click", "150", "150", "--dry-run", "--allow-protected")
        self.assertEqual((code, out["code"]), (3, "elevated"))

    def test_keyboard_goes_to_front_window(self):
        self.front = self.vscode
        for argv in (("key", "ctrl+s"), ("type", "hola"), ("paste", "hola")):
            code, out = self.run_cli(*argv, "--dry-run")
            self.assertEqual((code, out["code"]), (3, "protected"), argv)
        code, out = self.run_cli("key", "win+r", "--dry-run")  # handled by Windows itself
        self.assertEqual(code, 0)

    def test_window_option_checks_point(self):
        code, out = self.run_cli("click", "50", "50", "--window", "Bloc", "--dry-run")
        self.assertEqual((code, out["code"]), (3, "outside_window"))
        code, out = self.run_cli("click", "150", "150", "--window", "Bloc", "--dry-run")
        self.assertEqual(code, 0)
        self.assertEqual(out["window"]["exe"], "notepad.exe")
        self.assertEqual(self.focused, [])  # a dry run does not change the focus

    def test_window_option_refuses_protected_target(self):
        self.found = self.vscode
        code, out = self.run_cli("type", "x", "--window", "Code", "--dry-run")
        self.assertEqual((code, out["code"]), (3, "protected"))

    def test_off_screen(self):
        code, out = self.run_cli("click", "5000", "10", "--dry-run")
        self.assertEqual((code, out["code"]), (1, "off_screen"))

    def test_dry_run_sends_nothing(self):
        for argv in (
            ("click", "150", "150", "--double", "--button", "right", "--mods", "ctrl"),
            ("move", "150", "150"),
            ("drag", "150", "150", "300", "300", "--via", "200,250"),
            ("scroll", "down", "5"),
            ("key", "ctrl+a", "ctrl+c", "--times", "2"),
            ("type", "ñandú"),
            ("paste", "texto"),
        ):
            code, out = self.run_cli(*argv, "--dry-run")
            self.assertEqual(code, 0, out)
            self.assertTrue(out["dry_run"])
        self.assertNothingSent()

    def test_ui_click_refuses_protected_owner(self):
        self.front = self.vscode
        code, out = self.run_cli("ui-click", "--name", "Guardar", "--dry-run")
        self.assertEqual((code, out["code"]), (3, "protected"))

    def test_scroll_defaults_to_window_center(self):
        code, out = self.run_cli("scroll", "down", "--window", "Bloc", "--dry-run")
        self.assertEqual(out["point"], [500, 400])
        self.assertEqual(out["amount"], 3)

    def test_bad_modifier(self):
        for mods in ("a", "notakey", "ctrl,foo"):
            code, out = self.run_cli("click", "150", "150", "--mods", mods, "--dry-run")
            self.assertEqual((code, out["code"]), (1, "usage"), mods)
            self.assertIn("not a modifier", out["error"])


class TargetsTest(CliTestCase):
    def setUp(self):
        super().setUp()
        cli._save_targets("find-text", [
            {"id": 1, "box": [140, 140, 20, 20], "center": [150, 150]},
            {"id": 2, "box": [290, 290, 20, 20], "center": [300, 300]},
        ])

    def test_click_target(self):
        code, out = self.run_cli("click", "--target", "2", "--dry-run")
        self.assertEqual((code, out["point"]), (0, [300, 300]))

    def test_missing_target(self):
        code, out = self.run_cli("click", "--target", "9", "--dry-run")
        self.assertEqual((code, out["code"]), (2, "not_found"))

    def test_expired_targets(self):
        path = state.targets_file()
        data = json.loads(path.read_text(encoding="utf-8"))
        data["created"] = time.time() - cli.TARGET_TTL - 5
        path.write_text(json.dumps(data), encoding="utf-8")
        code, out = self.run_cli("click", "--target", "1", "--dry-run")
        self.assertEqual((code, out["code"]), (2, "expired_targets"))


class ClickTextTest(CliTestCase):
    def setUp(self):
        super().setUp()
        matches = [
            {"text": "Guardar", "line": "Guardar como...", "box": [140, 140, 60, 18], "center": [170, 149]},
            {"text": "Guardar", "line": "Guardar", "box": [300, 140, 60, 18], "center": [330, 149]},
        ]
        fake_ocr = types.SimpleNamespace(find_text=lambda text, region, lang, exact: list(matches))
        patcher = mock.patch.object(cli, "_ocr", lambda: fake_ocr)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_ambiguous_lists_matches(self):
        code, out = self.run_cli("click-text", "Guardar", "--dry-run")
        self.assertEqual((code, out["code"]), (2, "ambiguous"))
        self.assertEqual(len(out["matches"]), 2)

    def test_nth(self):
        code, out = self.run_cli("click-text", "Guardar", "--nth", "2", "--dry-run")
        self.assertEqual((code, out["point"]), (0, [330, 149]))
        code, out = self.run_cli("click", "--target", "1", "--dry-run")  # saved as targets
        self.assertEqual(out["point"], [170, 149])


class TextInputTest(CliTestCase):
    def test_stdin(self):
        code, out = self.run_cli("type", "--stdin", "--dry-run", stdin="hola\n".encode())
        self.assertEqual(out["characters"], 4)
        code, out = self.run_cli("type", "--stdin", "--keep-newline", "--dry-run", stdin=b"hola\r\n")
        self.assertEqual(out["characters"], 6)
        code, out = self.run_cli("type", "--stdin", "--dry-run", stdin="\ufeffñu".encode("utf-8"))
        self.assertEqual(out["characters"], 2)

    def test_text_and_stdin_conflict(self):
        code, out = self.run_cli("type", "x", "--stdin", "--dry-run", stdin=b"y")
        self.assertEqual((code, out["code"]), (1, "usage"))

    def test_log_has_no_text(self):
        self.run_cli("type", "secreto-123", "--dry-run")
        log = state.log_file().read_text(encoding="utf-8")
        entry = json.loads(log.strip().splitlines()[-1])
        self.assertEqual(entry["command"], "type")
        self.assertNotIn("secreto-123", log)


if __name__ == "__main__":
    unittest.main()

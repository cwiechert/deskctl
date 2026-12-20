"""The plugin files: versions in sync, manifests valid, setup's PATH editing."""

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from deskctl._version import __version__
from support import REPO

PLUGIN = os.path.join(REPO, "plugins", "desktop-control")
SKILL_DIR = os.path.join(PLUGIN, "skills", "desktop-control")


def _read(*parts):
    with open(os.path.join(*parts), encoding="utf-8") as fh:
        return fh.read()


def _load_setup():
    spec = importlib.util.spec_from_file_location("deskctl_setup", os.path.join(SKILL_DIR, "scripts", "setup.py"))
    module = importlib.util.module_from_spec(spec)
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True  # no __pycache__ inside the plugin folder
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return module


def _frontmatter(text):
    match = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    assert match, "SKILL.md has no frontmatter"
    return match.group(1)


class ManifestTest(unittest.TestCase):
    def test_versions_match(self):
        plugin = json.loads(_read(PLUGIN, ".claude-plugin", "plugin.json"))
        self.assertEqual(plugin["version"], __version__)
        self.assertIn(f"expects **deskctl {__version__}**", _read(SKILL_DIR, "SKILL.md"))
        self.assertEqual(_load_setup().EXPECTED_VERSION, __version__)

    def test_marketplace(self):
        market = json.loads(_read(REPO, ".claude-plugin", "marketplace.json"))
        self.assertTrue(market["name"])
        self.assertNotIn("email", market["owner"])
        for entry in market["plugins"]:
            source = os.path.normpath(os.path.join(REPO, entry["source"]))
            self.assertTrue(os.path.isfile(os.path.join(source, ".claude-plugin", "plugin.json")), source)
        plugin = json.loads(_read(PLUGIN, ".claude-plugin", "plugin.json"))
        self.assertEqual(plugin["name"], market["plugins"][0]["name"])

    def test_skill_frontmatter(self):
        front = _frontmatter(_read(SKILL_DIR, "SKILL.md"))
        self.assertIn("name: desktop-control", front)
        self.assertIn("description:", front)
        description = front.split("description:", 1)[1].split("allowed-tools:", 1)[0]
        self.assertLess(len(" ".join(description.split())), 1024)

    def test_only_observation_is_preapproved(self):
        front = _frontmatter(_read(SKILL_DIR, "SKILL.md"))
        rules = re.findall(r"Bash\(deskctl ([\w-]+)", front)
        observe = {"--version", "info", "windows", "screenshot", "pixel", "color", "find-color",
                   "find-image", "find-text", "read-text", "ui", "save-template", "wait-image",
                   "wait-color", "wait-text", "wait-window", "wait-change", "wait-stable",
                   "print-macro"}
        self.assertTrue(rules)
        for command in rules:
            self.assertIn(command, observe)
        # And every one of them really is an observation command in the CLI.
        from deskctl import cli

        parser = cli.build_parser()
        kinds = {name: sub.get_default("kind")
                 for action in parser._subparsers._group_actions
                 for name, sub in action.choices.items()}
        for command in rules:
            if command != "--version":
                self.assertEqual(kinds[command], "observe", command)

    def test_skill_is_short(self):
        self.assertLess(len(_read(SKILL_DIR, "SKILL.md").splitlines()), 300)

    def test_referenced_files_exist(self):
        text = _read(SKILL_DIR, "SKILL.md")
        for relative in re.findall(r"\$\{CLAUDE_SKILL_DIR\}/([\w./-]+)", text):
            self.assertTrue(os.path.isfile(os.path.join(SKILL_DIR, relative)), relative)

    def test_plugin_files_are_not_git_ignored(self):
        # A broad pattern such as "scripts/" once hid scripts/setup.py from git,
        # so the shared plugin would have shipped without its installer.
        git = shutil.which("git")
        if not git or not os.path.exists(os.path.join(REPO, ".git")):
            self.skipTest("needs git and a clone of the repo")
        files = [os.path.relpath(os.path.join(root, name), REPO).replace(os.sep, "/")
                 for root, _dirs, names in os.walk(PLUGIN)
                 for name in names
                 if "__pycache__" not in root and not name.endswith(".pyc")]
        files.append(".claude-plugin/marketplace.json")
        self.assertIn("plugins/desktop-control/skills/desktop-control/scripts/setup.py", files)
        result = subprocess.run([git, "-C", REPO, "check-ignore", "--no-index", *files],
                                capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 128, result.stderr)
        self.assertEqual(result.stdout.strip(), "", "git ignores these plugin files")


class FakeEnvironment:
    def __init__(self, value, kind=2):
        self.value, self.kind, self.writes = value, kind, 0

    def read_path(self):
        return self.value, self.kind

    def write_path(self, value, kind):
        self.value, self.kind = value, kind
        self.writes += 1


class SetupPathTest(unittest.TestCase):
    def setUp(self):
        self.setup = _load_setup()
        self.folder = r"C:\Users\me\AppData\Local\deskctl\bin"

    def test_add_once_and_keep_type(self):
        env = FakeEnvironment(r"%USERPROFILE%\bin;C:\Tools", kind=2)  # REG_EXPAND_SZ
        self.assertTrue(self.setup.ensure_on_path(self.folder, env))
        self.assertEqual(env.value, r"%USERPROFILE%\bin;C:\Tools;" + self.folder)
        self.assertEqual(env.kind, 2)
        self.assertFalse(self.setup.ensure_on_path(self.folder, env))
        self.assertEqual(env.writes, 1)

    def test_add_to_empty_and_trailing_semicolon(self):
        self.assertEqual(self.setup.add_to_path("", self.folder), self.folder)
        self.assertEqual(self.setup.add_to_path("C:\\A;", self.folder), "C:\\A;" + self.folder)

    def test_match_ignores_case_quotes_and_slash(self):
        value = 'C:\\A;"' + self.folder.upper() + '\\"'
        self.assertTrue(self.setup.path_contains(value, self.folder))

    def test_match_expands_variables(self):
        os.environ["DESKCTL_TEST_ROOT"] = r"C:\Users\me\AppData\Local"
        try:
            self.assertTrue(self.setup.path_contains(r"%DESKCTL_TEST_ROOT%\deskctl\bin", self.folder))
        finally:
            del os.environ["DESKCTL_TEST_ROOT"]

    def test_remove(self):
        env = FakeEnvironment("C:\\A;" + self.folder + ";C:\\B", kind=1)  # REG_SZ
        self.assertTrue(self.setup.drop_from_path(self.folder, env))
        self.assertEqual((env.value, env.kind), ("C:\\A;C:\\B", 1))
        self.assertFalse(self.setup.drop_from_path(self.folder, env))

    def test_does_not_touch_similar_entries(self):
        value = "C:\\A;" + self.folder + "2"
        self.assertIsNone(self.setup.remove_from_path(value, self.folder))


class SetupHomeTest(unittest.TestCase):
    def test_state_home_matches_the_library(self):
        from deskctl import state

        setup = _load_setup()
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {"DESKCTL_HOME": folder}):
            self.assertEqual(setup.state_home(), Path(folder))
            self.assertEqual(setup.state_home(), state.home())
        with mock.patch.dict(os.environ):
            os.environ.pop("DESKCTL_HOME", None)
            self.assertEqual(setup.state_home(), setup.default_home())


if __name__ == "__main__":
    unittest.main()

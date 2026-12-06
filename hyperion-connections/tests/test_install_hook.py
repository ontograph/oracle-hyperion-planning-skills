"""Tests for the opt-in daily SessionStart hook of install.py (temporary settings files only)."""
import glob
import json
import os
import shlex
import sys
import tempfile
import unittest
from unittest import mock

SKILLS = os.path.normpath(os.path.join(os.path.dirname(os.path.realpath(__file__)), os.pardir, os.pardir))
sys.path.insert(0, SKILLS)
import install as I                                            # noqa: E402

KPY = os.path.join(SKILLS, "hyperion-knowledge", "scripts", "knowledge.py")


class DailyHookTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "my dir", "settings.json")

    def read(self):
        with open(self.path, encoding="utf-8") as f:
            return json.load(f)

    def write(self, text):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(text)

    def test_fresh_settings(self):
        changed, msg = I.add_daily_hook(self.path, KPY)
        self.assertTrue(changed)
        hook = self.read()["hooks"]["SessionStart"][0]["hooks"][0]
        self.assertEqual((hook["type"], hook["timeout"]), ("command", 20))
        self.assertEqual(glob.glob(self.path + ".hyperion-bak-*"), [])   # nothing to back up

    def test_command_has_absolute_interpreter(self):
        I.add_daily_hook(self.path, KPY)
        cmd = self.read()["hooks"]["SessionStart"][0]["hooks"][0]["command"]
        self.assertIn(sys.executable, cmd)
        self.assertIn(KPY, cmd)
        self.assertTrue(cmd.endswith(" daily"))
        self.assertTrue(I.is_daily_command(cmd))

    def test_paths_with_spaces_are_quoted(self):
        k = os.path.join(self.tmp.name, "a b", "knowledge.py")
        cmd = I.hook_command(k)
        self.assertIn("'" + k.replace("\\", "/"), cmd)
        self.assertTrue(I.is_daily_command(cmd))

    def test_windows_format_is_posix_quoted_with_forward_slashes(self):
        cmd = I.hook_command("C:\\hyp\\knowledge.py", windows=True, python="C:\\Py\\python.exe")
        self.assertEqual(cmd, "C:/Py/python.exe C:/hyp/knowledge.py daily")
        self.assertTrue(I.is_daily_command(cmd))

    def test_windows_paths_with_space_and_ampersand_round_trip(self):
        py = "C:\\Program Files\\Py & Co\\python.exe"
        k = "C:\\My Skills\\a&b\\knowledge.py"
        cmd = I.hook_command(k, windows=True, python=py)
        self.assertNotIn("\\", cmd)
        self.assertEqual(shlex.split(cmd), ["C:/Program Files/Py & Co/python.exe", "C:/My Skills/a&b/knowledge.py", "daily"])
        self.assertTrue(I.is_daily_command(cmd))

    def test_old_list2cmdline_hook_is_found_and_replaced_once(self):
        odd = I.old_windows_hook_command(KPY, python="C:\\Program Files\\Py\\python.exe")
        self.assertTrue(I.is_daily_command(odd))
        self.write(json.dumps({"hooks": {"SessionStart": [{"matcher": "startup", "hooks": [{"type": "command", "command": odd}]}]}}))
        self.assertTrue(I.remove_daily_hook(self.path)[0])          # old format is still recognised for removal
        self.assertEqual(self.read(), {})
        exe = "C:\\Program Files\\Py\\python.exe"
        patcher = mock.patch.object(sys, "executable", exe)
        patcher.start()
        self.addCleanup(patcher.stop)
        old_cmd = I.old_windows_hook_command(KPY)
        self.assertNotEqual(old_cmd, I.hook_command(KPY))
        self.write(json.dumps({"hooks": {"SessionStart": [{"matcher": "startup", "hooks": [{"type": "command", "command": old_cmd}]}]}}))
        self.assertTrue(I.add_daily_hook(self.path, KPY)[0])
        groups = self.read()["hooks"]["SessionStart"]
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["hooks"][0]["command"], I.hook_command(KPY))
        self.assertFalse(I.add_daily_hook(self.path, KPY)[0])

    def test_other_settings_preserved_and_backup(self):
        old = {"model": "x", "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "a"}]}],
                                       "SessionStart": [{"hooks": [{"type": "command", "command": "other"}]}]}}
        self.write(json.dumps(old))
        changed, _ = I.add_daily_hook(self.path, KPY)
        self.assertTrue(changed)
        new = self.read()
        self.assertEqual(new["model"], "x")
        self.assertEqual(new["hooks"]["PreToolUse"], old["hooks"]["PreToolUse"])
        self.assertEqual(new["hooks"]["SessionStart"][0], old["hooks"]["SessionStart"][0])
        self.assertEqual(len(new["hooks"]["SessionStart"]), 2)
        backups = glob.glob(self.path + ".hyperion-bak-*")
        self.assertEqual(len(backups), 1)
        with open(backups[0], encoding="utf-8") as f:
            self.assertEqual(json.load(f), old)

    def test_idempotent(self):
        I.add_daily_hook(self.path, KPY)
        changed, msg = I.add_daily_hook(self.path, KPY)
        self.assertFalse(changed)
        self.assertEqual(len(self.read()["hooks"]["SessionStart"]), 1)
        self.assertEqual(glob.glob(self.path + ".hyperion-bak-*"), [])

    def test_unparsable_refused_untouched(self):
        self.write("{ not json")
        changed, msg = I.add_daily_hook(self.path, KPY)
        self.assertFalse(changed)
        self.assertIn("not valid JSON", msg)
        with open(self.path, encoding="utf-8") as f:
            self.assertEqual(f.read(), "{ not json")
        self.assertEqual(glob.glob(self.path + ".hyperion-bak-*"), [])

    def test_removal_only_ours(self):
        other = {"hooks": [{"type": "command", "command": "other"}]}
        self.write(json.dumps({"keep": 1, "hooks": {"SessionStart": [other]}}))
        I.add_daily_hook(self.path, KPY)
        changed, _ = I.remove_daily_hook(self.path)
        self.assertTrue(changed)
        self.assertEqual(self.read(), {"keep": 1, "hooks": {"SessionStart": [other]}})
        self.assertFalse(I.remove_daily_hook(self.path)[0])

    def test_removal_cleans_empty_hooks(self):
        I.add_daily_hook(self.path, KPY)
        I.remove_daily_hook(self.path)
        self.assertEqual(self.read(), {})

    def test_hook_carries_matcher_startup(self):
        I.add_daily_hook(self.path, KPY)
        group = self.read()["hooks"]["SessionStart"][0]
        self.assertEqual(group.get("matcher"), "startup")

    def test_old_hook_without_matcher_is_upgraded_once_and_removable(self):
        old = {"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": I.hook_command(KPY), "timeout": 20}]}]}}
        self.write(json.dumps(old))
        changed, _ = I.add_daily_hook(self.path, KPY)
        self.assertTrue(changed)
        groups = self.read()["hooks"]["SessionStart"]
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["matcher"], "startup")
        self.assertFalse(I.add_daily_hook(self.path, KPY)[0])
        self.assertTrue(I.remove_daily_hook(self.path)[0])
        self.assertEqual(self.read(), {})

    def test_removal_of_a_hook_written_without_matcher(self):
        old = {"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": I.hook_command(KPY)}]}]}}
        self.write(json.dumps(old))
        self.assertTrue(I.remove_daily_hook(self.path)[0])
        self.assertEqual(self.read(), {})

    def test_removal_unparsable_untouched(self):
        self.write("[oops")
        self.assertFalse(I.remove_daily_hook(self.path)[0])
        with open(self.path, encoding="utf-8") as f:
            self.assertEqual(f.read(), "[oops")


if __name__ == "__main__":
    unittest.main()

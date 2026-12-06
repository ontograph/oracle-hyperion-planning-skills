"""Offline tests of the connection manager (no server). Run: python3.13 test_hyperion_conn.py"""
import importlib
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))


class ConnTests(unittest.TestCase):
    def setUp(self):
        self.saved = dict(os.environ)
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["HYPERION_CONN_DIR"] = self.tmp.name
        for v in ("HYPERION_VAULT_KEY", "HYPERION_CONN", "SVPW", "SV_URL", "XMLA_URL"):
            os.environ.pop(v, None)
        import hyperion_conn
        self.H = importlib.reload(hyperion_conn)                 # re-read the store paths

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.saved)
        self.tmp.cleanup()

    def make(self, name="dev-admin", role="admin", env="dev", pw="s3cret-Pw"):
        s = self.H.load()
        self.H.upsert(s, name, {"env": env, "role": role, "url": "http://gate:19000/", "user": "admin"})
        if pw:
            self.H.set_password(s, name, pw)
        s["default"] = s.get("default") or name
        self.H.save(s)
        return s

    def test_password_encrypted_and_files_private(self):
        self.make()
        with open(self.H.STORE) as f:
            raw = f.read()
        self.assertNotIn("s3cret-Pw", raw)
        self.assertEqual(os.stat(self.H.STORE).st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(self.H.KEYFILE).st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(self.tmp.name).st_mode & 0o777, 0o700)

    def test_use_sets_environment_and_label(self):
        self.make()
        os.environ["SV_URL"] = "http://leftover-from-shell/"
        name, pub, src = self.H.use("dev-admin")
        self.assertEqual(os.environ["SVPW"], "s3cret-Pw")
        self.assertEqual(os.environ["HYPERION_URL"], "http://gate:19000")
        self.assertNotIn("SV_URL", os.environ)                      # nothing leaks from the shell / another connection
        self.assertEqual(src, "DEV (connection dev-admin, role admin)")
        self.assertEqual(pub["password"], "stored")
        self.assertNotIn("s3cret", json.dumps(pub))

    def test_tampered_or_wrong_key_is_refused(self):
        self.make()
        with open(self.H.STORE) as f:
            s = json.load(f)
        c = s["connections"]["dev-admin"]["password"]
        c["c"] = ("A" if c["c"][0] != "A" else "B") + c["c"][1:]
        self.H.save(s)
        with self.assertRaises(self.H.ConnError):
            self.H.use("dev-admin")
        with open(self.H.KEYFILE, "w") as f:
            f.write("d3Jvbmcta2V5\n")
        with self.assertRaises(self.H.ConnError) as cm:
            self.H.use("dev-admin")
        self.assertIn("wrong vault key", str(cm.exception))

    def test_password_bound_to_name(self):
        s = self.make()
        s["connections"]["copy"] = dict(s["connections"]["dev-admin"])    # copying the blob to another name must fail
        self.H.save(s)
        with self.assertRaises(self.H.ConnError):
            self.H.use("copy")

    def test_rename_reencrypts(self):
        s = self.make()
        self.H.upsert(s, "dev-admin2", {}, old_name="dev-admin")
        self.H.save(s)
        self.assertEqual(self.H.load()["default"], "dev-admin2")
        self.H.use("dev-admin2")
        self.assertEqual(os.environ["SVPW"], "s3cret-Pw")

    def test_passphrase_mode(self):
        os.environ["HYPERION_VAULT_KEY"] = "correct horse"
        self.make()
        self.assertFalse(os.path.exists(self.H.KEYFILE))
        del os.environ["HYPERION_VAULT_KEY"]
        with self.assertRaises(self.H.ConnError) as cm:
            self.H.use("dev-admin")
        self.assertIn("HYPERION_VAULT_KEY", str(cm.exception))
        os.environ["HYPERION_VAULT_KEY"] = "wrong horse"
        with self.assertRaises(self.H.ConnError):
            self.H.use("dev-admin")

    def test_roles_and_lookup(self):
        self.make()
        self.make("dev-user", role="user")
        self.make("prod-user", role="user", env="prod")
        with self.assertRaises(self.H.ConnError) as cm:
            self.H.use("dev-user", need="export")
        self.assertIn("dev-admin", cm.exception.extra["choices"])
        self.assertEqual(self.H.use("prod")[0], "prod-user")            # environment name with one connection
        with self.assertRaises(self.H.ConnError):
            self.H.use("dev")                                           # two dev connections: ambiguous
        self.assertEqual(self.H.use(None)[0], "dev-admin")              # default
        os.environ["HYPERION_CONN"] = "prod-user"
        self.assertEqual(self.H.use(None)[0], "prod-user")

    def test_missing_password_and_permissions(self):
        self.make(pw=None)
        with self.assertRaises(self.H.ConnError) as cm:
            self.H.use("dev-admin")
        self.assertIn("Never ask for it in chat", str(cm.exception))
        os.chmod(self.H.STORE, 0o644)
        with self.assertRaises(self.H.ConnError):
            self.H.load()

    def test_validation_and_conn_arg(self):
        s = self.H.load()
        for bad in ({"env": "qa", "role": "admin", "url": "http://x:1", "user": "a"},
                    {"env": "dev", "role": "root", "url": "http://x:1", "user": "a"},
                    {"env": "dev", "role": "admin", "url": "ftp://x", "user": "a"}):
            with self.assertRaises(self.H.ConnError):
                self.H.upsert(s, "x", bad)
        with self.assertRaises(self.H.ConnError):
            self.H.upsert(s, "bad name!", {"env": "dev", "role": "admin", "url": "http://x:1", "user": "a"})
        argv = ["prog", "get", "--conn", "prod-user", "--app", "Vision"]
        self.assertEqual(self.H.take_conn_arg(argv), "prod-user")
        self.assertEqual(argv, ["prog", "get", "--app", "Vision"])
        argv = ["prog", "--conn=dev", "list"]
        self.assertEqual(self.H.take_conn_arg(argv), "dev")
        self.assertEqual(argv, ["prog", "list"])

    def test_store_folder_per_platform(self):
        H = self.H
        saved = (H.os.name, H.sys.platform, os.environ.get("APPDATA"))
        try:
            H.os.name, os.environ["APPDATA"] = "nt", r"C:\\Users\\u\\AppData\\Roaming"
            self.assertTrue(H.default_dir().endswith("Hyperion"))
            self.assertIn("AppData", H.default_dir())
            H.os.name, H.sys.platform = "posix", "darwin"
            self.assertTrue(H.default_dir().endswith(os.path.join("Library", "Application Support", "Hyperion")))
            H.sys.platform = "linux"
            self.assertTrue(H.default_dir().endswith(os.path.join(".config", "hyperion")))
        finally:
            H.os.name, H.sys.platform = saved[0], saved[1]
            if saved[2] is None:
                os.environ.pop("APPDATA", None)
            else:
                os.environ["APPDATA"] = saved[2]

    def test_windows_skips_posix_modes(self):
        self.make()
        os.chmod(self.H.STORE, 0o644)                                   # would be refused on POSIX
        self.H.IS_POSIX = False
        try:
            self.H.load()                                               # Windows: profile ACL, no mode check
            s = self.H.load(); self.H.save(s)                           # write path without chmod/fchmod
            self.H.use("dev-admin")
        finally:
            self.H.IS_POSIX = True

    def test_api_path_is_relative_to_the_skill(self):
        self.assertTrue(os.path.isdir(self.H.API), self.H.API)
        self.assertTrue(os.path.isfile(os.path.join(self.H.API, "hyperion_sv.py")))

    def test_installer_copies_and_finds_api(self):
        """install.py --copy (the Windows path): copies with marker, replaces its own copies, skips foreign folders,
        and the copied manager finds the API clients through install.json."""
        import subprocess
        skills = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
        target = os.path.join(self.tmp.name, "claude-skills")
        os.makedirs(os.path.join(target, "hyperion-mdx-query"))             # someone else's folder: must be left alone
        run = lambda: subprocess.run([sys.executable, os.path.join(skills, "install.py"), "--copy", "--target", target],
                                     capture_output=True, text=True, env=os.environ)
        r = run(); r = run()                                                # second run replaces its own copies
        res = json.loads(r.stdout.strip().splitlines()[-1][len("RESULT "):])
        self.assertEqual(r.returncode, 2)
        self.assertEqual(res["skills"]["hyperion-form-data"], "copied")
        self.assertTrue(res["skills"]["hyperion-mdx-query"].startswith("skipped"))
        self.assertEqual(os.listdir(os.path.join(target, "hyperion-mdx-query")), [])
        self.assertTrue(os.path.isfile(os.path.join(target, "hyperion-form-data", ".hyperion-install")))
        self.assertFalse(os.path.exists(os.path.join(target, "hyperion-connections", "tests")))
        with open(os.path.join(self.tmp.name, "install.json"), encoding="utf-8") as f:
            info = json.load(f)
        self.assertEqual(info["api_python"], self.H.API)
        probe = ("import sys; sys.path.insert(0, sys.argv[1]); import hyperion_conn as h; print(h.API)")
        r = subprocess.run([sys.executable, "-c", probe, os.path.join(target, "hyperion-connections", "scripts")],
                           capture_output=True, text=True, env=os.environ)
        self.assertEqual(r.stdout.strip(), self.H.API)

    def installer(self):
        """hyperion_check (checks, fixes, wheels), fresh for this test's store folder."""
        import hyperion_check
        importlib.reload(self.H)
        return importlib.reload(hyperion_check)

    def test_checker_finds_source_and_reports(self):
        """The checker in the skill finds install.py (skills used in place) or install.json 'skills_source' (copied skills)."""
        import subprocess
        C = self.installer()
        skills = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
        self.assertEqual(C.SOURCE, skills)
        rows, problems, warnings = C.checks(C.H.API, C.H.DIR)
        self.assertEqual(problems, [], rows)
        self.assertTrue(any("none needed" in r for r in rows))
        script = os.path.join(skills, "hyperion-connections", "scripts", "hyperion_check.py")
        r = subprocess.run([sys.executable, script], capture_output=True, text=True, env=os.environ)
        res = json.loads(r.stdout.strip().splitlines()[-1][len("RESULT "):])
        self.assertEqual((r.returncode, res["ok"], res["skills_source"]), (0, True, skills))
        r = subprocess.run([sys.executable, script, "--install", "--check"], capture_output=True, text=True, env=os.environ)
        self.assertEqual(r.returncode, 0, r.stdout)                      # forwarded to install.py --check
        with open(os.path.join(self.tmp.name, "install.json"), "w") as f:
            json.dump({"skills_source": skills}, f)
        os.environ["HYPERION_SKILLS_SRC"] = os.path.join(self.tmp.name, "nowhere")
        self.assertEqual(self.installer().SOURCE, skills)                # bad override skipped, install.json used
        os.environ.pop("HYPERION_SKILLS_SRC")
        for f in ("check.sh", "check.cmd"):                              # the shell entry points ship with the skill
            self.assertTrue(os.path.isfile(os.path.join(skills, "hyperion-connections", "scripts", f)))
        with open(os.path.join(skills, "hyperion-connections", "scripts", "check.cmd"), "rb") as f:
            self.assertIn(b"\r\n", f.read())                             # cmd.exe wants CRLF

    def test_installer_wheels_without_pip(self):
        """requirements.txt parsing, wheel choice, unzip of a pure-python wheel when pip is missing, vendor on sys.path."""
        import zipfile
        I = self.installer()
        wheels = os.path.join(self.tmp.name, "wheels"); os.makedirs(wheels)
        I.WHEELS, I.REQUIREMENTS = wheels, os.path.join(self.tmp.name, "req.txt")
        with open(I.REQUIREMENTS, "w") as f:
            f.write("# comment\nHyp-Test.Pkg==1.0  # pinned\n\n")
        self.assertEqual(I.requirements(), [("Hyp-Test.Pkg", "1.0")])
        self.assertIsNone(I.wheel_for("hyp_test_pkg", "1.0"))
        for name in ("hyp_test_pkg-0.9-py3-none-any.whl", "hyp_test_pkg-1.0-py3-none-any.whl", "other-1.0-py3-none-any.whl"):
            with zipfile.ZipFile(os.path.join(wheels, name), "w") as z:
                z.writestr("hyp_test_pkg/__init__.py", "V = '%s'\n" % name)
                z.writestr("hyp_test_pkg-1.0.dist-info/METADATA", "Metadata-Version: 2.1\nName: hyp-test-pkg\nVersion: 1.0\n")
        w = I.wheel_for("hyp-test.pkg", "1.0")
        self.assertTrue(w.endswith("hyp_test_pkg-1.0-py3-none-any.whl"))
        I.has_pip = lambda: False
        vendor = I.vendor_dir(self.tmp.name)
        self.assertTrue(I.install_wheel(w, vendor).startswith("installed (unzipped"))
        self.assertEqual(I.installed(vendor), {"hyp_test_pkg": "1.0"})
        H = importlib.reload(self.H)                                     # the store now has site-packages/pyXY
        self.assertIn(vendor, sys.path)
        self.assertEqual(H.VENDOR, vendor)
        sys.path.remove(vendor)
        with zipfile.ZipFile(os.path.join(wheels, "evil-1.0-py3-none-any.whl"), "w") as z:
            z.writestr("../escape.py", "x = 1\n")
        self.assertIn("unsafe path", I.install_wheel(os.path.join(wheels, "evil-1.0-py3-none-any.whl"), vendor))
        self.assertFalse(os.path.exists(os.path.join(os.path.dirname(vendor), "escape.py")))
        with open(I.REQUIREMENTS, "w") as f:
            f.write("requests>=2\n")
        with self.assertRaises(SystemExit):
            I.requirements()

    def test_installer_fix_texts_per_platform(self):
        I = self.installer()
        I.WIN, I.MAC, I.PY = True, False, "py -3"
        self.assertIn("winget install", I.fix("python"))
        self.assertIn("tcl/tk", I.fix("tkinter"))
        self.assertIn("py -3 -m ensurepip", I.fix("pip"))
        I.WIN, I.MAC, I.PY = False, True, "python3"
        self.assertIn("brew install python-tk", I.fix("tkinter"))
        I.MAC = False
        self.assertRegex(I.fix("tkinter"), r"python3-tk")
        self.assertIn("--download-wheels", I.fix("wheel"))


if __name__ == "__main__":
    unittest.main()

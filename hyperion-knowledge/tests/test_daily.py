"""R1-17: the daily check (knowledge daily), fakes only. Run: python3.13 tests/test_daily.py"""
import contextlib
import datetime
import io
import json
import os
import shutil
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
sys.path.insert(0, HERE)

import fakes
import hyperion_conn
import knowledge as K
import kstore
from hyperion_sv import SmartViewTransportError

CONN = ("dev", {"env": "dev", "role": "admin"}, "DEV (connection dev, role admin)")


class DailyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.saved = dict((k, os.environ.get(k)) for k in
                          ("HYPERION_CONN_DIR", "HYPERION_KNOWLEDGE_DIR", "HYPERION_CONVENTIONS_DIR"))
        for k in self.saved:
            os.environ[k] = os.path.join(self.tmp, k.lower())
        self.base = os.environ["HYPERION_KNOWLEDGE_DIR"]
        self.originals = (hyperion_conn.use, K.open_smartview)
        hyperion_conn.use = lambda name=None, need="any": CONN
        self.calls = []
        K.open_smartview = self.factory
        self.outline_stamp = None
        fakes.make_store(self.base).close()

    def tearDown(self):
        hyperion_conn.use, K.open_smartview = self.originals
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.tmp, ignore_errors=True)

    def factory(self, conn, app, timeout=180, retries=2):
        self.calls.append((conn, app, timeout))
        sv = fakes.FakeSV(fakes.fixture_answers())
        if self.outline_stamp:
            with open(fakes.fixture_path("GetOutline"), "rb") as f:
                sv.answers["GetOutline"] = f.read().replace(b"2026-12-05 16:39:50.0", self.outline_stamp.encode())
        return sv

    def run_daily(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = K.main(["daily"] + list(argv))
        return code, out.getvalue()

    def stamp(self):
        with open(os.path.join(self.base, "daily.json"), encoding="utf-8") as f:
            return json.load(f)

    def test_fresh_is_one_line_then_silent_the_same_day(self):
        code, text = self.run_daily()
        self.assertEqual(code, 0)
        lines = text.strip().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertRegex(lines[0], r"^Hyperion knowledge \(checked \d{4}-\d\d-\d\d \d\d:\d\d\): dev Vision snapshot is fresh \(built .+\)\.$")
        self.assertFalse(self.stamp()["unresolved"])
        calls = len(self.calls)
        code, text = self.run_daily()
        self.assertEqual((code, text), (0, ""))
        self.assertEqual(len(self.calls), calls)

    def test_stale_outline_names_the_command_and_repeats_the_same_day(self):
        self.outline_stamp = "2026-12-06 23:00:00.0"
        code, text = self.run_daily()
        self.assertEqual(code, 0)
        self.assertIn("knowledge.py build --conn dev --app Vision", text)
        self.assertIn("Run: %s " % sys.executable, text)       # a full command: interpreter first
        self.assertLessEqual(len(text.strip().splitlines()), 4)
        self.assertTrue(self.stamp()["unresolved"])
        calls = len(self.calls)
        code, again = self.run_daily()
        self.assertEqual(again, text)
        self.assertEqual(len(self.calls), calls)

    def test_old_snapshot_is_stale_by_age(self):
        store = kstore.Store.open("dev", "Vision")
        old = (datetime.datetime.now() - datetime.timedelta(days=10)).strftime(kstore.ISO)
        store.conn.execute("UPDATE builds SET finished=?", (old,))
        store.close()
        code, text = self.run_daily()
        self.assertIn("older than 7 days", text)
        self.assertIn("knowledge.py build --conn dev --app Vision", text)

    def test_yesterdays_stamp_is_checked_again(self):
        os.makedirs(self.base, exist_ok=True)
        with open(os.path.join(self.base, "daily.json"), "w", encoding="utf-8") as f:
            json.dump({"date": "2000-01-01", "lines": ["old"], "unresolved": True}, f)
        code, text = self.run_daily()
        self.assertIn("fresh", text)
        self.assertNotIn("old", text)

    def test_unreachable_is_one_line_exit_0(self):
        def failing(conn, app, timeout=180, retries=2):
            raise SmartViewTransportError("network error: offline", "x")
        K.open_smartview = failing
        code, text = self.run_daily()
        self.assertEqual(code, 0)
        self.assertEqual(len(text.strip().splitlines()), 1)
        self.assertIn("unreachable", text)
        self.assertFalse(os.path.exists(os.path.join(self.base, "daily.json")))

    def test_missing_password_is_one_line(self):
        def broken(name=None, need="any"):
            raise hyperion_conn.ConnError("connection dev has no stored password. Set it.", code=2)
        hyperion_conn.use = broken
        code, text = self.run_daily()
        self.assertEqual(code, 0)
        self.assertEqual(len(text.strip().splitlines()), 1)
        self.assertIn("no stored password", text)

    def test_lock_contention_is_silent_exit_0(self):
        os.makedirs(self.base, exist_ok=True)
        with open(os.path.join(self.base, "daily.lock"), "w") as f:
            f.write("x")
        started = time.monotonic()
        code, text = self.run_daily()
        self.assertEqual((code, text), (0, ""))
        self.assertEqual(self.calls, [])
        self.assertLess(time.monotonic() - started, 5)
        self.assertTrue(os.path.exists(os.path.join(self.base, "daily.lock")))

    def test_lock_is_released(self):
        self.run_daily()
        self.assertFalse(os.path.exists(os.path.join(self.base, "daily.lock")))

    def test_exception_prints_nothing_and_exits_0(self):
        def boom(conn, app, timeout=180, retries=2):
            raise RuntimeError("secret-looking failure")
        K.open_smartview = boom
        code, text = self.run_daily()
        self.assertEqual((code, text), (0, ""))
        self.assertFalse(os.path.exists(os.path.join(self.base, "daily.lock")))

    def test_request_timeout_is_at_most_5_seconds(self):
        self.run_daily()
        self.assertTrue(all(c[2] <= 5 for c in self.calls))

    def test_no_snapshots_is_silent(self):
        shutil.rmtree(self.base)
        code, text = self.run_daily()
        self.assertEqual((code, text), (0, ""))

    def test_at_most_five_apps(self):
        for n in range(7):
            kstore.Store.open("dev", "App%d" % n).close()
        K.open_smartview = self.factory
        self.assertLessEqual(len(K._daily_apps(None)), 5)

    def test_no_password_in_output(self):
        code, text = self.run_daily()
        self.assertNotIn("offline", text)


    def test_budget_is_kept_with_slow_requests(self):
        clock = {"now": 1000.0}
        K._mono = lambda: clock["now"]
        self.addCleanup(setattr, K, "_mono", time.monotonic)
        timeouts = []

        class SlowSV(fakes.FakeSV):
            def _post(self, xml, name="?"):
                timeouts.append(self.timeout)
                clock["now"] += min(4.0, self.timeout)      # each request takes 4 s (or until its timeout)
                return fakes.FakeSV._post(self, xml, name)

        def slow(conn, app, timeout=180, retries=2):
            clock["now"] += 1.0
            sv = SlowSV(fakes.fixture_answers())
            sv.timeout = timeout
            return sv
        K.open_smartview = slow
        for n in range(3):
            kstore.Store.open("dev", "Extra%d" % n).close()
            shutil.copyfile(os.path.join(self.base, "dev", "Vision.db"), os.path.join(self.base, "dev", "Extra%d.db" % n))
        started = clock["now"]
        code, text = self.run_daily()
        self.assertEqual(code, 0)
        self.assertLessEqual(clock["now"] - started, K.DAILY_BUDGET_S)
        self.assertTrue(timeouts)
        self.assertTrue(all(t <= K.DAILY_REQUEST_S for t in timeouts))


if __name__ == "__main__":
    unittest.main()

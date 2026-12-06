"""R1-20: local command log (contracts section 11)."""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))

import klog


def read_lines(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(x) for x in f.read().splitlines() if x.strip()]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = os.environ.get("HYPERION_KNOWLEDGE_DIR")
        os.environ["HYPERION_KNOWLEDGE_DIR"] = os.path.join(self.tmp.name, "k")
        self.base = os.path.join(self.tmp.name, "k")
        self.path = os.path.join(self.base, "knowledge.log")

    def tearDown(self):
        if self.saved is None:
            os.environ.pop("HYPERION_KNOWLEDGE_DIR", None)
        else:
            os.environ["HYPERION_KNOWLEDGE_DIR"] = self.saved
        self.tmp.cleanup()

    def event(self, **extra):
        ev = {"verb": "value", "q": "Cash Q3  FY13", "members": ["Cash", "Q3"],
              "status": "ok", "ms": 120, "code": 0}
        ev.update(extra)
        return ev


class TestWrite(Base):
    def test_writes_one_json_line_with_contract_fields(self):
        klog.log(self.event())
        rows = read_lines(self.path)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(sorted(row), sorted(["t", "verb", "q", "members", "status", "ms", "code"]))
        self.assertEqual(row["verb"], "value")
        self.assertEqual(row["members"], ["Cash", "Q3"])
        self.assertEqual(row["status"], "ok")
        self.assertEqual(row["ms"], 120)
        self.assertEqual(row["code"], 0)

    def test_q_is_normalized(self):
        klog.log(self.event(q="  Cash   “Q3” "))
        self.assertEqual(read_lines(self.path)[0]["q"], klog.sem_text.normalize("  Cash   “Q3” "))

    def test_appends_and_time_stamp_is_iso_local(self):
        klog.log(self.event(), base=self.base)
        klog.log(self.event(verb="explain"), base=self.base)
        rows = read_lines(self.path)
        self.assertEqual([r["verb"] for r in rows], ["value", "explain"])
        self.assertRegex(rows[0]["t"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$")

    def test_base_argument_overrides_env(self):
        other = os.path.join(self.tmp.name, "other")
        klog.log(self.event(), base=other)
        self.assertTrue(os.path.exists(os.path.join(other, "knowledge.log")))
        self.assertFalse(os.path.exists(self.path))

    def test_missing_fields_are_omitted_not_invented(self):
        klog.log({"verb": "find"}, base=self.base)
        row = read_lines(self.path)[0]
        self.assertEqual(sorted(row), ["t", "verb"])


class TestNoSecrets(Base):
    def test_secret_keys_passed_in_are_not_written(self):
        ev = self.event(password="S3cret-pw-123", token="tok-abc-999", session_id="sess-XYZ-777",
                        ecid="ecid-555", values=[1234.5], cookie="JSESSIONID=abc")
        klog.log(ev, base=self.base)
        with open(self.path, encoding="utf-8") as f:
            text = f.read()
        for secret in ("S3cret-pw-123", "tok-abc-999", "sess-XYZ-777", "ecid-555", "1234.5", "JSESSIONID"):
            self.assertNotIn(secret, text)
        self.assertNotIn("password", text)
        self.assertNotIn("session_id", text)


class TestRotation(Base):
    def test_rotates_at_cap_and_keeps_two_backups(self):
        with mock.patch.object(klog, "MAX_BYTES", 200):
            for i in range(60):
                klog.log(self.event(members=["M%03d" % i]), base=self.base)
        self.assertTrue(os.path.exists(self.path))
        self.assertTrue(os.path.exists(self.path + ".1"))
        self.assertTrue(os.path.exists(self.path + ".2"))
        self.assertFalse(os.path.exists(self.path + ".3"))

    def test_newest_lines_stay_in_active_file_and_order_is_kept(self):
        with mock.patch.object(klog, "MAX_BYTES", 200):
            for i in range(60):
                klog.log(self.event(members=["M%03d" % i]), base=self.base)
        last = read_lines(self.path)[-1]["members"][0]
        self.assertEqual(last, "M059")
        older = read_lines(self.path + ".1")[-1]["members"][0]
        self.assertLess(older, last)

    def test_no_rotation_below_cap(self):
        klog.log(self.event(), base=self.base)
        klog.log(self.event(), base=self.base)
        self.assertFalse(os.path.exists(self.path + ".1"))

    def test_log_failure_never_raises(self):
        os.makedirs(self.base, exist_ok=True)
        blocker = os.path.join(self.base, "blocker")
        with open(blocker, "w") as f:
            f.write("x")
        klog.log(self.event(), base=blocker)          # base is a file: must not raise

    @unittest.skipUnless(os.name == "posix", "POSIX modes")
    def test_log_file_is_private(self):
        klog.log(self.event(), base=self.base)
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)

    def test_real_cap_is_five_megabytes(self):
        self.assertEqual(klog.MAX_BYTES, 5 * 1024 * 1024)


if __name__ == "__main__":
    unittest.main()

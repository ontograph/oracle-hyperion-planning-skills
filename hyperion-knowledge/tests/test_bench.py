"""W4: speed of resolve and find on a large synthetic snapshot.
Run: HYPERION_BENCH=1 python3.13 tests/test_bench.py   (skipped without HYPERION_BENCH=1; HYPERION_BENCH_FACTOR scales the limits)."""
import json
import os
import shutil
import sys
import tempfile
import time
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
sys.path.insert(0, HERE)

import kstore
import knowledge
import sem_resolve

MEMBERS = 20000
BATCH = 2000
LIMIT_S = 0.3


def _vocab_rows(i):
    """The four vocabulary rows of member i: name, code, label and description."""
    name = "acct%05d" % i
    topic = "ledger" if i % 50 == 0 else "journal"
    desc = "Long description of %s line number %d" % (topic, i)
    rows = [("name", name, name), ("code", "%05d" % i, "%05d" % i),
            ("label:English", "Cost item %d" % i, "cost item %d" % i), ("description", desc, desc.lower())]
    return [{"cube": "Plan1", "dim": "Account", "member": name, "kind": k, "text": t, "norm": n} for k, t, n in rows]


def build_store(base):
    """A finished build with MEMBERS members in one cube and four vocabulary rows each."""
    store = kstore.Store.open("dev", "Vision", base=base)
    bid = store.begin_build("admin")
    store.commit_chunk(bid, {}, {"dims": [{"cube": "Plan1", "dim": "Account", "type": "Account"}],
                                 "time_model": [{"cube": "Plan1", "json": json.dumps({})}],
                                 "rules": [{"rule_id": "r%d" % i, "name": "Rule %d" % i, "kind": "rule",
                                            "plan_type": "Plan1", "script_hash": "h",
                                            "json": json.dumps({"script": "FIX(&CurYr) acct%05d; ENDFIX" % i})}
                                           for i in range(200)]})
    for start in range(0, MEMBERS, BATCH):
        ids = range(start, min(start + BATCH, MEMBERS))
        members = [{"cube": "Plan1", "dim": "Account", "name": "acct%05d" % i, "generation": 0 if i == 0 else 1,
                    "parent": None, "ord": i} for i in ids]
        vocab = [row for i in ids for row in _vocab_rows(i)]
        store.commit_chunk(bid, {}, {"members": members, "vocab": vocab})
    store.finish_build(bid, {}, {}, [])
    return store


@unittest.skipUnless(os.environ.get("HYPERION_BENCH") == "1", "set HYPERION_BENCH=1 to run the benchmark")
class BenchTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.store = build_store(cls.tmp)
        cls.limit = LIMIT_S * float(os.environ.get("HYPERION_BENCH_FACTOR", "1"))

    @classmethod
    def tearDownClass(cls):
        cls.store.close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def timed(self, label, fn, strict=True):
        started = time.time()
        result = fn()
        took = time.time() - started
        print("bench %-10s %.3f s (limit %.2f s)" % (label, took, self.limit))
        if strict:
            self.assertLess(took, self.limit, "%s took %.3f s" % (label, took))
        return result

    def resolve(self, text):
        return lambda: sem_resolve.resolve(text, self.store, {})

    def test_exact(self):
        r = self.timed("exact", self.resolve("acct12345"))
        self.assertEqual(r["members"], {"Account": ["acct12345"]})

    def test_prefix(self):
        r = self.timed("prefix", self.resolve("acct1234"))
        self.assertEqual(r["ambiguous"], ["acct1234"])
        self.assertEqual(len(r["candidates"]["acct1234"]), 10)

    def test_fuzzy(self):
        r = self.timed("fuzzy", self.resolve("axct12345"))
        self.assertEqual(r["ambiguous"], ["axct12345"])
        self.assertEqual(r["candidates"]["axct12345"][0]["member"], "acct12345")

    def test_unmatched(self):
        r = self.timed("unmatched", self.resolve("zzzqqqxx"))
        self.assertEqual(r["unmatched"], ["zzzqqqxx"])

    def test_find(self):
        ns = types.SimpleNamespace(question="What does the word 'ledger' match?", more=False)
        out = self.timed("find", lambda: knowledge._find(ns, self.store, {}, "bench"))
        self.assertEqual(out["status"], "ok")
        self.assertEqual(len(out["data"]["members"]["Account"]), 10)
        ns = types.SimpleNamespace(question="What does the word 'journal' match?", more=False)
        self.timed("find-all", lambda: knowledge._find(ns, self.store, {}, "bench"),
                   strict=False)  # worst case, reported only: the word is in 19,600 members
        ns = types.SimpleNamespace(question="Which rules mention CurYr?", more=False)
        out = self.timed("find-rule", lambda: knowledge._find(ns, self.store, {}, "bench"))
        self.assertTrue(out["data"]["rules"])


if __name__ == "__main__":
    unittest.main()

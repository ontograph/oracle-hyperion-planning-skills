"""Build orchestration (sem_build.build, derive_time_model) and make_store. Offline: FakeSV only. Run: python3.13 tests/test_build.py"""
import datetime
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
sys.path.insert(0, HERE)

import sem_build as B  # noqa: E402
import conventions  # noqa: E402
import kstore  # noqa: E402
from fakes import FakeSV, fixture_answers, make_store  # noqa: E402
from hyperion_sv import SmartViewTransportError  # noqa: E402

NOT_VALID = b'<exception errcode="10005" type="error"><desc>Not a valid request</desc></exception>'
TABLES = ("dims", "members", "vocab", "props", "smart_lists", "smart_list_entries", "subvars", "time_model", "rules", "rule_forms")


class FakeClock(object):
    """Clock that advances by `step` seconds on every reading."""

    def __init__(self, step):
        self.now, self.step = 0.0, step

    def __call__(self):
        self.now += self.step
        return self.now


def run_build(sv, store, **kw):
    kw.setdefault("sleep", lambda s: None)
    return B.build(sv, store, "Vision", "admin", **kw)


def snapshot(store):
    """Every data row of the active build as sorted tuples per table (build id left out)."""
    bid = store.active_build()["id"]
    out = {}
    for table in TABLES:
        rows = store.conn.execute("SELECT * FROM %s WHERE build=?" % table, (bid,)).fetchall()
        out[table] = sorted(tuple(r[k] for k in r.keys() if k != "build") for r in rows)
    return out


class BuildTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for var in ("HYPERION_CONN_DIR", "HYPERION_KNOWLEDGE_DIR", "HYPERION_CONVENTIONS_DIR"):
            os.environ[var] = os.path.join(self.tmp.name, var)
            self.addCleanup(os.environ.pop, var, None)
        self.store = kstore.Store.open("dev", "Vision", base=os.path.join(self.tmp.name, "k"))
        self.addCleanup(self.store.close)

    def new_store(self, name):
        store = kstore.Store.open("dev", name, base=os.path.join(self.tmp.name, "k"))
        self.addCleanup(store.close)
        return store


class FullBuildTests(BuildTestCase):
    def test_full_build_finishes_with_counts_and_signals(self):
        sv = FakeSV(fixture_answers())
        out = run_build(sv, self.store)
        self.assertEqual((out["status"], out["code"]), ("ok", 0))
        active = self.store.active_build()
        self.assertEqual(active["status"], "ok")
        self.assertEqual(active["counts"]["cubes"], 2)
        self.assertEqual(active["counts"]["dims"], 14)
        self.assertEqual(active["counts"]["excluded_dims"], 0)
        self.assertEqual(active["signals"]["outline_stamp"], {"Plan1": "2026-12-05 16:39:50.0", "Plan2": "2026-12-05 16:39:50.0"})
        self.assertEqual(active["signals"]["last_refresh_job"], "20261205163950")
        self.assertEqual(len(active["signals"]["rule_hash"]), 64)

    def test_store_reads_decode_json_and_find_the_data(self):
        run_build(FakeSV(fixture_answers()), self.store)
        self.assertEqual(self.store.cubes(), ["Plan1", "Plan2"])
        self.assertEqual(self.store.props("Plan1", "Account", "1110")["TimeBalance"], "Balance")
        self.assertEqual(self.store.props("Plan1", "Account", "6110")["PlanningAccountType"], "Expense")
        self.assertEqual(self.store.subvars("Plan1")["CurYr"], "FY13")
        self.assertEqual(self.store.smart_lists()[0]["name"], "Method")
        self.assertIn("Allocate Plan Targets", [r["name"] for r in self.store.rules("rule")])
        self.assertEqual([m["name"] for m in self.store.members("Plan1", "Year")][:2], ["Year", "No Year"])
        kinds = {v["kind"] for v in self.store.vocab(cube="Plan1", dim="Account")}
        self.assertTrue({"name", "code", "alias:Default", "label:Default", "alias:English", "label:English"} <= kinds)

    def test_time_model_row_per_cube(self):
        run_build(FakeSV(fixture_answers()), self.store)
        model = self.store.time_model("Plan2")
        self.assertEqual(model["quarters"]["Q3"], ["Jul", "Aug", "Sep"])
        self.assertEqual(model["years"], ["No Year", "FY12", "FY13", "FY14"])
        self.assertEqual(model["special"], ["BegBalance"])

    def test_props_only_for_accounts_scenario_version(self):
        run_build(FakeSV(fixture_answers()), self.store)
        self.assertEqual(self.store.props("Plan1", "Entity", "TD"), {})
        self.assertEqual(self.store.props("Plan1", "Version", "Working")["_dim"], "Version")

    def test_make_store_returns_an_active_build(self):
        store = make_store(os.path.join(self.tmp.name, "ms"))
        self.addCleanup(store.close)
        self.assertEqual(store.cubes(), ["Plan1", "Plan2"])
        self.assertEqual(store.props("Plan1", "Account", "1110")["TimeBalance"], "Balance")
        empty = make_store(os.path.join(self.tmp.name, "ms2"), build=False)
        self.addCleanup(empty.close)
        self.assertIsNone(empty.active_build())

    def test_excluded_dimension_is_a_warning_and_counted(self):
        conventions.save("Vision", {"app": "Vision", "exclude_dims": ["Product"]})
        sv = FakeSV(fixture_answers())
        run_build(sv, self.store)
        active = self.store.active_build()
        self.assertIn("dimension Product excluded (not collected)", active["warnings"])
        self.assertEqual(active["counts"]["excluded_dims"], 1)
        self.assertEqual(self.store.members("Plan1", "Product"), [])
        self.assertEqual(len(self.store.dims("Plan1")), 7)


class ResumeTests(BuildTestCase):
    def test_tiny_budget_gives_the_same_rows_as_one_run(self):
        run_build(FakeSV(fixture_answers()), self.store)
        want = snapshot(self.store)
        other = self.new_store("Other")
        clock, stops, out = FakeClock(10), 0, None
        while True:
            out = run_build(FakeSV(fixture_answers()), other, budget_s=15, clock=clock)
            if out["status"] == "ok":
                break
            stops += 1
            self.assertEqual((out["status"], out["code"], out["next"]), ("stop", 0, "build --app Vision"))
            self.assertRegex(out["say"][0], r"^Build \d+% done \(stage \w+\)\.$")
            self.assertLess(stops, 500)
        self.assertGreater(stops, 10)
        self.assertEqual(snapshot(other), want)
        self.assertEqual(len(other.conn.execute("SELECT id FROM builds").fetchall()), 1)

    def test_throttle_sleeps_by_the_injected_sleep(self):
        slept = []
        run_build(FakeSV(fixture_answers()), self.store, throttle_per_s=5, sleep=slept.append)
        self.assertTrue(slept and all(s > 0 for s in slept))
        self.assertGreater(sum(slept), 1)

    def test_transport_error_leaves_the_build_resumable(self):
        calls = {"n": 0}

        def flaky(xml):
            calls["n"] += 1
            if calls["n"] == 3:
                raise SmartViewTransportError("offline", "GetMemberInformation")
            return fixture_answers()["GetMemberInformation"](xml)
        answers = dict(fixture_answers(), GetMemberInformation=flaky)
        with self.assertRaises(SmartViewTransportError):
            run_build(FakeSV(answers), self.store)
        status = self.store.conn.execute("SELECT status FROM builds").fetchall()
        self.assertEqual([r[0] for r in status], ["running"])
        self.assertIsNotNone(self.store.resume())
        out = run_build(FakeSV(fixture_answers()), self.store)
        self.assertEqual(out["status"], "ok")
        reference = self.new_store("Ref")
        run_build(FakeSV(fixture_answers()), reference)
        self.assertEqual(snapshot(self.store), snapshot(reference))


class WarningTests(BuildTestCase):
    def test_member_info_error_becomes_a_warning(self):
        info = fixture_answers()["GetMemberInformation"]
        answers = dict(fixture_answers(), GetMemberInformation=lambda xml: NOT_VALID if "6110" in xml else info(xml))
        out = run_build(FakeSV(answers), self.store)
        self.assertEqual(out["status"], "ok")
        active = self.store.active_build()
        self.assertIn("member 6110: 10005", active["warnings"])
        self.assertEqual(self.store.props("Plan1", "Account", "6110"), {})
        self.assertEqual(self.store.props("Plan1", "Account", "1110")["TimeBalance"], "Balance")
        self.assertRegex(out["say"][1], r"warnings, first: member 6110: 10005")


class AllowListTests(BuildTestCase):
    def test_only_allowed_request_names_are_sent(self):
        sv = FakeSV(fixture_answers())
        run_build(sv, self.store)
        self.assertTrue(set(sv.sent) <= B.ALLOWED, sorted(set(sv.sent) - B.ALLOWED))
        self.assertFalse(set(sv.sent) & B.REFUSED)
        self.assertIn("OpenCube", sv.sent)

    def test_open_cube_precedes_dimension_and_outline_requests(self):
        sv = FakeSV(fixture_answers())
        run_build(sv, self.store)
        self.assertEqual(sv.sent[:3], ["ListCubes", "OpenCube", "EnumDims"])
        for i, name in enumerate(sv.sent):
            if name in ("EnumMembersForDimForCube", "GetOutline", "GetMemberInformation"):
                self.assertIn("OpenCube", sv.sent[:i])


class TimeModelTests(unittest.TestCase):
    DIMS = [{"dim": "Period", "type": "Time"}, {"dim": "Year", "type": "Year"}, {"dim": "Account", "type": "Accounts"}]

    @staticmethod
    def members(dim, items):
        """[(name, generation)] -> member rows with parent from the generation stack."""
        rows, stack = [], []
        for i, (name, gen) in enumerate(items):
            del stack[gen:]
            rows.append({"dim": dim, "name": name, "generation": gen, "parent": stack[-1] if stack else None, "ord": i})
            stack.append(name)
        return rows

    def test_vision_like_time_and_year(self):
        from fakes import FIXTURE_DIM_MEMBERS
        rows = self.members("Period", [(n, g) for n, g, _ in FIXTURE_DIM_MEMBERS["Period"]])
        rows += self.members("Year", [(n, g) for n, g, _ in FIXTURE_DIM_MEMBERS["Year"]])
        model = B.derive_time_model(self.DIMS, rows)
        self.assertEqual(model["months"], ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"])
        self.assertEqual(model["quarters"], {"Q1": ["Jan", "Feb", "Mar"], "Q2": ["Apr", "May", "Jun"],
                                             "Q3": ["Jul", "Aug", "Sep"], "Q4": ["Oct", "Nov", "Dec"]})
        self.assertEqual(model["years"], ["No Year", "FY12", "FY13", "FY14"])
        self.assertEqual(model["special"], ["BegBalance"])
        self.assertEqual(model["dts"], {})

    def test_ytd_and_no_quarters(self):
        rows = self.members("Period", [("Period", 0), ("Jan", 1), ("Feb", 1), ("YTD", 1)])
        model = B.derive_time_model(self.DIMS, rows)
        self.assertEqual((model["months"], model["quarters"], model["special"]), (["Jan", "Feb"], {}, []))
        self.assertEqual(model["dts"], {"YTD": "YTD"})

    def test_no_time_dimension(self):
        model = B.derive_time_model([{"dim": "Account", "type": "Accounts"}], [])
        self.assertEqual(model, {"months": [], "quarters": {}, "years": [], "dts": {}, "special": []})

    def test_works_with_sem_time(self):
        import sem_text
        import sem_time
        from fakes import FIXTURE_DIM_MEMBERS
        rows = self.members("Period", [(n, g) for n, g, _ in FIXTURE_DIM_MEMBERS["Period"]])
        rows += self.members("Year", [(n, g) for n, g, _ in FIXTURE_DIM_MEMBERS["Year"]])
        model = B.derive_time_model(self.DIMS, rows)
        res = sem_time.parse_time(sem_text.tokens("cash in Q3 FY13"), model, {}, {})
        self.assertEqual((res["periods"], res["years"]), (["Jul", "Aug", "Sep"], ["FY13"]))


class FailureTests(BuildTestCase):
    """A unit that raises a non-transport exception must not block the build forever."""

    @staticmethod
    def broken():
        def boom(xml):
            raise ValueError("bad member data")
        return FakeSV(dict(fixture_answers(), EnumMembersForDimForCube=boom))

    def test_third_failure_on_one_cursor_fails_the_build_and_the_next_run_starts_fresh(self):
        first = None
        for n in (1, 2):
            with self.assertRaises(ValueError):
                run_build(self.broken(), self.store)
            found = self.store.resume()
            self.assertIsNotNone(found, "after failure %d the build is still resumable" % n)
            first = first or found[0]
            self.assertEqual(found[0], first)
            self.assertEqual(sum(found[1]["failures"].values()), n)
        with self.assertRaises(ValueError):
            run_build(self.broken(), self.store)
        self.assertIsNone(self.store.resume())
        status = self.store.conn.execute("SELECT status FROM builds WHERE id=?", (first,)).fetchone()[0]
        self.assertEqual(status, "failed")
        out = run_build(FakeSV(fixture_answers()), self.store)
        self.assertEqual(out["status"], "ok")
        self.assertNotEqual(self.store.active_build()["id"], first)

    def test_running_build_older_than_twelve_hours_is_restarted_and_says_so(self):
        old = self.store.begin_build("admin")
        started = (datetime.datetime.now() - datetime.timedelta(days=3)).strftime(kstore.ISO)
        self.store.conn.execute("UPDATE builds SET started=? WHERE id=?", (started, old))
        out = run_build(FakeSV(fixture_answers()), self.store)
        self.assertEqual(out["status"], "ok")
        self.assertIn("older than 12 hours", " ".join(out["say"]))
        self.assertEqual(self.store.conn.execute("SELECT status FROM builds WHERE id=?", (old,)).fetchone()[0], "failed")
        self.assertNotEqual(self.store.active_build()["id"], old)

    def test_young_running_build_is_resumed(self):
        young = self.store.begin_build("admin")
        out = run_build(FakeSV(fixture_answers()), self.store)
        self.assertEqual(self.store.active_build()["id"], young)
        self.assertNotIn("older than", " ".join(out["say"]))


if __name__ == "__main__":
    unittest.main()

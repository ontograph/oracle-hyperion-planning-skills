"""Review round 11: regression tests for the confirmed defects (one class per item). Offline: fakes only.
Run: python3.13 tests/test_review_r11.py"""
import json
import os
import shlex
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
sys.path.insert(0, HERE)

import answer as A  # noqa: E402
import conventions  # noqa: E402
import fakes  # noqa: E402
import forms_text  # noqa: E402
import knowledge as K  # noqa: E402
import kstore  # noqa: E402
import sem_build as B  # noqa: E402
import test_build as TB  # noqa: E402
import value_query as V  # noqa: E402
from test_cli import CliBase  # noqa: E402

TRICKY = ["R&D", "x$(id)", "a`id`b", "%PATH%", 'say "hi"', "it's", "a;b|c>d", "back\\slash", "*?[x]", "~user", "!event"]


def members_xml(members):
    return fakes._xml_bytes("res_EnumMembersForDimForCube", mbrs=[m[0] for m in members], gens=[m[1] for m in members],
                            alss=[m[2] for m in members])


def extra_accounts(per_cube):
    """EnumMembersForDimForCube answer: the fixture Account members plus extra (name, gen, alias) members per cube."""
    def answer(xml):
        for cube, extra in per_cube.items():
            if "<cube>%s</cube>" % cube in xml and "<dim>Account</dim>" in xml:
                return members_xml(fakes.FIXTURE_DIM_MEMBERS["Account"] + list(extra))
        return fakes._members_answer(xml)
    return answer


def build_into(base, answers):
    """A finished fixture build (connection dev, application Vision) in folder base with the given FakeSV answers."""
    store = kstore.Store.open("dev", "Vision", base=base)
    out = B.build(fakes.FakeSV(answers), store, "Vision", "admin", budget_s=10 ** 9, throttle_per_s=0, sleep=lambda s: None)
    assert out["status"] == "ok", out
    return store


class EnvCase(unittest.TestCase):
    """Temporary HYPERION_* folders."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for var in ("HYPERION_CONN_DIR", "HYPERION_KNOWLEDGE_DIR", "HYPERION_CONVENTIONS_DIR"):
            old = os.environ.get(var)
            os.environ[var] = os.path.join(self.tmp.name, var)
            self.addCleanup(self._restore, var, old)
        self.base = os.environ["HYPERION_KNOWLEDGE_DIR"]

    @staticmethod
    def _restore(var, old):
        if old is None:
            os.environ.pop(var, None)
        else:
            os.environ[var] = old


# ---------------------------------------------------------------- 1. quoting

class QuotingTest(unittest.TestCase):
    def test_quote_arg_is_posix_on_every_os(self):
        for windows in (True, False, None):
            for text in TRICKY:
                self.assertEqual(A.quote_arg(text, windows), shlex.quote(text), (windows, text))
                self.assertEqual(shlex.split(A.quote_arg(text, windows)), [text])

    def test_newline_and_nul_are_refused(self):
        for text in ("a\nb", "a\rb", "a\x00b"):
            with self.assertRaises(ValueError):
                A.quote_arg(text)

    def test_windows_paths_use_forward_slashes_and_posix_quotes(self):
        cmd = A.full_command(["value", "R&D %PATH%"], "C:\\my skill\\scripts\\knowledge.py", windows=True,
                             python="C:\\Program Files\\Python 3\\python.exe")
        self.assertEqual(cmd, "'C:/Program Files/Python 3/python.exe' 'C:/my skill/scripts/knowledge.py' value 'R&D %PATH%'")
        self.assertEqual(shlex.split(cmd)[3], "R&D %PATH%")

    def test_value_query_has_no_private_quoting(self):
        self.assertFalse(hasattr(V, "_quote_arg"))
        self.assertEqual(V._rerun("x$(id) a`id`b"), "value " + A.quote_arg("x$(id) a`id`b"))


class QuotingCliTest(CliBase):
    def test_reruns_round_trip_through_a_posix_shell_parse(self):
        ReviewTwoApps.two_apps(self)
        for text in TRICKY:
            code, res, _ = self.run_cli("find", text)
            self.assertEqual(res["status"], "ask", (text, res))
            for option in res["options"]:
                self.assertEqual(shlex.split(option["rerun"])[3], text)

    def test_newline_in_a_question_becomes_a_space(self):
        ReviewTwoApps.two_apps(self)
        code, res, _ = self.run_cli("find", "cash\nFY13")
        self.assertEqual(res["status"], "ask", res)
        for option in res["options"]:
            self.assertNotIn("\n", option["rerun"])
            self.assertEqual(shlex.split(option["rerun"])[3], "cash FY13")


class ReviewTwoApps(object):
    @staticmethod
    def two_apps(case):
        case.snapshot()
        import shutil
        shutil.copyfile(os.path.join(case.base, "dev", "Vision.db"), os.path.join(case.base, "dev", "Other.db"))


# ---------------------------------------------------------------- 2, 8, 9. trace and forms text

class TraceTextTest(EnvCase):
    def setUp(self):
        super().setUp()
        self.store = fakes.make_store(os.path.join(self.tmp.name, "k"))
        self.addCleanup(self.store.close)

    def trace(self, *members):
        res = forms_text.trace("x", self.store, [{"member": m, "dim": None} for m in members])
        return res, " ".join(res["say"])

    def test_parents_are_shown_not_entered(self):
        for member in ("YearTotal", "Q3"):
            res, text = self.trace(member)
            kinds = [e["kind"] for e in res["data"]["edges"]]
            self.assertIn("SHOWS", kinds, member)
            self.assertNotIn("INPUTS", kinds, member)
            self.assertIn("shown (it is a parent, so it is calculated, not entered)", text)
            self.assertNotIn("can be entered", text)
            self.assertNotIn("may be entered", text)

    def test_level0_member_with_unknown_storage_may_be_entered(self):
        res, text = self.trace("1110")
        inputs = [e for e in res["data"]["edges"] if e["kind"] == "INPUTS"]
        self.assertTrue(inputs)
        self.assertEqual(set(e["confidence"] for e in inputs), {"approx"})
        self.assertIn("may be entered", text)
        self.assertNotIn("can be entered", text)

    def set_props(self, dim, member, props):
        bid = self.store.active_build()["id"]
        self.store.conn.execute("DELETE FROM props WHERE build=? AND dim=? AND member=?", (bid, dim, member))
        for cube in self.store.cubes():
            self.store.conn.execute("INSERT INTO props(build, cube, dim, member, json) VALUES (?,?,?,?,?)",
                                    (bid, cube, dim, member, json.dumps(props)))
        self.store.conn.commit()

    def test_dynamic_calc_label_only_and_shared_members_are_not_entered(self):
        for storage in ("Dynamic Calc", "Label Only", "Shared Member"):
            self.set_props("Period", "Jan", {"DataStorage": storage})
            res, text = self.trace("Jan")
            self.assertNotIn("INPUTS", [e["kind"] for e in res["data"]["edges"]], storage)
            self.assertNotIn("entered on", text)

    def test_stored_level0_member_can_be_entered_exactly(self):
        self.set_props("Period", "Jan", {"DataStorage": "Store"})
        res, text = self.trace("Jan")
        inputs = [e for e in res["data"]["edges"] if e["kind"] == "INPUTS"]
        self.assertEqual(set(e["confidence"] for e in inputs), {"exact"})
        self.assertIn("can be entered", text)

    def test_ancestor_sentence_names_each_member(self):
        res, text = self.trace("100", "110")
        lines = [s for s in res["say"] if "is not shown itself" in s]
        self.assertEqual(len(lines), 2, res["say"])
        self.assertTrue(lines[0].startswith("100 is not shown itself, but its ancestor "), lines[0])
        self.assertTrue(lines[1].startswith("110 is not shown itself, but its ancestor "), lines[1])
        self.assertIn("TD", lines[0])
        self.assertNotEqual(lines[0], lines[1])

    def add_unknown_flags(self, rule="Allocate Plan Targets", form="Revenue Input"):
        bid = self.store.active_build()["id"]
        self.store.conn.execute("DELETE FROM rule_forms WHERE build=? AND form=?", (bid, form))
        self.store.conn.execute("INSERT INTO rule_forms(build, rule_name, form, ord) VALUES (?,?,?,0)", (bid, rule, form))
        self.store.conn.commit()

    def test_unknown_run_flags_are_not_read_as_not_run(self):
        self.add_unknown_flags()
        text = " ".join(forms_text.describe_form("Revenue Input", self.store)["say"])
        self.assertNotIn("not run on save", text)
        self.assertIn("not known", text)
        res = forms_text.trace("what happens when Revenue Input is saved", self.store, [])
        said = " ".join(res["say"])
        self.assertNotIn("none is set to run on save", said)
        self.assertIn("not known", said)

    def test_attached_edge_with_unknown_run_on_save_is_approx(self):
        self.add_unknown_flags()
        res = forms_text.trace("x", self.store, [{"member": "1110", "dim": "Account"}])
        attached = [e for e in res["data"]["edges"] if e["kind"] == "ATTACHED" and e["to"] == "Allocate Plan Targets"]
        if not attached:                       # the rule may not write 1110: check the edge helper directly
            edges = []
            forms_text._attach_edges(self.store, edges, {"name": "Allocate Plan Targets", "steps": []})
            attached = edges
        self.assertTrue(attached)
        self.assertEqual(set(e["confidence"] for e in attached), {"approx"})

    def test_line_of_does_not_claim_line_one(self):
        self.assertIsNone(forms_text._line_of('FIX("A")\n"B" = 1;\nENDFIX', 'Missing->"X"'))
        self.assertEqual(forms_text._line_of('FIX("A")\n"B" = 1;\nENDFIX', "B"), 2)


# ---------------------------------------------------------------- 3. build lock held around cleanup and restart

class BuildLockCliTest(CliBase):
    def foreign_lock(self):
        path = kstore.db_path("dev", "Vision") + ".lock"
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write("99999 someone-else")
        return path

    def test_second_build_keeps_the_running_builds_database(self):
        store = kstore.Store.open("dev", "Vision")
        running = store.begin_build("admin")            # no unit committed yet: looks empty to the cleanup
        store.close()
        lock = self.foreign_lock()
        code, res, _ = self.run_cli("build", "--app", "Vision")
        self.assertEqual((code, res["status"]), (0, "stop"), res)
        self.assertIn("already running", " ".join(res["say"]))
        self.assertTrue(os.path.exists(kstore.db_path("dev", "Vision")))
        store = kstore.Store.open("dev", "Vision")
        self.addCleanup(store.close)
        self.assertEqual(store.resume()[0], running)
        self.assertTrue(os.path.exists(lock))

    def test_restart_does_not_fail_another_process_build(self):
        store = kstore.Store.open("dev", "Vision")
        running = store.begin_build("admin")
        store.commit_chunk(running, {"stage": "members", "cursor": {"i": 1}}, {})
        store.close()
        self.foreign_lock()
        code, res, _ = self.run_cli("build", "--app", "Vision", "--restart")
        self.assertEqual(res["status"], "stop", res)
        store = kstore.Store.open("dev", "Vision")
        self.addCleanup(store.close)
        self.assertEqual(store.conn.execute("SELECT status FROM builds WHERE id=?", (running,)).fetchone()[0], "running")

    def test_schema_reset_waits_for_the_lock(self):
        self.snapshot()
        store = kstore.Store.open("dev", "Vision")
        store.conn.execute("UPDATE meta SET value='999' WHERE key='schema_version'")
        store.conn.commit()
        store.close()
        self.foreign_lock()
        self.run_cli("build", "--app", "Vision")
        store = kstore.Store.open("dev", "Vision")
        self.addCleanup(store.close)
        self.assertEqual(store.conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0], "999")


# ---------------------------------------------------------------- 4. lock token, takeover, release

class BuildLockTest(EnvCase):
    def setUp(self):
        super().setUp()
        self.path = os.path.join(self.tmp.name, "x.db.lock")

    def read(self):
        with open(self.path) as f:
            return f.read()

    def test_lock_holds_pid_and_token(self):
        lock = B.BuildLock(self.path)
        self.assertTrue(lock.acquire())
        pid, token = self.read().split()
        self.assertEqual(int(pid), os.getpid())
        self.assertGreaterEqual(len(token), 16)
        lock.release()
        self.assertFalse(os.path.exists(self.path))

    def test_release_keeps_a_lock_that_another_build_took_over(self):
        lock = B.BuildLock(self.path)
        self.assertTrue(lock.acquire())
        with open(self.path, "w") as f:
            f.write("4242 another-token")
        lock.release()
        self.assertEqual(self.read(), "4242 another-token")

    def test_stale_lock_is_taken_over_with_our_token(self):
        with open(self.path, "w") as f:
            f.write("4242 old-token")
        old = time.time() - B.LOCK_STALE_S - 60
        os.utime(self.path, (old, old))
        lock = B.BuildLock(self.path)
        self.assertTrue(lock.acquire())
        self.assertEqual(self.read().split()[0], str(os.getpid()))
        self.assertNotIn("old-token", self.read())
        lock.release()
        self.assertFalse(os.path.exists(self.path))

    def test_staleness_is_checked_again_before_the_takeover(self):
        with open(self.path, "w") as f:
            f.write("4242 live-token")
        mtime = os.path.getmtime(self.path)
        readings = iter([mtime + B.LOCK_STALE_S + 100] + [mtime + 1] * 10)   # stale at first look, fresh at the re-check
        lock = B.BuildLock(self.path, now=lambda: next(readings))
        self.assertFalse(lock.acquire())
        self.assertEqual(self.read(), "4242 live-token")


# ---------------------------------------------------------------- 5, 6. every cube; no rerun that leads nowhere

class CubesCliTest(CliBase):
    def build(self, per_cube):
        store = build_into(self.base, dict(fakes.fixture_answers(), EnumMembersForDimForCube=extra_accounts(per_cube)))
        store.close()

    def test_explain_an_account_only_in_plan2(self):
        self.build({"Plan2": [("4999", 1, "4999: Plan Two Bonus")]})
        code, res, _ = self.run_cli("explain", "4999")
        self.assertEqual(res["status"], "ok", res)
        self.assertIn("4999 is a member of the Account dimension", " ".join(res["say"]))

    def test_trace_an_account_only_in_plan2(self):
        self.build({"Plan2": [("4999", 1, "4999: Plan Two Bonus")]})
        code, res, _ = self.run_cli("trace", "4999")
        self.assertEqual(res["status"], "ok", res)                     # resolved in Plan2, not an ask about '4999'
        self.assertIn("No form or rule in the snapshot is known to show, enter or write this.", res["say"])

    def test_value_an_account_only_in_plan2(self):
        self.build({"Plan2": [("4999", 1, "4999: Plan Two Bonus")]})
        code, res, _ = self.run_cli("value", "4999 Sep FY13 working forecast")
        self.assertEqual(res["status"], "ok", res)
        self.assertIn("[Vision].[Plan2]", self.xmla.sent[0])

    def test_same_phrase_meaning_different_members_in_two_cubes_asks(self):
        self.build({"Plan1": [("4998", 1, "4998: Zork")], "Plan2": [("4997", 1, "4997: Zork")]})
        code, res, _ = self.run_cli("explain", "zork")
        self.assertEqual(res["status"], "ask", res)
        labels = " ".join(o["label"] for o in res["options"])
        self.assertIn("4998", labels)
        self.assertIn("4997", labels)

    def test_trace_offers_no_empty_rerun(self):
        self.snapshot()
        code, res, _ = self.run_cli("trace", "flurbo")
        for option in res.get("options") or []:
            self.assertTrue(shlex.split(option["rerun"])[3].strip(), option)
        self.assertEqual(res["status"], "stop", res)
        self.assertIn("find", " ".join(res["say"]))

    def test_value_offers_no_empty_rerun(self):
        self.snapshot()
        code, res, _ = self.run_cli("value", "flurbo")
        for option in res.get("options") or []:
            self.assertTrue(shlex.split(option["rerun"])[3].strip(), option)
        self.assertEqual(res["status"], "stop", res)


# ---------------------------------------------------------------- 7. an ask fits in 2048 bytes

class AskSizeTest(CliBase):
    def test_long_question_with_two_unmatched_words_fits(self):
        self.snapshot()
        question = "vable receivab" + " the" * 72 + " a?"          # two unmatched words, each with a suggestion
        self.assertEqual(len(question), 305)
        code, res, text = self.run_cli("value", question, "--conn", "dev", "--app", "Vision")
        line = text.strip().splitlines()[-1]
        self.assertLessEqual(len(line[len("RESULT "):].encode("utf-8")), A.MAX_BYTES)
        self.assertEqual(res["status"], "ask")
        self.assertGreaterEqual(len(res["options"]), 2)
        self.assertLessEqual(len(res["question"]), 300)
        for option in res["options"]:
            self.assertEqual(shlex.split(option["rerun"])[2], "value")

    def test_fit_shrinks_question_then_options_then_labels(self):
        reruns = [{"label": "L%d " % i + "y" * 300, "rerun": "value " + "z" * 300} for i in range(6)]
        outcome = A.ask("src", "q" * 1000, reruns)
        parsed = json.loads(A._fit(outcome, A.MAX_BYTES))
        self.assertLessEqual(len(json.dumps(parsed, ensure_ascii=False, separators=(",", ":")).encode("utf-8")), A.MAX_BYTES)
        self.assertLessEqual(len(parsed["question"]), 300)
        self.assertGreaterEqual(len(parsed["options"]), 2)
        self.assertEqual(parsed["options"][0]["rerun"], "value " + "z" * 300)


# ---------------------------------------------------------------- 10. descriptions are stored and used

class DescriptionTest(CliBase):
    def test_member_descriptions_are_stored_and_explained(self):
        def answer(xml):
            if "<dim>Account</dim>" in xml:
                members = fakes.FIXTURE_DIM_MEMBERS["Account"]
                descs = ["" if m[0] != "1210" else "Money customers owe us" for m in members]
                return fakes._xml_bytes("res_EnumMembersForDimForCube", mbrs=[m[0] for m in members],
                                        gens=[m[1] for m in members], alss=[m[2] for m in members], descriptions=descs)
            return fakes._members_answer(xml)
        store = build_into(self.base, dict(fakes.fixture_answers(), EnumMembersForDimForCube=answer))
        rows = [v for v in store.vocab(kind_prefix="description") if v["member"] == "1210"]
        store.close()
        self.assertTrue(rows)
        self.assertEqual(rows[0]["text"], "Money customers owe us")
        code, res, _ = self.run_cli("explain", "1210")
        self.assertIn("Description: Money customers owe us.", " ".join(res["say"]))


# ---------------------------------------------------------------- 11. one form walk per build

class FormWalkTest(TB.BuildTestCase):
    def test_list_documents_is_walked_once(self):
        sv = fakes.FakeSV(fakes.fixture_answers())
        out = TB.run_build(sv, self.store)
        self.assertEqual(out["status"], "ok")
        self.assertEqual(sv.sent.count("ListDocuments"), 1, sv.sent)
        self.assertEqual(self.store.active_build()["counts"]["rule_forms"] > 0, True)
        self.assertEqual(self.store.active_build()["counts"]["forms"], 1)


# ---------------------------------------------------------------- 12. budget leaves room for one request timeout

class Clock(object):
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class BudgetTest(TB.BuildTestCase):
    def test_no_unit_starts_in_the_last_30_seconds(self):
        clock, starts = Clock(), []

        class Slow(fakes.FakeSV):
            def _post(self, xml, name="?"):
                starts.append(clock.t)
                clock.t += 1.0                         # every request takes one second
                return super()._post(xml, name)
        out = TB.run_build(Slow(fakes.fixture_answers()), self.store, clock=clock, budget_s=60)
        self.assertEqual(out["status"], "stop")
        self.assertLessEqual(max(starts), 60 - 30 + 5, "a request started too close to the end of the budget")

    def test_build_requests_are_not_retried(self):
        seen = []
        K_open = K.open_smartview

        def record(conn, app, timeout=180, retries=2):
            seen.append((timeout, retries))
            raise OSError("offline")
        K.open_smartview = record
        try:
            K._build("dev", "Vision", {"role": "admin"})
        except OSError:
            pass
        finally:
            K.open_smartview = K_open
        self.assertEqual(seen, [(30, 0)])


# ---------------------------------------------------------------- 13. proposed conventions

class ConventionsCliTest(CliBase):
    def full_budget_build(self):
        original = B.build
        B.build = lambda sv, store, app, role, **kw: original(sv, store, app, role, budget_s=10 ** 9, throttle_per_s=0,
                                                              sleep=lambda s: None)
        self.addCleanup(setattr, B, "build", original)

    def test_build_writes_proposed_conventions_once(self):
        self.full_budget_build()
        code, res, _ = self.run_cli("build", "--app", "Vision")
        self.assertEqual(res["status"], "ok", res)
        path = os.path.join(conventions.conventions_dir(), "Vision.json")
        self.assertTrue(os.path.exists(path))
        self.assertIn("Proposed conventions written to %s; nothing is confirmed until the owner confirms it." % path,
                      " ".join(res["say"]))
        with open(path, encoding="utf-8") as f:
            conv = json.load(f)
        statuses = [e.get("status") for s in conventions.ENTRY_SECTIONS for e in (conv.get(s) or {}).values()]
        self.assertTrue(statuses)
        self.assertEqual(set(statuses), {"proposed"})
        conventions.confirm("Vision", "defaults", "Scenario", "Owner")
        before = os.path.getmtime(path)
        code, res, _ = self.run_cli("build", "--app", "Vision", "--restart")
        self.assertNotIn("Proposed conventions written", " ".join(res["say"]))
        self.assertEqual(conventions.load("Vision")["defaults"]["Scenario"]["status"], "confirmed")
        self.assertEqual(os.path.getmtime(path), before)

    def test_status_counts_unconfirmed_defaults(self):
        self.snapshot()
        code, res, _ = self.run_cli("status")
        self.assertEqual(res["data"]["unconfirmed_defaults"], 3)
        self.assertIn("3 of the Scenario/Version/Year defaults are not confirmed", " ".join(res["say"]))
        conventions.save("Vision", {"app": "Vision", "defaults": {
            "Scenario": {"member": "Forecast", "status": "confirmed", "confirmed_by": "O", "confirmed_on": "2026-12-06"},
            "Version": {"member": "Working", "status": "proposed"}}})
        code, res, _ = self.run_cli("status")
        self.assertEqual(res["data"]["unconfirmed_defaults"], 2)


if __name__ == "__main__":
    unittest.main()

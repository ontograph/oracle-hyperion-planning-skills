"""Build robustness and speed (card W1): lock, replay, rules cursor, in-loop budget, dead sessions, batches, shared dimensions,
outline change. Offline: FakeSV only. Run: python3.13 tests/test_build_robust.py"""
import json
import os
import re
import sys
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
sys.path.insert(0, HERE)

import sem_build as B  # noqa: E402
import kstore  # noqa: E402
import test_build as TB  # noqa: E402
from fakes import FakeSV, FIXTURES, _aliases_answer, _xml_bytes, fixture_answers  # noqa: E402
from hyperion_sv import SmartViewError  # noqa: E402

SESSION_GONE = b'<exception errcode="20001" type="error"><desc>no valid credentials</desc></exception>'


class ManualClock(object):
    """Clock that only moves when a test sets .t."""

    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def forms_xml(names):
    """ListDocuments answer with the given forms in the root folder."""
    n = len(names)
    return ('<?xml version="1.0" standalone="yes"?><res_ListDocuments><forms><names enc="1">%s</names><types enc="1">%s</types>'
            '<planTypes enc="1">%s</planTypes><descriptions enc="1">%s</descriptions></forms></res_ListDocuments>'
            % ("|".join(names), "|".join(["8"] * n), "|".join(["Plan1"] * n), "|".join(["x"] * n))).encode("utf-8")


class LockTests(TB.BuildTestCase):
    def lock_path(self):
        return self.store.path + ".lock"

    def test_second_build_gets_a_stop_while_the_first_runs(self):
        other = self.new_store("Vision")          # same file: a second process
        inner = {}

        def dims(xml):
            if "out" not in inner:
                inner["out"] = TB.run_build(FakeSV(fixture_answers()), other)
            return "EnumDims"
        out = TB.run_build(FakeSV(dict(fixture_answers(), EnumDims=dims)), self.store)
        self.assertEqual(out["status"], "ok")
        second = inner["out"]
        self.assertEqual((second["status"], second["code"], second["next"]), ("stop", 0, None))
        self.assertTrue(second["say"][0].startswith("A build of Vision is already running"))
        self.assertEqual(len(self.store.conn.execute("SELECT id FROM builds").fetchall()), 1)
        self.assertFalse(os.path.exists(self.lock_path()), "the lock is released at the end")

    def test_lock_is_released_after_an_error(self):
        def boom(xml):
            raise ValueError("bad")
        with self.assertRaises(ValueError):
            TB.run_build(FakeSV(dict(fixture_answers(), EnumMembersForDimForCube=boom)), self.store)
        self.assertFalse(os.path.exists(self.lock_path()))

    def test_fresh_lock_blocks_and_stale_lock_is_taken_over(self):
        with open(self.lock_path(), "w") as f:
            f.write("999")
        out = TB.run_build(FakeSV(fixture_answers()), self.store)
        self.assertEqual(out["status"], "stop")
        self.assertTrue(os.path.exists(self.lock_path()), "the other build's lock is not removed")
        old = time.time() - B.LOCK_STALE_S - 60
        os.utime(self.lock_path(), (old, old))
        out = TB.run_build(FakeSV(fixture_answers()), self.store)
        self.assertEqual(out["status"], "ok")
        self.assertFalse(os.path.exists(self.lock_path()))


class ReplayTests(TB.BuildTestCase):
    def test_a_replayed_unit_adds_no_rows(self):
        TB.run_build(FakeSV(fixture_answers()), self.store)
        want = TB.snapshot(self.store)
        other = self.new_store("Other")
        clock = TB.FakeClock(10)
        out = TB.run_build(FakeSV(fixture_answers()), other, budget_s=15, clock=clock)
        self.assertEqual(out["status"], "stop")
        bid, early = other.resume()
        for _ in range(12):                      # a few more units, then pretend the last commits were lost
            TB.run_build(FakeSV(fixture_answers()), other, budget_s=15, clock=clock)
        other.conn.execute("UPDATE builds SET state=? WHERE id=?", (json.dumps(early), bid))
        while TB.run_build(FakeSV(fixture_answers()), other, budget_s=15, clock=clock)["status"] != "ok":
            pass
        self.assertEqual(TB.snapshot(other), want)
        for table, cols in (("members", "cube, dim, name"), ("props", "cube, dim, member"),
                            ("vocab", "cube, dim, member, kind, norm")):
            rows = other.conn.execute("SELECT %s, COUNT(*) AS n FROM %s GROUP BY %s HAVING n > 1" % (cols, table, cols)).fetchall()
            self.assertEqual(rows, [], table)


class RulesCursorTests(TB.BuildTestCase):
    def test_rules_stage_resumes_in_the_middle_of_the_forms(self):
        forms = ["F%d" % i for i in range(1, 46)]
        clock, asked = ManualClock(), []
        fixture_rules = fixture_answers().get("EnumBusinessRulesForForm", "EnumBusinessRulesForForm")

        def rules_for_form(xml):
            form = re.search(r"<form>(.*?)</form>", xml).group(1)
            asked.append(form)
            if form == "F25":
                clock.t = 1000.0                 # the budget is gone in the middle of the batch
            return fixture_rules
        answers = dict(fixture_answers(), ListDocuments=forms_xml(forms), EnumBusinessRulesForForm=rules_for_form)
        out = TB.run_build(FakeSV(answers), self.store, clock=clock)
        self.assertEqual((out["status"], out["next"]), ("stop", "build --app Vision"))
        bid, state = self.store.resume()
        self.assertEqual((state["stage"], state["cursor"]), ("rules", {"p": "forms", "off": 25}))
        self.assertEqual(asked, forms[:25])
        clock.t = 2000.0
        out = TB.run_build(FakeSV(answers), self.store, clock=clock, budget_s=60)
        self.assertEqual(out["status"], "ok")
        self.assertEqual(asked, forms, "every form asked exactly once")
        self.assertEqual(self.store.active_build()["counts"]["rule_forms"], 45)

    def test_batches_are_twenty_forms(self):
        self.assertEqual(B.FORM_BATCH, 20)
        forms = ["F%d" % i for i in range(1, 46)]
        answers = dict(fixture_answers(), ListDocuments=forms_xml(forms))
        clock = TB.FakeClock(0.001)
        steps = set()
        while True:
            out = TB.run_build(FakeSV(answers), self.store, clock=clock, budget_s=0)
            found = self.store.resume()
            if out["status"] == "ok":
                break
            if found[1]["stage"] == "rules" and found[1]["cursor"].get("p") == "forms":
                steps.add(found[1]["cursor"]["off"])
            self.assertLess(len(steps), 100)
        self.assertEqual(self.store.active_build()["counts"]["rule_forms"], 45)

    def test_no_rules_means_no_form_walk(self):
        sv = FakeSV(fixture_answers())
        out = TB.run_build(sv, self.store)
        self.assertEqual(out["status"], "ok")
        self.assertIn("EnumBusinessRulesForForm", sv.sent)


class InLoopBudgetTests(TB.BuildTestCase):
    def test_member_info_loop_stops_early_and_the_cursor_records_the_position(self):
        clock, seen = ManualClock(), [0]
        info = fixture_answers()["GetMemberInformation"]

        def counted(xml):
            seen[0] += 1
            if seen[0] == 3:
                clock.t = 1000.0
            return info(xml)
        answers = dict(fixture_answers(), GetMemberInformation=counted)
        out = TB.run_build(FakeSV(answers), self.store, clock=clock)
        self.assertEqual(out["status"], "stop")
        bid, state = self.store.resume()
        self.assertEqual((state["stage"], state["cursor"]), ("props", {"i": 0, "off": 3}))
        self.assertEqual(self.store.conn.execute("SELECT COUNT(*) FROM props").fetchone()[0], 3)
        clock.t = 5000.0
        out = TB.run_build(FakeSV(answers), self.store, clock=clock)
        self.assertEqual(out["status"], "ok")
        ref = self.new_store("Ref")
        TB.run_build(FakeSV(fixture_answers()), ref)
        self.assertEqual(TB.snapshot(self.store), TB.snapshot(ref))

    def test_collectors_check_the_stop_callable_before_each_member(self):
        calls = []
        out = B.collect_member_info(FakeSV(), "Plan1", "Account", ["1110", "1210", "6110"], stop=lambda: calls.append(1) or len(calls) >= 2)
        self.assertEqual((out["done"], len(out["props"])), (2, 2))
        out = B.collect_form_rules(FakeSV(), ["A", "B", "C"], {"Financial Statements - Forecast"}, stop=lambda: True)
        self.assertEqual(out["done"], 1)

    def test_at_least_one_member_is_done_even_when_over_budget(self):
        out = B.collect_member_info(FakeSV(), "Plan1", "Account", ["1110", "1210"], stop=lambda: True)
        self.assertEqual(out["done"], 1)


class SessionTests(TB.BuildTestCase):
    def test_expired_session_is_not_a_failure_strike(self):
        answers = dict(fixture_answers(), GetMemberInformation=SESSION_GONE)
        for _ in range(4):
            with self.assertRaises(SmartViewError) as ctx:
                TB.run_build(FakeSV(answers), self.store)
            self.assertEqual(ctx.exception.code, "20001")
        found = self.store.resume()
        self.assertIsNotNone(found, "the build is still resumable after 4 expired sessions")
        self.assertFalse(found[1].get("failures"))
        self.assertEqual(TB.run_build(FakeSV(fixture_answers()), self.store)["status"], "ok")

    def test_expired_session_in_member_info_is_not_a_warning(self):
        with self.assertRaises(SmartViewError):
            B.collect_member_info(FakeSV(dict(GetMemberInformation=SESSION_GONE)), "Plan1", "Account", ["1110"])

    def test_other_errors_still_count_and_warn(self):
        self.assertTrue(B.is_dead_connection(SmartViewError("20001", "x", "r")))
        self.assertFalse(B.is_dead_connection(SmartViewError("10005", "x", "r")))


class BatchAndThrottleTests(TB.BuildTestCase):
    def test_alias_requests_carry_at_most_200_members(self):
        names = ["M%d" % i for i in range(450)]
        sizes = []
        members = fixture_answers()["EnumMembersForDimForCube"]

        def many(xml):
            if "<dim>Account</dim>" in xml:
                return _xml_bytes("res_EnumMembersForDimForCube", mbrs=["Account"] + names, gens=[0] + [1] * 450, alss=[""] * 451)
            return members(xml)

        def aliases(xml):
            sizes.append(len(re.search(r"<mbrs>(.*?)</mbrs>", xml, re.S).group(1).split("|")))
            return _aliases_answer(xml)
        answers = dict(fixture_answers(), EnumMembersForDimForCube=many, EnumAliases=aliases)
        out = TB.run_build(FakeSV(answers), self.store)
        self.assertEqual(out["status"], "ok")
        self.assertEqual(B.ALIAS_BATCH, 200)
        self.assertEqual(max(sizes), 200)
        self.assertIn(51, sizes)                 # 451 members: 200 + 200 + 51
        self.assertEqual(sorted(self.store.members("Plan1", "Account"), key=lambda m: m["ord"])[-1]["name"], "M449")

    def test_pause_is_latency_aware(self):
        clock, slept = ManualClock(), []
        run = B._Run(None, self.store, "Vision", 1, B._fresh_state({}), clock, slept.append, 5)
        run.pace()                                # first request: no wait
        clock.t = 0.05
        run.pace()                                # 0.05 s passed: wait the other 0.15 s
        clock.t = 0.5
        run.pace()                                # the request itself took longer than 0.2 s: no wait
        self.assertEqual(len(slept), 1)
        self.assertAlmostEqual(slept[0], 0.15)
        run.throttle_per_s = 0
        run.pace()
        self.assertEqual(len(slept), 1)


class SharedDimensionTests(TB.BuildTestCase):
    @staticmethod
    def count(sv, name):
        return len([n for n in sv.sent if n == name])

    def test_identical_dimension_of_a_later_cube_is_copied_not_requested(self):
        reused = FakeSV(fixture_answers())
        out = TB.run_build(reused, self.store)
        self.assertEqual(self.store.active_build()["counts"]["reused_dims"], 7)
        original = B._Run.find_twin
        B._Run.find_twin = lambda self, cube, dim, names: None
        self.addCleanup(setattr, B._Run, "find_twin", original)
        plain_store = self.new_store("Plain")
        plain = FakeSV(fixture_answers())
        TB.run_build(plain, plain_store)
        self.assertEqual(plain_store.active_build()["counts"]["reused_dims"], 0)
        self.assertEqual(out["status"], "ok")
        for name in ("EnumAliases", "GetMemberInformation"):
            self.assertGreater(self.count(plain, name), 0)
            self.assertEqual(self.count(reused, name) * 2, self.count(plain, name), name)
        self.assertEqual(TB.snapshot(self.store), TB.snapshot(plain_store))

    def test_a_different_member_list_is_not_reused(self):
        members = fixture_answers()["EnumMembersForDimForCube"]

        def changed(xml):
            if "<cube>Plan2</cube>" in xml and "<dim>Account</dim>" in xml:
                return _xml_bytes("res_EnumMembersForDimForCube", mbrs=["Account", "1110", "9999"], gens=[0, 1, 1],
                                  alss=["Account", "1110: Cash", "9999: New"])
            return members(xml)
        out = TB.run_build(FakeSV(dict(fixture_answers(), EnumMembersForDimForCube=changed)), self.store)
        self.assertEqual(out["status"], "ok")
        self.assertEqual(self.store.active_build()["counts"]["reused_dims"], 6)
        self.assertEqual([m["name"] for m in self.store.members("Plan2", "Account")], ["Account", "1110", "9999"])
        self.assertEqual(self.store.props("Plan2", "Account", "1110")["TimeBalance"], "Balance")


class OutlineChangeTests(TB.BuildTestCase):
    def outline_answers(self, changed_call):
        with open(os.path.join(FIXTURES, "GetOutline.xml"), "rb") as f:
            raw = f.read()
        calls = [0]

        def outline(xml):
            calls[0] += 1
            return raw.replace(b"2026-12-05 16:39:50.0", b"2026-12-06 08:00:00.0") if calls[0] == changed_call else raw
        return dict(fixture_answers(), GetOutline=outline)

    def test_outline_that_changed_during_the_build_warns_and_stays_stale(self):
        out = TB.run_build(FakeSV(self.outline_answers(3)), self.store)       # calls: 1,2 dims stage; 3,4 outline stage
        self.assertEqual(out["status"], "ok")
        active = self.store.active_build()
        self.assertIn("outline of Plan1 changed during the build", active["warnings"])
        self.assertNotIn("outline of Plan2 changed during the build", active["warnings"])
        self.assertEqual(active["signals"]["outline_stamp"]["Plan1"], "2026-12-05 16:39:50.0", "the stamp from the start is kept")
        live = {"outline_stamp": {"Plan1": "2026-12-06 08:00:00.0", "Plan2": "2026-12-05 16:39:50.0"}}
        self.assertIn("outline", kstore.staleness(active, live))

    def test_unchanged_outline_gives_no_warning(self):
        TB.run_build(FakeSV(fixture_answers()), self.store)
        self.assertFalse([w for w in self.store.active_build()["warnings"] if "changed during" in w])

    def test_running_limit_is_twelve_hours(self):
        self.assertEqual(B.MAX_RUNNING_HOURS, 12)


if __name__ == "__main__":
    unittest.main()

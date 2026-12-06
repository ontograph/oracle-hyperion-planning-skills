"""R1-12: default POV (sem_resolve.default_pov). Run: python3.13 tests/test_default_pov.py"""
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
sys.path.insert(0, HERE)

import fakes
import sem_resolve as R

CONFIRMED = {"status": "confirmed", "confirmed_by": "NAME", "confirmed_on": "2026-12-07"}


def _confirmed(member):
    return dict(CONFIRMED, member=member)


def _proposed(member, evidence="found in outline"):
    return {"member": member, "status": "proposed", "evidence": evidence}


class DefaultPovTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.saved = dict((k, os.environ.get(k)) for k in
                          ("HYPERION_CONN_DIR", "HYPERION_KNOWLEDGE_DIR", "HYPERION_CONVENTIONS_DIR"))
        for k in self.saved:
            os.environ[k] = os.path.join(self.tmp, k.lower())
        self.store = fakes.make_store(os.environ["HYPERION_KNOWLEDGE_DIR"])

    def tearDown(self):
        self.store.close()
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.tmp, ignore_errors=True)

    def pov(self, text, conv=None):
        conv = conv or {}
        resolved = R.resolve(text, self.store, conv)
        return R.default_pov("Plan1", resolved, conv, self.store)

    def test_shape_and_nothing_resolved(self):
        out = self.pov("")
        self.assertEqual(sorted(out), ["assumed", "guessed", "members", "missing"])
        self.assertEqual(out["missing"], ["Year", "Scenario", "Version"])
        self.assertEqual(out["members"]["Account"], "Account")
        self.assertEqual(out["members"]["Product"], "No Product")
        self.assertEqual(out["members"]["Entity"], "No Entity")
        self.assertEqual(out["members"]["Period"], "Period")

    def test_each_default_has_one_sentence(self):
        out = self.pov("")
        self.assertEqual(len(out["assumed"]), len(out["members"]))
        for dim, member in out["members"].items():
            self.assertEqual(len([s for s in out["assumed"] if s.startswith(dim + " defaults to ") and member in s]), 1, dim)

    def test_covered_dims_are_left_alone(self):
        out = self.pov("cash Q3 FY13 working forecast")
        self.assertEqual(out["missing"], [])
        for dim in ("Account", "Period", "Year", "Scenario", "Version"):
            self.assertNotIn(dim, out["members"])
        self.assertEqual(sorted(out["members"]), ["Entity", "Product"])

    def test_eval_2_version_missing(self):
        out = self.pov("What was cash at the end of Q3 FY13 in the forecast?")
        self.assertEqual(out["missing"], ["Version"])

    def test_eval_7_scenario_missing(self):
        out = self.pov("Show me Sales East revenue")
        self.assertIn("Scenario", out["missing"])
        self.assertNotIn("Scenario", out["members"])

    def test_eval_15_version_missing(self):
        out = self.pov("Rent expense variance Q1 FY13 actual vs plan")
        self.assertEqual(out["missing"], ["Version"])

    def test_eval_14_and_19(self):
        self.assertEqual(self.pov("Opening balance of cash in FY13 working forecast")["missing"], [])
        out = self.pov("Cash this year in the working forecast")
        self.assertEqual(out["missing"], ["Year"])

    def test_proposed_default_is_never_used_for_scenario_version_year(self):
        conv = {"defaults": {"Scenario": _proposed("Forecast"), "Version": _proposed("Working"),
                             "Year": _proposed("FY13")}}
        out = self.pov("cash", conv)
        self.assertEqual(out["missing"], ["Year", "Scenario", "Version"])
        for dim in ("Scenario", "Version", "Year"):
            self.assertNotIn(dim, out["members"])

    def test_confirmed_default_is_used_and_named(self):
        conv = {"defaults": {"Scenario": _confirmed("Forecast"), "Version": _confirmed("Working")}}
        out = self.pov("cash FY13", conv)
        self.assertEqual(out["members"]["Scenario"], "Forecast")
        self.assertEqual(out["members"]["Version"], "Working")
        self.assertEqual(out["missing"], [])
        sentence = [s for s in out["assumed"] if s.startswith("Scenario")][0]
        self.assertIn("confirmed", sentence)
        self.assertIn("NAME", sentence)

    def test_confirmed_default_with_unknown_member_is_missing(self):
        out = self.pov("cash FY13", {"defaults": {"Scenario": _confirmed("Nope")}})
        self.assertIn("Scenario", out["missing"])

    def test_unnamed_confirmation_does_not_count(self):
        entry = {"member": "Forecast", "status": "confirmed"}
        out = self.pov("cash FY13", {"defaults": {"Scenario": entry}})
        self.assertIn("Scenario", out["missing"])

    def test_confirmed_default_for_year(self):
        out = self.pov("cash", {"defaults": {"Year": _confirmed("fy13")}})
        self.assertEqual(out["members"]["Year"], "FY13")
        self.assertNotIn("Year", out["missing"])

    def test_other_dim_convention_confirmed_and_proposed(self):
        conv = {"defaults": {"Entity": _confirmed("TD"), "Product": _proposed("No Product", "only member")}}
        out = self.pov("cash", conv)
        self.assertEqual(out["members"]["Entity"], "TD")
        self.assertEqual(out["members"]["Product"], "No Product")
        ent = [s for s in out["assumed"] if s.startswith("Entity")][0]
        prod = [s for s in out["assumed"] if s.startswith("Product")][0]
        self.assertIn("confirmed convention", ent)
        self.assertIn("proposed convention", prod)
        self.assertIn("only member", prod)

    def test_convention_beats_named_member(self):
        out = self.pov("cash", {"defaults": {"Product": _proposed("Product")}})
        self.assertEqual(out["members"]["Product"], "Product")

    def test_named_member_case_insensitive_and_top_fallback(self):
        orig = self.store.members

        def members(cube, dim):
            rows = orig(cube, dim)
            if dim == "Product":
                return [dict(m, name=m["name"].upper()) for m in rows]
            return rows
        self.store.members = members
        out = self.pov("")
        self.assertEqual(out["members"]["Product"], "NO PRODUCT")
        self.assertEqual(out["members"]["Account"], "Account")

    def test_resolved_dimension_is_not_defaulted(self):
        out = self.pov("1110 td")
        self.assertNotIn("Account", out["members"])
        self.assertNotIn("Entity", out["members"])


if __name__ == "__main__":
    unittest.main()

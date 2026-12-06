"""Live fixes of the first Vision build: form-POV defaults, prefix noise, composite forms. Offline.
Run: python3.13 tests/test_live_fixes.py"""
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
sys.path.insert(0, HERE)

import fakes
import sem_build as B
import sem_resolve as R
import value_query as V
from hyperion_sv import SmartViewError

SOURCE = "From DEV data (connection dev-admin, role admin)"
CONFIRMED = {"status": "confirmed", "confirmed_by": "NAME", "confirmed_on": "2026-12-07", "member": "000"}


class StoreCase(unittest.TestCase):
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

    def forms(self, spec):
        """Replace the form reads with {form: {"pov": {dim: cell}, "rows": [accounts], "composite": bool}}."""
        def axes(form):
            out = [{"axis": "pov", "dim": d, "member": c, "selection": c, "ord": 0} for d, c in spec[form]["pov"].items()]
            return out + [{"axis": "row", "dim": "Account", "member": a, "selection": a, "ord": i}
                          for i, a in enumerate(spec[form]["rows"])]
        self.store.form_axes = axes
        self.store.form = lambda name: ({"form": name, "cube": "Plan1", "composite": int(spec[name].get("composite", False))}
                                        if name in spec else None)
        self.store.forms_with_member = lambda dim, member: [
            {"form": f, "axis": "row", "dim": "Account", "member": member, "selection": member}
            for f in sorted(spec) if member in spec[f]["rows"]]

    def pov(self, text, conv=None):
        conv = conv or {}
        return R.default_pov("Plan1", R.resolve(text, self.store, conv), conv, self.store)


class FormPovTest(StoreCase):
    def test_no_entity_exists_but_form_pov_wins(self):
        names = [m["name"] for m in self.store.members("Plan1", "Entity")]
        self.assertTrue("TD" in names)
        self.forms({"Balance Sheet - Forecast": {"pov": {"Entity": "Total Department", "Product": "No Product"}, "rows": ["1110"]}})
        out = self.pov("cash")
        self.assertEqual(out["members"]["Entity"], "TD")
        self.assertIn("Entity defaults to TD (Total Department), the point of view of form Balance Sheet - Forecast, "
                      "which shows 1110.", out["assumed"])
        self.assertNotIn("Entity", out["guessed"])

    def test_real_fixture_form_gives_td(self):
        out = self.pov("1110")
        self.assertEqual(out["members"]["Entity"], "TD")
        self.assertIn("form Revenue Input", " ".join(out["assumed"]))

    def test_code_cell_and_alias_cell(self):
        self.forms({"F": {"pov": {"Entity": "TD"}, "rows": ["1110"]}})
        self.assertEqual(self.pov("cash")["members"]["Entity"], "TD")

    def test_disagreeing_forms_most_common_wins_and_others_named(self):
        self.forms({"A": {"pov": {"Entity": "TD"}, "rows": ["1110"]}, "B": {"pov": {"Entity": "100"}, "rows": ["1110"]},
                    "C": {"pov": {"Entity": "TD"}, "rows": ["1110"]}})
        out = self.pov("cash")
        self.assertEqual(out["members"]["Entity"], "TD")
        text = [s for s in out["assumed"] if s.startswith("Entity")][0]
        self.assertIn("forms A, C", text)
        self.assertIn("100 (form B)", text)

    def test_account_on_no_form_keeps_the_old_default(self):
        self.forms({"A": {"pov": {"Entity": "TD"}, "rows": ["1210"]}})
        out = self.pov("cash")
        self.assertEqual(out["members"]["Entity"], "No Entity")
        self.assertIn("Entity", out["guessed"])

    def test_no_account_keeps_the_old_default(self):
        out = self.pov("")
        self.assertEqual(out["members"]["Entity"], "No Entity")

    def test_composite_form_is_no_evidence(self):
        self.forms({"A": {"pov": {"Entity": "TD"}, "rows": ["1110"], "composite": True}})
        self.assertEqual(self.pov("cash")["members"]["Entity"], "No Entity")

    def test_scenario_version_year_never_come_from_a_form(self):
        self.forms({"A": {"pov": {"Scenario": "Forecast", "Version": "Working", "Year": "FY13", "Entity": "TD"},
                          "rows": ["1110"]}})
        out = self.pov("cash")
        self.assertEqual(out["missing"], ["Year", "Scenario", "Version"])
        for dim in ("Scenario", "Version", "Year"):
            self.assertNotIn(dim, out["members"])

    def test_confirmed_convention_beats_form_and_proposed_does_not(self):
        self.forms({"A": {"pov": {"Entity": "TD"}, "rows": ["1110"]}})
        out = self.pov("cash", {"defaults": {"Entity": CONFIRMED}})
        self.assertEqual(out["members"]["Entity"], "000")
        proposed = {"defaults": {"Entity": {"member": "100", "status": "proposed", "evidence": "x"}}}
        out = self.pov("cash", proposed)
        self.assertEqual(out["members"]["Entity"], "100")
        self.assertIn("Entity", out["guessed"])


class NoDataTest(StoreCase):
    def run_q(self, question):
        return V.run_value(question, fakes.FakeXmla(), self.store, {}, SOURCE)

    def test_empty_result_names_the_guessed_defaults(self):
        out = self.run_q("cash Sep FY13 working forecast")
        self.assertIn("no data for", out["say"][0])
        self.assertIn("Product = No Product", " ".join(out["say"][1:]))
        self.assertIn("Name the member", " ".join(out["say"][1:]))
        self.assertNotIn("Entity = ", " ".join(out["say"][1:]))

    def test_empty_result_with_only_form_evidence_has_no_guess_sentence(self):
        conv = {"defaults": {"Product": dict(CONFIRMED, member="No Product")}}
        out = V.run_value("cash Sep FY13 working forecast", fakes.FakeXmla(), self.store, conv, SOURCE)
        self.assertEqual(len(out["say"]), 1)


class PrefixNoiseTest(StoreCase):
    def test_at_most_one_prefix_line_in_the_picked_dimension(self):
        r = R.resolve("cash", self.store, {})
        lines = [a for a in r["assumed"] if "by prefix" in a]
        self.assertEqual(lines, ["also matched 1100 by prefix"])

    def test_other_dimension_prefix_match_is_dropped(self):
        state = R._State(R._build_index(self.store, "Plan1"), ["x"], [False])
        real = R._prefix_hits
        R._prefix_hits = lambda index, phrase, skip: {("Entity", "TD"): {}, ("Entity", "000"): {}}
        try:
            R._also_prefix(state, "x", set(), "Account")
        finally:
            R._prefix_hits = real
        self.assertEqual(state.assumed, [])

    def test_several_same_dimension_hits_give_one_line(self):
        state = R._State(R._build_index(self.store, "Plan1"), ["x"], [False])
        real = R._prefix_hits
        R._prefix_hits = lambda index, phrase, skip: {("Account", "1100"): {}, ("Account", "1210"): {}, ("Account", "6110"): {}}
        try:
            R._also_prefix(state, "x", set(), "Account")
        finally:
            R._prefix_hits = real
        self.assertEqual(state.assumed, ["also matched 1100 by prefix"])


class CompositeWarningTest(unittest.TestCase):
    def test_composite_is_skipped_without_request_or_warning(self):
        sv = fakes.FakeSV()
        out = B.collect_form_rules(sv, ["Dash"], {"x"}, composites={"Dash"})
        self.assertEqual((out["warnings"], out["rule_forms"], out["done"], sv.sent), ([], [], 1, []))

    def test_other_1000_and_60000_say_could_not_be_read(self):
        for code in ("1000", "60000"):
            def bad(xml, code=code):
                return ('<exception errcode="%s" type="error"><desc>no</desc></exception>' % code).encode()
            out = B.collect_form_rules(fakes.FakeSV({"EnumBusinessRulesForForm": bad}), ["X"], {"x"})
            self.assertEqual(out["warnings"], ["form X: could not be read (code %s)" % code])

    def test_collect_forms_wording(self):
        def bad(xml):
            return b'<exception errcode="1000" type="error"><desc>no</desc></exception>'
        out = B.collect_forms(fakes.FakeSV({"GetFormMembers": bad}), [{"name": "X", "type": "8", "plan_type": "Plan1"}])
        self.assertEqual(out["warnings"], ["form X: could not be read (code 1000)"])


if __name__ == "__main__":
    unittest.main()

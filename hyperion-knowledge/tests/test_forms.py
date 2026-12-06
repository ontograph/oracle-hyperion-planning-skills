"""W5: forms collection (GetFormMembers/GetFormProperties/GetCompositeForm/attach flags) and forms_text. Offline.
Run: python3.13 tests/test_forms.py"""
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
sys.path.insert(0, HERE)

import forms_text  # noqa: E402
import sem_build as B  # noqa: E402
import test_build as TB  # noqa: E402
from fakes import FakeSV, fixture_answers, make_store  # noqa: E402
from hyperion_sv import SmartViewError  # noqa: E402

COMPOSITE_LIST = (b'<?xml version="1.0" standalone="yes"?><res_ListDocuments><forms><names enc="1">Simple|Dash</names>'
                  b'<types enc="1">8|16</types><planTypes enc="1">Plan1|</planTypes><descriptions enc="1">a|b</descriptions>'
                  b'</forms></res_ListDocuments>')
FUNCTION_MEMBERS = (b'<?xml version="1.0" standalone="yes"?><res_GetFormMembers><cube>Plan1</cube><dims>'
                    b'<dim id="0" name="Scenario" type="none" pov="Plan" hidden="0" expand="1" selectedMbr=""/>'
                    b'<dim id="1" name="Entity" type="none" page="0" hidden="0" expand="1" selectedMbr="TD"/>'
                    b'<dim id="2" name="Account" type="none" row="0" hidden="0" expand="1" selectedMbr="">'
                    b'<mbrs enc="1">IDescendants(Account)|1110: Cash</mbrs></dim></dims></res_GetFormMembers>')
READ_ONLY = (b'<?xml version="1.0" standalone="yes"?><res_GetFormProperties><Hidden>0</Hidden><ReadOnly>1</ReadOnly>'
             b'</res_GetFormProperties>')


class CollectTests(unittest.TestCase):
    def test_real_form_rows(self):
        out = B.collect_form(FakeSV(), {"name": "Revenue Input", "folder": "/Forms", "type": "8", "plan_type": "Plan1",
                                        "description": "d"})
        form = out["forms"][0]
        self.assertEqual((form["cube"], form["read_only"], form["hidden"], form["composite"]), ("Plan1", 0, 0, 0))
        self.assertEqual(json.loads(form["props"])["SuppressMissingRows"], "1")
        axes = out["form_axes"]
        self.assertEqual(sorted(set(a["axis"] for a in axes)), ["column", "pov", "row"])
        pov = dict((a["dim"], a["member"]) for a in axes if a["axis"] == "pov")
        self.assertEqual(pov, {"Scenario": "Forecast", "Version": "Working", "Entity": "Total Department", "Product": "Total Product"})
        row = [a for a in axes if a["axis"] == "row"]
        self.assertEqual((row[0]["member"], row[0]["selection"], row[0]["ord"]), ("1110", "1110: Cash", 0))
        self.assertEqual(row[-1]["member"], "Total Liabilities and Owners Equity")

    def test_functions_and_page_keep_the_raw_text(self):
        sv = FakeSV({"GetFormMembers": FUNCTION_MEMBERS, "GetFormProperties": READ_ONLY})
        out = B.collect_form(sv, {"name": "F", "type": "8", "plan_type": "Plan1"})
        by = dict(((a["axis"], a["selection"]), a["member"]) for a in out["form_axes"])
        self.assertIsNone(by[("row", "IDescendants(Account)")])
        self.assertEqual(by[("row", "1110: Cash")], "1110")
        self.assertEqual(by[("page", "TD")], "TD")
        self.assertEqual(out["forms"][0]["read_only"], 1)

    def test_composite_is_stored_from_its_listing_without_a_data_request(self):
        # R11: GetCompositeForm returns the cell data of every part, so it is refused; parts are not read.
        sv = FakeSV()
        out = B.collect_form(sv, {"name": "Dash", "folder": "/Forms", "type": "16", "plan_type": ""})
        self.assertEqual(out["form_parts"], [])
        self.assertEqual((out["forms"][0]["composite"], out["form_axes"]), (1, []))
        self.assertEqual(sv.sent, [])

    def test_attach_flags(self):
        out = B.collect_form_rules(FakeSV(), ["Revenue Input"], {"Financial Statements - Forecast"})
        row = out["rule_forms"][0]
        self.assertEqual((row["run_on_save"], row["run_on_load"], row["hide_prompt"], row["use_mru"], row["rtp"], row["ord"]),
                         (1, 0, 1, 1, 1, 1))
        self.assertEqual(json.loads(row["flags"])["cube"], "Plan1")

    def test_one_bad_form_is_a_warning(self):
        def bad(xml):
            return b'<exception errcode="10005" type="error"><desc>no</desc></exception>'
        out = B.collect_forms(FakeSV({"GetFormMembers": bad}), [{"name": "X", "type": "8", "plan_type": "Plan1"}])
        self.assertEqual(out["warnings"], ["form X: 10005"])
        self.assertEqual(out["forms"][0]["form"], "X")
        self.assertEqual(out["form_axes"], [])

    def test_dead_session_propagates(self):
        gone = b'<exception errcode="20001" type="error"><desc>no valid credentials</desc></exception>'
        with self.assertRaises(SmartViewError):
            B.collect_forms(FakeSV({"GetFormProperties": gone}), [{"name": "X", "type": "8", "plan_type": ""}])

    def test_stop_is_asked_after_the_first_form(self):
        infos = [{"name": n, "type": "8", "plan_type": "Plan1"} for n in "ABC"]
        self.assertEqual(B.collect_forms(FakeSV(), infos, stop=lambda: True)["done"], 1)

    def test_allow_list(self):
        for name in ("GetFormMembers", "GetFormProperties"):
            self.assertIn(name, B.ALLOWED)
        for name in ("GetFormGridNoData", "GetCompositeForm"):    # R11: both return cell data
            self.assertNotIn(name, B.ALLOWED)
            self.assertIn(name, B.REFUSED)
        self.assertFalse(B.ALLOWED & B.REFUSED)

    def test_enum_dims_sends_the_alias_element(self):
        seen = []
        sv = FakeSV({"EnumDims": lambda xml: seen.append(xml) or "EnumDims"})
        B.collect_dims(sv, "Plan1")
        self.assertIn("<alsTbl>Default</alsTbl>", seen[0])
        self.assertIn("<cube>Plan1</cube>", seen[0])


class StageTests(TB.BuildTestCase):
    def test_forms_stage_stores_everything_and_composites(self):
        answers = dict(fixture_answers(), ListDocuments=COMPOSITE_LIST)
        sv = FakeSV(answers)
        out = TB.run_build(sv, self.store)
        self.assertEqual(out["status"], "ok", out["say"])
        counts = self.store.active_build()["counts"]
        self.assertEqual((counts["forms"], counts["form_parts"]), (2, 0))       # R11: composite parts are not read
        self.assertGreater(counts["form_axes"], 50)
        self.assertEqual(self.store.form("Dash")["composite"], 1)
        self.assertEqual(self.store.form_parts("Dash"), [])
        self.assertNotIn("GetCompositeForm", sv.sent)

    def test_forms_stage_is_independent_of_rules_and_resumes(self):
        names = ["F%d" % i for i in range(1, 46)]
        n = len(names)
        listing = ('<?xml version="1.0" standalone="yes"?><res_ListDocuments><forms><names enc="1">%s</names><types enc="1">%s</types>'
                   '<planTypes enc="1">%s</planTypes><descriptions enc="1">%s</descriptions></forms></res_ListDocuments>'
                   % ("|".join(names), "|".join(["8"] * n), "|".join(["Plan1"] * n), "|".join(["x"] * n))).encode("utf-8")
        answers = dict(fixture_answers(), ListDocuments=listing)
        clock, steps = TB.FakeClock(0.001), set()
        while True:
            out = TB.run_build(FakeSV(answers), self.store, clock=clock, budget_s=0)
            found = self.store.resume()
            if out["status"] == "ok":
                break
            if found[1]["stage"] == "forms" and found[1]["cursor"].get("p") == "forms":
                steps.add(found[1]["cursor"]["off"])
            self.assertLess(len(steps), 100)
        self.assertTrue(steps)
        self.assertEqual(self.store.active_build()["counts"]["forms"], 45)
        self.assertEqual(len(self.store.forms()), 45)


class DescribeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        for var in ("HYPERION_CONN_DIR", "HYPERION_KNOWLEDGE_DIR", "HYPERION_CONVENTIONS_DIR"):
            os.environ[var] = os.path.join(cls.tmp.name, var)
        cls.store = make_store(os.path.join(cls.tmp.name, "k"))

    @classmethod
    def tearDownClass(cls):
        cls.store.close()
        for var in ("HYPERION_CONN_DIR", "HYPERION_KNOWLEDGE_DIR", "HYPERION_CONVENTIONS_DIR"):
            os.environ.pop(var, None)
        cls.tmp.cleanup()

    def test_describe_real_form(self):
        res = forms_text.describe_form("Revenue Input", self.store)
        text = " ".join(res["say"])
        self.assertTrue(res["found"])
        self.assertLessEqual(len(res["say"]), 8)
        for want in ("plan type Plan1", "read-only: no", "Scenario Forecast", "Entity Total Department", "Rows: Account 1110: Cash",
                     "Year FY13", "Financial Statements - Forecast' runs on save", "no rule was run"):
            self.assertIn(want, text)
        self.assertNotIn("was run by", text)
        self.assertEqual(res["data"]["rules"][0]["run_on_save"], 1)

    def test_case_insensitive_and_near_names(self):
        self.assertTrue(forms_text.describe_form("revenue input", self.store)["found"])
        res = forms_text.describe_form("Revenu Inpt", self.store)
        self.assertFalse(res["found"])
        self.assertIn("Revenue Input", " ".join(res["say"]))

    def test_trace_member_direct_and_ancestor(self):
        res = forms_text.trace("where does cash come from", self.store, [{"member": "1110", "dim": "Account"}])
        edges = res["data"]["edges"]
        shows = [e for e in edges if e["kind"] == "SHOWS"]
        self.assertIn(("Revenue Input", "exact"), [(e["from"], e["confidence"]) for e in shows])
        self.assertEqual(["exact"], sorted(set(e["confidence"] for e in shows)))   # ancestor 1100 adds nothing on that form
        # R11: 1110 is level 0 but the snapshot has no storage property for it, so INPUTS is approx ("may be entered")
        inputs = [e for e in edges if e["kind"] == "INPUTS" and e["confidence"] == "approx"]
        self.assertTrue(inputs)
        writes = [e for e in edges if e["kind"] == "WRITES"]
        self.assertTrue(any("script line" in e["evidence"] for e in writes))
        attached = [e for e in edges if e["kind"] == "ATTACHED"]
        self.assertTrue(any(e["from"] == "Revenue Input" and e["to"] == "Financial Statements - Forecast" for e in attached))
        for e in edges:
            self.assertEqual(sorted(e), ["confidence", "evidence", "from", "kind", "to"])
            self.assertIn(e["confidence"], ("exact", "approx"))
        self.assertLessEqual(len(res["say"]), 8)
        self.assertIn("not on cell data", res["say"][-1])

    def test_direct_hit_hides_the_ancestor_sentence_for_that_form(self):
        text = " ".join(forms_text.trace("x", self.store, [{"member": "1110", "dim": "Account"}])["say"])
        self.assertIn("1110 is shown on form: Revenue Input", text)
        self.assertNotIn("Not shown itself", text)

    def test_ancestor_sentence_stays_for_a_form_without_a_direct_hit(self):
        res = forms_text.trace("x", self.store, [{"member": "100", "dim": None}])
        # R11: the sentence names the member and the ancestor
        self.assertIn("100 is not shown itself, but its ancestor TD is on: Revenue Input", " ".join(res["say"]))
        self.assertEqual(["approx"], sorted(set(e["confidence"] for e in res["data"]["edges"] if e["kind"] == "SHOWS")))

    def test_separator_names(self):
        for name in ("x---------x", "-----", "X------X", "====="):
            self.assertTrue(forms_text.is_separator(name), name)
        for name in ("Jan", "x", "1110: Cash", "Net-Income", "", None):
            self.assertFalse(forms_text.is_separator(name), name)

    def test_describe_form_hides_separator_members(self):
        self.assertTrue(any(a["member"] == "x---------x" for a in self.store.form_axes("Revenue Input")))
        res = forms_text.describe_form("Revenue Input", self.store)
        self.assertNotIn("x---------x", " ".join(res["say"]))
        self.assertNotIn("x---------x", json.dumps(res["data"]))

    def test_trace_skips_a_separator_member(self):
        res = forms_text.trace("x", self.store, [{"member": "x---------x", "dim": "Period"}])
        self.assertEqual(res["data"]["edges"], [])

    def test_trace_accepts_plain_names(self):
        res = forms_text.trace("x", self.store, ["1110"])
        self.assertTrue([e for e in res["data"]["edges"] if e["kind"] == "SHOWS"])

    def test_trace_save_of_a_form(self):
        res = forms_text.trace("what happens when Revenue Input is saved", self.store, [])
        text = " ".join(res["say"])
        self.assertIn("When Revenue Input is saved, these rules run: Financial Statements - Forecast", text)
        self.assertIn("They write:", text)
        writes = [e for e in res["data"]["edges"] if e["kind"] == "WRITES"]
        self.assertTrue(writes)
        self.assertTrue(all(e["confidence"] == "exact" and "script line" in e["evidence"] for e in writes))

    def test_trace_nothing_known(self):
        res = forms_text.trace("x", self.store, [{"member": "6110", "dim": "Account"}])
        self.assertIn("not on cell data", res["say"][-1])
        res = forms_text.trace("x", self.store, [])
        self.assertEqual(res["data"]["edges"], [])
        self.assertIn("No form or rule", res["say"][0])


if __name__ == "__main__":
    unittest.main()

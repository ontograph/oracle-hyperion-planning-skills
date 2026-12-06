"""Collectors of aliases, member properties, smart lists, outline and rules (sem_build.py). Offline: FakeSV only.

Run: python3.13 tests/test_collect_semantics.py"""
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
sys.path.insert(0, HERE)

import sem_build as B  # noqa: E402
from fakes import FakeSV, member_info_answer  # noqa: E402
from hyperion_sv import SmartViewTransportError  # noqa: E402

NO_SMART_LIST = (b'<?xml version="1.0" standalone="yes"?><res_GetEnumerations><enumerations/></res_GetEnumerations>')
NO_SUBFOLDERS_ONE_FORM = (b'<?xml version="1.0" standalone="yes"?><res_ListDocuments>'
                          b'<forms><names enc="1">Revenue Input</names><types enc="1">8</types>'
                          b'<planTypes enc="1">Plan1</planTypes><descriptions enc="1">x</descriptions></forms>'
                          b'</res_ListDocuments>')
NOT_VALID = b'<exception errcode="10005" type="error"><desc>Not a valid request</desc></exception>'


class AliasTests(unittest.TestCase):
    def test_alias_tables_become_label_and_alias_rows(self):
        out = B.collect_aliases(FakeSV(), "Plan1", "Account", ["1110", "1100"], ["English"])
        kinds = {(r["member"], r["kind"], r["text"]) for r in out["vocab"]}
        self.assertIn(("1110", "alias:English", "1110: Cash"), kinds)
        self.assertIn(("1110", "label:English", "Cash"), kinds)
        self.assertIn(("1100", "label:English", "Cash and Short Term Equivalents"), kinds)

    def test_no_tables_no_rows(self):
        self.assertEqual(B.collect_aliases(FakeSV(), "Plan1", "Account", ["1110"], [])["vocab"], [])

    def test_only_allowed_requests(self):
        sv = FakeSV()
        B.collect_aliases(sv, "Plan1", "Account", ["1110"], ["English"])
        self.assertEqual(sv.sent, ["EnumAliases"])


class MemberInfoTests(unittest.TestCase):
    def test_props_json_has_member_info_and_dim(self):
        out = B.collect_member_info(FakeSV(), "Plan1", "Account", ["1110"])
        self.assertEqual(len(out["props"]), 1)
        row = out["props"][0]
        self.assertEqual((row["cube"], row["dim"], row["member"]), ("Plan1", "Account", "1110"))
        info = json.loads(row["json"])
        self.assertEqual(info["TimeBalance"], "Balance")
        self.assertEqual(info["_dim"], "Account")

    def test_each_member_gets_its_own_answer(self):
        answer = member_info_answer("Account", {"6110": "GetMemberInformation.expense.synthetic"})
        out = B.collect_member_info(FakeSV(answers={"GetMemberInformation": answer}), "Plan1", "Account", ["1110", "6110"])
        infos = {p["member"]: json.loads(p["json"]) for p in out["props"]}
        self.assertEqual(infos["6110"]["PlanningAccountType"], "Expense")
        self.assertEqual(infos["1110"]["PlanningAccountType"], "Asset")

    def test_smartview_error_of_a_member_becomes_a_warning(self):
        answer = member_info_answer("Account", {"9999": "missing"})
        sv = FakeSV(answers={"GetMemberInformation": lambda xml: NOT_VALID if "9999" in xml else answer(xml)})
        out = B.collect_member_info(sv, "Plan1", "Account", ["1110", "9999"])
        self.assertEqual([p["member"] for p in out["props"]], ["1110"])
        self.assertEqual(out["warnings"], ["member 9999: 10005"])

    def test_no_error_no_warnings(self):
        self.assertEqual(B.collect_member_info(FakeSV(), "Plan1", "Account", ["1110"])["warnings"], [])

    def test_transport_error_propagates(self):
        def down(xml):
            raise SmartViewTransportError("offline", "GetMemberInformation")
        with self.assertRaises(SmartViewTransportError):
            B.collect_member_info(FakeSV(answers={"GetMemberInformation": down}), "Plan1", "Account", ["1110"])


class SmartListTests(unittest.TestCase):
    def test_lists_and_entries(self):
        out = B.collect_smart_lists(FakeSV(answers={"GetEnumerations": lambda xml: (
            b"<res_GetEnumerations><enumerations><enumeration id=\"1\" name=\"Method\" total=\"3\">"
            b"<names>LYActPct|CYPlanPct|CYFcstPct</names><labels>LY|CY Plan|CY Fcst</labels>"
            b"<vals>1|2|3</vals></enumeration></enumerations></res_GetEnumerations>" if "<enumId>1<" in xml
            else NO_SMART_LIST)}))
        self.assertEqual(out["smart_lists"], [{"list_id": 1, "name": "Method"}])
        entries = out["smart_list_entries"]
        self.assertEqual(len(entries), 3)
        self.assertEqual(entries[1], {"list_name": "Method", "value": "2", "name": "CYPlanPct", "label": "CY Plan", "ord": 1})

    def test_fixture_default_stops_at_the_second_id(self):
        sv = FakeSV()
        out = B.collect_smart_lists(sv)
        self.assertEqual([r["name"] for r in out["smart_lists"]], ["Method"])
        self.assertEqual(sv.sent, ["GetEnumerations", "GetEnumerations"])


class OutlineTests(unittest.TestCase):
    def test_substitution_variables_become_subvars(self):
        rows = B.collect_outline(FakeSV(), "Plan1")["subvars"]
        by_name = {r["name"]: r["value"] for r in rows}
        self.assertEqual(by_name["CurYr"], "FY13")
        self.assertEqual(by_name["CurEntity"], "TD")
        self.assertTrue(all(r["cube"] == "Plan1" for r in rows))
        self.assertEqual(len(rows), 28)

    def test_outline_stamp_is_returned(self):
        self.assertEqual(B.collect_outline(FakeSV(), "Plan1")["outline_stamp"], "2026-12-05 16:39:50.0")


class RuleTests(unittest.TestCase):
    def rules_sv(self):
        """FakeSV whose ListDocuments answers one form in the root folder (the fixture would loop through its folder)."""
        return FakeSV(answers={"ListDocuments": NO_SUBFOLDERS_ONE_FORM})

    def test_rules_of_the_plan_type_from_the_repository(self):
        out = B.collect_rules(self.rules_sv(), ["Plan1"])
        names = {r["name"]: r for r in out["rules"]}
        self.assertEqual(names["Allocate Plan Targets"]["kind"], "rule")
        self.assertEqual(names["Financial Statements - Forecast"]["kind"], "ruleset")
        self.assertEqual(names["Financial Statements - Forecast"]["plan_type"], "Plan1")
        self.assertEqual(len(out["rules"]), 31)     # 27 rules and 4 rule sets in the sample repository

    def test_rule_row_shape_and_json(self):
        row = {r["name"]: r for r in B.collect_rules(self.rules_sv(), ["Plan1"])["rules"]}["Allocate Plan Targets"]
        self.assertEqual(set(row), {"rule_id", "name", "kind", "plan_type", "script_hash", "json"})
        self.assertEqual(row["rule_id"], "50056")
        self.assertEqual(len(row["script_hash"]), 64)
        body = json.loads(row["json"])
        self.assertEqual(set(body), {"script", "variables", "steps"})
        self.assertIn("TargetVersion", body["variables"])

    def test_steps_are_linked_to_rules_by_id(self):
        rows = {r["name"]: r for r in B.collect_rules(self.rules_sv(), ["Plan1"])["rules"]}
        rule_steps = json.loads(rows["Balance Sheet - Forecast"]["json"])["steps"]
        self.assertEqual([(s["ruleset"], s["seq"]) for s in rule_steps], [("Financial Statements - Forecast", 2)])
        ruleset_steps = json.loads(rows["Financial Statements - Forecast"]["json"])["steps"]
        self.assertEqual([s["id"] for s in ruleset_steps], ["50070", "50058", "50060"])

    def test_other_plan_type_gives_nothing(self):
        out = B.collect_rules(self.rules_sv(), ["Plan2"])
        self.assertEqual(out, {"rules": [], "rule_forms": []})

    def test_forms_attach_only_collected_rules(self):
        out = B.collect_rules(self.rules_sv(), ["Plan1"])
        self.assertIn({"rule_name": "Financial Statements - Forecast", "form": "Revenue Input"}, out["rule_forms"])
        self.assertTrue(all(r["rule_name"] in {x["name"] for x in out["rules"]} for r in out["rule_forms"]))
        self.assertFalse(any(r["rule_name"] == "<Calculate Form>" for r in out["rule_forms"]))

    def test_only_allowed_requests(self):
        sv = self.rules_sv()
        B.collect_rules(sv, ["Plan1"])
        self.assertEqual(set(sv.sent), {"ExportBusinessRuleXML", "ListDocuments", "EnumBusinessRulesForForm"})
        self.assertTrue(set(sv.sent) <= B.ALLOWED)


if __name__ == "__main__":
    unittest.main()

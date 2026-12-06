"""Tests of the offline fakes and fixtures (tests/fakes.py, tests/fixtures/, tests/make_fixtures.py). Run: python3.13 tests/test_fakes.py"""
import filecmp
import glob
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
sys.path.insert(0, HERE)

import _paths  # noqa: E402,F401  API clients on sys.path (hbr_parse)
import make_fixtures  # noqa: E402
from fakes import FIXTURES, FakeSV, FakeXmla, member_info_answer  # noqa: E402
from hbr_parse import parse_hbr  # noqa: E402
from hyperion_sv import SmartViewError  # noqa: E402

# synthetic member-info fixture -> (member, dimension, properties that must be present with these values)
EXPECTED_MEMBER_INFO = {
    "GetMemberInformation.flow.synthetic": ("4110", "Account", {
        "PlanningAccountType": "Revenue", "TimeBalance": "Flow", "VarianceReporting": "NonExpense", "SkipValue": "none"}),
    "GetMemberInformation.expense.synthetic": ("6110", "Account", {
        "PlanningAccountType": "Expense", "TimeBalance": "Flow", "VarianceReporting": "Expense"}),
    "GetMemberInformation.percent.synthetic": ("9100", "Account", {
        "DataType": "Percentage", "TimeBalance": "Average"}),
    "GetMemberInformation.receivable.synthetic": ("1210", "Account", {
        "PlanningAccountType": "Asset", "TimeBalance": "Balance", "VarianceReporting": "NonExpense"}),
    "GetMemberInformation.margin.synthetic": ("Margin", "Account", {
        "DataType": "Percentage", "TimeBalance": "Average"}),
    "GetMemberInformation.smartlist.synthetic": ("9200", "Account", {
        "DataType": "Smart List", "SmartList": "Method"}),
    "GetMemberInformation.scenario.synthetic": ("Forecast", "Scenario", {
        "Dimension": "Scenario", "StartYear": "FY13", "EndYear": "FY14", "StartPeriod": "Jan", "EndPeriod": "Dec"}),
    "GetMemberInformation.version.synthetic": ("Working", "Version", {
        "Dimension": "Version", "VersionType": "Bottom Up"}),
    "GetMemberInformation.version2.synthetic": ("Final", "Version", {
        "Dimension": "Version", "VersionType": "Target"}),
}

ENV_VARS = ("HYPERION_CONN_DIR", "HYPERION_KNOWLEDGE_DIR", "HYPERION_CONVENTIONS_DIR")


class FixtureTestCase(unittest.TestCase):
    """Points the store and connection folders at a temporary folder, as every test must."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self._saved = {v: os.environ.get(v) for v in ENV_VARS}
        for var in ENV_VARS:
            os.environ[var] = os.path.join(self.tmp.name, var.lower())
        self.addCleanup(self._restore_env)

    def _restore_env(self):
        for var, value in self._saved.items():
            if value is None:
                os.environ.pop(var, None)
            else:
                os.environ[var] = value


class SmartViewFixtureTests(FixtureTestCase):
    """FakeSV answers the captured requests from tests/fixtures."""

    def test_dimensions(self):
        sv = FakeSV()
        names = [d["name"] for d in sv.dimensions()]
        self.assertIn("Account", names)
        self.assertEqual(sv.sent, ["EnumDims"])

    def test_alias_tables(self):
        self.assertTrue(FakeSV().alias_tables()["tables"])

    def test_members_of_dimension(self):
        names = [m["name"] for m in FakeSV().members_flat("Entity")]
        self.assertIn("Entity", names)

    def test_member_info_default_is_1110_balance(self):
        self.assertEqual(FakeSV().member_info("Account", "1110")["TimeBalance"], "Balance")

    def test_smart_lists(self):
        lists = FakeSV().smart_lists()
        self.assertEqual([lst["name"] for lst in lists], ["Method"])
        labels = [e["label"] for e in lists[0]["entries"]]
        self.assertIn("LY Actual +/- %", labels)

    def test_outline_has_timestamp_and_substitution_variables(self):
        outline = FakeSV().outline("Plan1")
        self.assertTrue(outline["timestamp"])
        self.assertTrue(outline["substitution_variables"])
        self.assertEqual(outline["substitution_variables"]["CurYr"], "FY13")

    def test_jobs(self):
        self.assertTrue(FakeSV().jobs())

    def test_form_rules_returns_two_rules(self):
        self.assertEqual(len(FakeSV().form_rules("Balance Sheet - Forecast")), 2)

    def test_refused_request_raises_and_is_not_sent(self):
        sv = FakeSV()
        with self.assertRaises(SmartViewError):
            sv.request("LaunchBusinessRule")
        self.assertNotIn("LaunchBusinessRule", sv.sent)

    def test_allowed_request_without_fixture_returns_not_valid(self):
        sv = FakeSV()
        with self.assertRaises(SmartViewError):
            sv.request("ExportBusinessRuleXML")
        self.assertEqual(sv.sent, ["ExportBusinessRuleXML"])

    def test_explicit_bytes_answer(self):
        sv = FakeSV(answers={"ListCubes": b"<res_ListCubes><cubes>X</cubes></res_ListCubes>"})
        self.assertEqual(sv.request("ListCubes").find("cubes").text, "X")

    def test_synthetic_list_answers(self):
        sv = FakeSV()
        self.assertEqual(sv.servers(), ["srv"])
        self.assertEqual(sv.applications(), ["Vision", "cld_hr"])


class RuleRepositoryTests(FixtureTestCase):
    """The rule repository export is served from tests/fixtures/HBRRepo.xml."""

    def test_repository_has_27_rules(self):
        parsed = parse_hbr(FakeSV().export_rule_repository())
        self.assertEqual(len(parsed["rules"]), 27)
        self.assertTrue(parsed["rulesets"])

    def test_repository_request_is_recorded(self):
        sv = FakeSV()
        sv.export_rule_repository()
        self.assertEqual(sv.sent, ["ExportBusinessRuleXML"])


class MemberInfoFixtureTests(FixtureTestCase):
    """Synthetic member-info answers parse with member_info() and carry the agreed properties."""

    def test_every_synthetic_file_is_listed_and_parses(self):
        on_disk = {os.path.basename(p)[:-len(".xml")] for p in glob.glob(os.path.join(FIXTURES, "GetMemberInformation.*.synthetic.xml"))}
        self.assertEqual(on_disk, set(EXPECTED_MEMBER_INFO))
        for base, (member, dim, props) in EXPECTED_MEMBER_INFO.items():
            with self.subTest(fixture=base):
                info = FakeSV(answers={"GetMemberInformation": base}).member_info(dim, member)
                self.assertEqual(info["Name"], member)
                for key, value in props.items():
                    self.assertEqual(info.get(key), value)

    def test_member_info_answer_maps_members_of_one_dimension(self):
        mapping = {"4110": "GetMemberInformation.flow.synthetic", "6110": "GetMemberInformation.expense.synthetic"}
        sv = FakeSV(answers={"GetMemberInformation": member_info_answer("Account", mapping)})
        self.assertEqual(sv.member_info("Account", "6110")["VarianceReporting"], "Expense")
        self.assertEqual(sv.member_info("Account", "4110")["TimeBalance"], "Flow")
        self.assertEqual(sv.member_info("Account", "1110")["TimeBalance"], "Balance")

    def test_member_info_answer_ignores_other_dimensions(self):
        mapping = {"Forecast": "GetMemberInformation.scenario.synthetic"}
        sv = FakeSV(answers={"GetMemberInformation": member_info_answer("Scenario", mapping)})
        self.assertEqual(sv.member_info("Scenario", "Forecast")["StartYear"], "FY13")
        self.assertEqual(sv.member_info("Account", "Forecast")["TimeBalance"], "Balance")


class FakeXmlaTests(unittest.TestCase):
    """FakeXmla returns canned rows and records statements."""

    def test_rows_of_first_matching_key(self):
        x = FakeXmla({"Cash": [["Cash", "1"]], "Cash Flow": [["Flow", "2"]]})
        self.assertEqual(x.mdx("SELECT [Cash Flow] ON 0 FROM [Plan1]", "Vision"), {"rows": [["Cash", "1"]]})

    def test_no_match_is_empty(self):
        x = FakeXmla({"[Cash]": [["Cash"]]})
        self.assertEqual(x.mdx("SELECT [Revenue] ON 0 FROM [Plan1]", "Vision"), {"rows": []})

    def test_statements_are_recorded(self):
        x = FakeXmla()
        x.mdx("SELECT 1", "Vision")
        x.mdx("SELECT 2", "Vision")
        self.assertEqual(x.sent, ["SELECT 1", "SELECT 2"])


class MakeFixturesTests(unittest.TestCase):
    """make_fixtures.build() writes the same bytes every time and keeps the outline payload short."""

    @unittest.skipUnless(make_fixtures.HAVE_CAPTURES, make_fixtures.NO_CAPTURES)
    def test_build_twice_gives_identical_files(self):
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            names = make_fixtures.build(a)
            make_fixtures.build(b)
            make_fixtures.build(a)                       # rebuilding in place changes nothing
            for name in names:
                with self.subTest(file=name):
                    self.assertTrue(filecmp.cmp(os.path.join(a, name), os.path.join(b, name), shallow=False))

    @unittest.skipUnless(make_fixtures.HAVE_CAPTURES, make_fixtures.NO_CAPTURES)
    def test_checked_in_fixtures_match_the_build(self):
        with tempfile.TemporaryDirectory() as a:
            for name in make_fixtures.build(a):
                with self.subTest(file=name):
                    self.assertTrue(filecmp.cmp(os.path.join(a, name), os.path.join(FIXTURES, name), shallow=False))

    def test_outline_payload_is_replaced(self):
        outline = FakeSV().outline("Plan1")
        self.assertEqual(len(outline["outline_bytes"]), len(make_fixtures.OUTLINE_STUB) // 2)
        self.assertLess(os.path.getsize(os.path.join(FIXTURES, "GetOutline.xml")), 5000)

    def test_job_details_fixture_is_saved_under_request_name(self):
        self.assertTrue(os.path.isfile(os.path.join(FIXTURES, "GetJobDetails.xml")))
        self.assertTrue(FakeSV().job_details(2))


if __name__ == "__main__":
    unittest.main()

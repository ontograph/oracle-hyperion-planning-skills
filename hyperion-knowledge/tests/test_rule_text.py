"""Tests of the rule description (scripts/rule_text.py). Run: python3.13 tests/test_rule_text.py"""
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
sys.path.insert(0, HERE)

import rule_text  # noqa: E402
from rule_text import describe_rule  # noqa: E402
import fakes  # noqa: E402

FORBIDDEN = ("launched", "I ran", "ran it", "started the rule", "executed")
LAST_RUN = {"user": "alice", "start": "2026-12-01T10:00:00", "end": "2026-12-01T10:05:00", "status": "Completed"}


class FakeStore(object):
    """Just the store reads that rule_text uses, for edge cases the fixture does not hold."""

    def __init__(self, rules, forms=None, subvars=None):
        self._rules = rules
        self._forms = forms or {}
        self._subvars = subvars or {}

    def rules(self, kind=None):
        return [dict(r) for r in self._rules]

    def rule_forms(self, name):
        return list(self._forms.get(name, []))

    def cubes(self):
        return list(self._subvars.keys())

    def subvars(self, cube):
        return dict(self._subvars.get(cube, {}))


def calc_rule(name, script, plan="Plan1", **extra):
    """A rule row as store.rules() returns it."""
    row = {"name": name, "kind": "rule", "plan_type": plan, "script": script, "steps": [], "variables": []}
    row.update(extra)
    return row


class StoreMixin(object):
    """Builds the fixture store once per test class in a temporary snapshot folder."""

    @classmethod
    def setUpClass(cls):
        cls._saved = dict((k, os.environ.get(k)) for k in ("HYPERION_CONN_DIR", "HYPERION_KNOWLEDGE_DIR"))
        cls._tmp = tempfile.TemporaryDirectory()
        os.environ["HYPERION_CONN_DIR"] = os.path.join(cls._tmp.name, "conn")
        os.environ["HYPERION_KNOWLEDGE_DIR"] = os.path.join(cls._tmp.name, "knowledge")
        cls.store = fakes.make_store(os.path.join(cls._tmp.name, "snap"))

    @classmethod
    def tearDownClass(cls):
        cls.store.close()
        cls._tmp.cleanup()
        for key, value in cls._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def say_text(self, result):
        return " ".join(result["say"])


class FixtureRuleTest(StoreMixin, unittest.TestCase):
    """Real rules and rule sets of the sample repository."""

    def test_rule_with_fix_and_runtime_prompt(self):
        """Eval case 5: a rule answer names its FIX scopes; no run is claimed."""
        result = describe_rule("Allocate Plan Targets", self.store)
        self.assertTrue(result["found"])
        self.assertIn("FIX", self.say_text(result))
        self.assertTrue(result["say"][0].startswith("Allocate Plan Targets is a rule for plan type Plan1"))
        self.assertIn("Plan, Target, children of 403", result["data"]["fix_scopes"])
        self.assertIn("descendants of TD AND level 0 members of Entity", result["data"]["fix_scopes"])
        self.assertEqual(result["data"]["targets"], ["P_000"])
        self.assertEqual(result["data"]["prompts"], ["TargetVersion"])
        self.assertIn("Runtime prompts: TargetVersion.", result["say"])
        self.assertIn("no run seen in the job console", self.say_text(result))

    def test_rule_set_lists_steps_in_order(self):
        """Eval case 20: a rule set answer says 'steps' and lists them by seq."""
        result = describe_rule("Financial Statements - Forecast", self.store, LAST_RUN)
        self.assertTrue(result["found"])
        self.assertIn("steps", result["say"][0])
        self.assertIn("3 steps", result["say"][0])
        names = [s["name"] for s in result["data"]["steps"]]
        self.assertEqual(names, ["INCOME STATEMENT - FORECAST", "BALANCE SHEET - FORECAST", "CASH FLOW - FORECAST"])
        self.assertEqual(result["data"]["kind"], "rule set")
        self.assertIn("Revenue Input", self.say_text(result))
        self.assertIn("alice", self.say_text(result))

    def test_rule_in_rule_set_and_sub_variables(self):
        """A calc rule with &Names gets build-time values, matched to the cube case-insensitively."""
        result = describe_rule("Balance Sheet - Forecast", self.store)
        self.assertIn("Financial Statements - Forecast", result["say"][0])
        self.assertIn({"name": "CurYr", "value": "FY13"}, result["data"]["subvars"])
        self.assertIn("&CurYr = FY13", self.say_text(result))
        self.assertEqual(result["data"]["rule_sets"], ["Financial Statements - Forecast"])

    def test_chained_targets_and_placeholders(self):
        """Chained targets keep their path; {Name} placeholders are prompts."""
        result = describe_rule("Revenue Forecast - Services", self.store)
        self.assertIn("4120", result["data"]["targets"])
        self.assertIn("Department", result["data"]["prompts"])

    def test_every_fixture_rule_is_within_the_sentence_budget(self):
        """Each answer has at most 6 sentences and never claims a run."""
        for row in self.store.rules():
            result = describe_rule(row["name"], self.store)
            self.assertTrue(result["found"], row["name"])
            self.assertLessEqual(len(result["say"]), 6, row["name"])
            text = self.say_text(result)
            for word in FORBIDDEN:
                self.assertNotIn(word, text, row["name"])

    def test_unknown_name_offers_near_names(self):
        """An unknown name is not found; difflib offers the close rule names."""
        result = describe_rule("Allocate Plan Target", self.store)
        self.assertFalse(result["found"])
        self.assertEqual(result["data"], {})
        self.assertEqual(result["say"][0], "No rule or rule set named Allocate Plan Target in the snapshot.")
        self.assertIn("Allocate Plan Targets", result["say"][1])

    def test_unknown_name_without_near_names(self):
        """A name far from every rule gives the single not-found sentence."""
        result = describe_rule("Zzz", self.store)
        self.assertEqual(result, {"say": ["No rule or rule set named Zzz in the snapshot."], "data": {},
                                  "found": False})

    def test_forms_attached(self):
        """Forms come from store.rule_forms."""
        result = describe_rule("Financial Statements - Forecast", self.store)
        self.assertEqual(result["data"]["forms"], ["Revenue Input"])


class ScriptParsingTest(unittest.TestCase):
    """Parsing helpers on small scripts (no store)."""

    def test_fix_scopes_render_members_and_functions(self):
        """FIX arguments become words; @ functions and nested commas are handled."""
        script = ('FIX ("Plan","Target",@CHILDREN("403"))\n\tFIX("4110")\nENDFIX\n'
                  'FIX(@DESCENDANTS("TD") AND @LEVMBRS("Entity",0))\nENDFIX\n'
                  'FIX (@IDESCENDANTS("BS"),"Plan")\nENDFIX')
        self.assertEqual(rule_text._fix_scopes(script), [
            "Plan, Target, children of 403", "4110", "descendants of TD AND level 0 members of Entity",
            "descendants of BS, Plan"])

    def test_comments_are_ignored(self):
        """Commented-out FIX and assignment lines do not count."""
        script = rule_text._strip_comments('/* FIX ("X") */ /*"Y" = 1;*/ "Z" = 2;')
        self.assertEqual(rule_text._fix_scopes(script), [])
        self.assertEqual(rule_text._assignments(script), ["Z"])

    def test_assignment_targets(self):
        """Assignments inside IF and block openers give their member; comparisons and SET lines do not."""
        script = ('SET AGGMISSG ON;\nFIX ("x")\n  "3310"->"No Period" = "3310"->"No Period" + "3320";\n'
                  '  IF (a == 1)\n    "1210" = 2;\n  ENDIF\n  "4110"(\n    IF (@ISDESC("YearTotal"))\n'
                  '      "4110" = @ROUND("X" * 2, 2);\n    ENDIF\n  )\n  "Account"->"Cash" = 5;\n'
                  '  "x" == 3;\n  {Version} = #missing;\nENDFIX')
        self.assertEqual(rule_text._assignments(script), ["3310->No Period", "1210", "4110", "Account->Cash",
                                                          "{Version}"])

    def test_placeholders_and_subvars_skip_quoted_names(self):
        """{Name} placeholders and &Name references, but not inside a quoted member name."""
        script = '"CapEx: Machinery & Equipment" = {TargetVersion} * &CurYr + &NextYear;'
        self.assertEqual(rule_text._placeholders(script), ["TargetVersion"])
        self.assertEqual(rule_text._subvar_refs(script), ["CurYr", "NextYear"])

    def test_cap_limits_and_counts(self):
        """More than the limit: the first items, then 'and N more'."""
        self.assertEqual(rule_text._cap(["a", "b"], 5), "a, b")
        self.assertEqual(rule_text._cap(list("abcdefg"), 5), "a, b, c, d, e and 2 more")
        self.assertEqual(rule_text._cap([], 5), "")


class EdgeCaseTest(unittest.TestCase):
    """Rules built in memory: missing keys, unstored values, last run wording."""

    def test_missing_prompts_key_and_json_prompts(self):
        """No 'prompts' key is fine; a 'prompts' list is included with the placeholders."""
        plain = FakeStore([calc_rule("R1", "FIX (\"Plan\")\n  \"A\" = 1;\nENDFIX")])
        self.assertEqual(describe_rule("R1", plain)["data"]["prompts"], [])
        with_json = FakeStore([calc_rule("R2", "\"A\" = {Region};", prompts=[{"name": "Year"}, "Scenario"])])
        self.assertEqual(describe_rule("R2", with_json)["data"]["prompts"], ["Year", "Scenario", "Region"])

    def test_unknown_plan_type_says_value_not_stored(self):
        """Sub-variables of a plan type with no cube in the snapshot have no value."""
        store = FakeStore([calc_rule("R3", "\"A\" = &CurYr;", plan="Plan9")], subvars={"Plan1": {"CurYr": "FY13"}})
        result = describe_rule("R3", store)
        self.assertEqual(result["data"]["subvars"], [{"name": "CurYr", "value": None}])
        self.assertIn("&CurYr (value not stored)", " ".join(result["say"]))

    def test_last_run_text(self):
        """A last run is shown with user, times and status; absent means 'no run seen'."""
        store = FakeStore([calc_rule("R4", "\"A\" = 1;")])
        self.assertIn("no run seen in the job console", " ".join(describe_rule("R4", store)["say"]))
        text = " ".join(describe_rule("R4", store, LAST_RUN)["say"])
        self.assertIn("by alice, 2026-12-01T10:00:00 to 2026-12-01T10:05:00, status Completed", text)

    def test_rule_set_without_steps(self):
        """An empty rule set says it has no steps and still lists its forms."""
        store = FakeStore([{"name": "S", "kind": "ruleset", "plan_type": "Plan1", "steps": []}],
                          forms={"S": ["Form A"]})
        result = describe_rule("S", store)
        self.assertEqual(result["say"][0], "S is a rule set for plan type Plan1 with 0 steps.")
        self.assertEqual(result["say"][1], "It has no steps.")
        self.assertEqual(result["data"]["forms"], ["Form A"])


if __name__ == "__main__":
    unittest.main()

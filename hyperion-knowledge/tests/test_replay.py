"""Replay of the REAL captured Hyperion answers: a whole build and a value question. Offline. Run: python3.13 tests/test_replay.py

Findings from the first run on real data are pinned in KNOWN_SHAPE_DIFFS and KNOWN_FALLBACKS: a NEW difference fails the test."""
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
sys.path.insert(0, HERE)

import kstore  # noqa: E402
import replay  # noqa: E402
import run_haiku_eval  # noqa: E402
import sem_build  # noqa: E402

# Request name -> (tags we send that the real capture does not have, tags the capture has that we do not send).
# Since W5 the build sends EnumDims with <alsTbl>Default</alsTbl> like the capture: no known difference is left.
KNOWN_SHAPE_DIFFS = {}
# Requests the real captures cannot answer: no .response.xml/fixture exists (ListCubes, OpenCube: only requests were captured),
# and ListDocuments below the root: the capture is the root folder only and lists "Forms" again for any folder (endless walk).
KNOWN_FALLBACKS = frozenset({"ListCubes", "OpenCube", "ListDocuments(subfolder)"})
# The real EnumMembersForDimForCube answer is the Entity dimension; ReplaySV serves it for EVERY dimension asked,
# and GetMemberInformation (member 1110) for every member asked. The store therefore holds Entity members under all dimensions.
ENTITY_SAMPLE = ("TD", "000", "Sales VP", "No Entity")


def report(title, items):
    """Print a finding list (visible with -v or on failure) so a person can read what was observed."""
    print("\n%s: %s" % (title, items if items else "none"))


@unittest.skipUnless(replay.HAVE_CAPTURES, replay.NO_CAPTURES)
class ReplayBuildTest(unittest.TestCase):
    """sem_build.build over ReplaySV into a temporary store."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.sv = replay.ReplaySV()
        cls.store = kstore.Store.open("dev", "Vision", base=cls.tmp.name)
        cls.outcome = sem_build.build(cls.sv, cls.store, "Vision", "admin", budget_s=10 ** 9, throttle_per_s=0,
                                      sleep=lambda s: None)

    @classmethod
    def tearDownClass(cls):
        cls.store.close()
        cls.tmp.cleanup()

    def test_build_finishes_ok(self):
        """The build over the real answers ends ok and reports counts."""
        self.assertEqual(self.outcome["status"], "ok", self.outcome["say"])
        self.assertGreater(self.outcome["data"]["counts"]["members"], 0)

    def test_real_entity_members_are_stored(self):
        """The real Entity member list (TD, 000, Sales VP, ...) is stored with generations and parents."""
        names = dict((m["name"], m) for m in self.store.members("Plan1", "Entity"))
        for name in ENTITY_SAMPLE:
            self.assertIn(name, names)
        self.assertEqual(names["TD"]["parent"], "Total Entity")
        self.assertEqual(names["Entity"]["generation"], 0)

    def test_real_1110_properties_are_stored(self):
        """The real property answer of 1110 (Asset, Balance) is stored as the member properties."""
        props = self.store.props("Plan1", "Account", "TD")      # every GetMemberInformation answer is the 1110 capture
        self.assertEqual(props["PlanningAccountType"], "Asset")
        self.assertEqual(props["TimeBalance"], "Balance")
        self.assertEqual(props["Name"], "1110")

    def test_real_hbr_rules_are_stored(self):
        """The real HBRRepo rules and rule sets are stored (rule set 'Financial Statements - Forecast' with three steps)."""
        rules = dict((r["name"], r) for r in self.store.rules())
        self.assertGreater(len(rules), 20)
        forecast = rules["Financial Statements - Forecast"]
        self.assertEqual(forecast["kind"], "ruleset")
        self.assertEqual([s["name"] for s in forecast["steps"]],
                         ["INCOME STATEMENT - FORECAST", "BALANCE SHEET - FORECAST", "CASH FLOW - FORECAST"])

    def test_real_form_is_stored_with_axes(self):
        """The real GetFormMembers/GetFormProperties answers are stored: Account rows, Year and Period columns, the POV."""
        form = self.store.form(replay.CAPTURED_FORM)
        self.assertEqual((form["cube"], form["read_only"], form["composite"], form["folder"]), ("Plan1", 0, 0, "/Forms"))
        axes = self.store.form_axes(replay.CAPTURED_FORM)
        pov = dict((a["dim"], a["member"]) for a in axes if a["axis"] == "pov")
        self.assertEqual(pov["Scenario"], "Forecast")
        self.assertEqual(pov["Entity"], "Total Department")
        rows = [a for a in axes if a["axis"] == "row"]
        self.assertEqual((rows[0]["dim"], rows[0]["member"], rows[0]["selection"]), ("Account", "1110", "1110: Cash"))
        self.assertEqual(sorted(set(a["dim"] for a in axes if a["axis"] == "column")), ["Period", "Year"])
        self.assertEqual(self.store.forms_with_member("Account", "1110")[0]["form"], replay.CAPTURED_FORM)

    def test_real_attach_flags_are_stored(self):
        """The real EnumBusinessRulesForForm flags: the rule set runs on save with hidden prompts and MRU."""
        row = self.store.rule_forms_full(rule_name="Financial Statements - Forecast", form=replay.CAPTURED_FORM)[0]
        self.assertEqual((row["run_on_save"], row["run_on_load"], row["hide_prompt"], row["use_mru"], row["rtp"], row["ord"]),
                         (1, 0, 1, 1, 1, 1))
        self.assertEqual(row["rule_type"], "sequence")

    def test_requests_stayed_on_the_allow_list(self):
        """Only allow-listed request names were sent."""
        self.assertLessEqual(set(self.sv.sent) - {"ExportBusinessRuleXML"}, sem_build.ALLOWED)

    def test_shape_diffs_are_the_known_ones(self):
        """Request shape against the captured requests: only KNOWN_SHAPE_DIFFS (printed as findings)."""
        report("shape diffs", self.sv.shape_diffs)
        self.assertEqual(self.sv.shape_diffs, KNOWN_SHAPE_DIFFS)

    def test_fallbacks_are_the_known_ones(self):
        """Requests answered from tests/fixtures because no real capture exists (printed as findings)."""
        report("fallbacks", sorted(self.sv.fallbacks))
        self.assertEqual(self.sv.fallbacks, KNOWN_FALLBACKS)


@unittest.skipUnless(replay.HAVE_CAPTURES, replay.NO_CAPTURES)
class ReplayXmlaTest(unittest.TestCase):
    """The real XMLA captures through hyperion_xmla.parse_mddataset."""

    def test_captured_grid_matches_only_its_own_members(self):
        """The Jul/Aug x 1110/1100 grid answers that exact statement and nothing else (no Sep column passed off as real)."""
        x = replay.ReplayXmla()
        self.assertTrue(x.grids)
        same = "SELECT {[Jul], [Aug]} ON COLUMNS, {[1110], [1100]} ON ROWS FROM [Vision].[Plan1] WHERE ([Forecast])"
        self.assertEqual(x.mdx(same, "Vision")["rows"][0], ["", "Jul", "Aug"])
        other = same.replace("[Aug]", "[Aug], [Sep]")
        self.assertEqual(x.mdx(other, "Vision"), {"rows": []})


@unittest.skipUnless(replay.HAVE_CAPTURES, replay.NO_CAPTURES)
class ReplayValueTest(unittest.TestCase):
    """A value question through knowledge.main: the snapshot is the fixture store, the numbers are the real captured ones."""

    QUESTION = "Cash 1110 and 1100 for Jul and Aug FY13 forecast working"

    def test_real_number_appears_formatted(self):
        """The real cell 388680476.36 (Jul, 1110) is printed as 388,680,476.36 and the Aug one as 396,736,714.79."""
        case = {"id": 0, "verb": "value", "q": self.QUESTION}
        with run_haiku_eval.Env(case) as env:
            code, res, size = run_haiku_eval.run_main(["value", self.QUESTION])
            grid = env.xmla.grid
        self.assertEqual(grid, "real-grid", res and res["say"])
        self.assertEqual((code, res["status"]), (0, "ok"), res["say"])
        text = run_haiku_eval.visible_text(res)
        for number in ("388,680,476.36", "396,736,714.79"):
            self.assertIn(number, text)
        self.assertNotIn("3.886804763607982E8", text)


if __name__ == "__main__":
    unittest.main()

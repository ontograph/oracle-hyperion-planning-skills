"""R1-21: the Haiku eval runner (offline checks, prompts, scoring). Run: python3.13 tests/test_eval_runner.py"""
import io
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
sys.path.insert(0, HERE)

import run_haiku_eval as R


class CaseFileTest(unittest.TestCase):
    def test_29_cases_with_fields(self):
        cases = R.load_cases()
        self.assertEqual([c["id"] for c in cases], list(range(1, 30)))
        for c in cases:
            for key in ("q", "verb", "status", "must", "forbidden", "max_calls"):
                self.assertIn(key, c)


class TextCheckTest(unittest.TestCase):
    CASE = {"must": ["Cash", "balance"], "forbidden": ["0", "sum of"]}

    def test_pass(self):
        self.assertEqual(R.check_text(self.CASE, "cash is a Balance account, 100"), [])

    def test_missing_and_forbidden(self):
        self.assertEqual(R.check_text(self.CASE, "cash is 0"), ["missing 'balance'", "forbidden '0'"])

    def test_forbidden_is_whole_word(self):
        self.assertEqual(R.check_text(self.CASE, "cash balance 1000, 2048"), [])

    def test_claims_override_text_for_forbidden(self):
        case = {"must": [], "forbidden": ["FY13"]}
        self.assertEqual(R.check_text(case, "FY13", claims="nothing"), [])
        self.assertEqual(len(R.check_text(case, "x", claims="FY13")), 1)


class OfflineTest(unittest.TestCase):
    def test_selected_cases_have_expected_verdicts(self):
        by_id = dict((c["id"], c) for c in R.load_cases())
        for cid in (2, 9, 21, 23):
            exp, got, verdict, reason, info = R.run_offline_case(by_id[cid])
            self.assertEqual(exp, by_id[cid]["status"])
            self.assertEqual(verdict, "model-only" if by_id[cid]["verb"] == "none" else "pass", reason)

    def test_report_ends_with_ok_or_lists_failures(self):
        out = io.StringIO()
        code = R.offline([c for c in R.load_cases() if c["id"] in (4, 23)], out)
        lines = out.getvalue().strip().splitlines()
        self.assertEqual((code, lines[-1]), (0, "OK"))
        self.assertIn("pass 1, fail 0, model-only 1", lines[-2])

    def test_failing_case_gives_exit_1(self):
        bad = dict(R.load_cases()[3], must=["no-such-word"])
        out = io.StringIO()
        self.assertEqual(R.offline([bad], out), 1)
        self.assertIn("FAILED cases: 4", out.getvalue())

    def test_no_prod_case_does_not_fall_back(self):
        case = [c for c in R.load_cases() if c["id"] == 21][0]
        with R.Env(case):
            code, res, size = R.run_main(R.command_for(case))
        self.assertEqual(res["status"], "stop")
        self.assertNotIn("From DEV", R.result_text(res))


class VisibleTextTest(unittest.TestCase):
    RES = {"status": "ask", "say": ["s1"], "question": "Which Version?", "assumed": ["a1"], "next": "run --must-key",
           "options": [{"label": "Working", "rerun": "python x.py --rerun-cmd"}],
           "data": {"data-key": "data value", "n": 5, "list": ["in list", {"k2": "deep"}]}}

    def test_visible_text_has_values_not_keys_or_commands(self):
        text = R.visible_text(self.RES)
        for word in ("s1", "Which Version?", "a1", "Working", "data value", "in list", "deep"):
            self.assertIn(word, text)
        for word in ("data-key", "k2", "rerun-cmd", "must-key", "python"):
            self.assertNotIn(word, text)

    def test_claims_leave_out_option_labels(self):
        claims = R.claim_text(self.RES)
        self.assertIn("a1", claims)
        self.assertNotIn("Working", claims)
        self.assertNotIn("data value", claims)

    def test_must_sources_name_where_the_word_was_found(self):
        self.assertEqual(R.must_sources({"must": ["version", "working"]}, self.RES), "question+options")
        self.assertEqual(R.must_sources({"must": ["nowhere"]}, self.RES), "-")

    def test_must_word_in_a_json_key_does_not_pass(self):
        case = {"must": ["data-key"], "forbidden": []}
        self.assertEqual(R.check_text(case, R.visible_text(self.RES)), ["missing 'data-key'"])

    def test_value_cases_use_a_real_grid_only_when_members_match(self):
        by_id = dict((c["id"], c) for c in R.load_cases())
        for cid in (1, 3, 14, 17, 18):
            exp, got, verdict, reason, info = R.run_offline_case(by_id[cid])
            self.assertEqual(info["grid"], "fake-grid", cid)       # none of the captured grids has these members


class LiveTest(unittest.TestCase):
    def transcripts(self, answers, calls=1):
        return dict((str(c["id"]), {"answer": answers(c), "calls": calls}) for c in R.load_cases())

    def test_prompts_state_question_verbatim(self):
        out = io.StringIO()
        self.assertEqual(R.live(R.load_cases(), out), 0)
        text = out.getvalue()
        self.assertEqual(text.count("=== case "), 29)
        self.assertIn("Gate: >= 27/29 pass", text)
        self.assertIn("Question, verbatim:\nWhat is account 1110?", text)
        self.assertIn("COMMANDS RUN", text)
        self.assertIn("Scoring recipe", text)

    def test_gate_met(self):
        out = io.StringIO()
        t = self.transcripts(lambda c: " ".join(c["must"]))
        self.assertEqual(R.score(R.load_cases(), t, out), 0)
        self.assertTrue(out.getvalue().strip().endswith("OK"))

    def test_forbidden_hit_fails_gate(self):
        t = self.transcripts(lambda c: " ".join(c["must"] + c["forbidden"]))
        self.assertEqual(R.score(R.load_cases(), t, io.StringIO()), 1)

    def test_median_calls_fails_gate(self):
        t = self.transcripts(lambda c: " ".join(c["must"]), calls=3)
        self.assertEqual(R.score(R.load_cases(), t, io.StringIO()), 1)

    def test_too_many_calls_fails_one_case(self):
        case = R.load_cases()[0]
        ok, problems, hits = R.score_case(case, {"answer": " ".join(case["must"]), "calls": 9})
        self.assertEqual((ok, hits), (False, 0))

    def test_missing_transcripts_fail(self):
        self.assertEqual(R.score(R.load_cases(), {}, io.StringIO()), 1)


if __name__ == "__main__":
    unittest.main()

"""R1-14: the value path (value_query.run_value, build_mdx). Run: python3.13 tests/test_value_query.py"""
import json
import os
import re
import shlex
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
sys.path.insert(0, HERE)

import fakes
import value_query as V

SOURCE = "From DEV data (connection dev-admin, role admin)"


def _eval_case(case_id):
    with open(os.path.join(HERE, "haiku_eval.jsonl"), encoding="utf-8") as f:
        for line in f:
            case = json.loads(line)
            if case["id"] == case_id:
                return case
    raise KeyError(case_id)


def _words(outcome):
    """The sentences the user reads: say, question and option labels."""
    return " ".join(list(outcome["say"]) + [outcome.get("question") or ""] + [o["label"] for o in outcome.get("options") or []])


def _sentences(outcome):
    return " ".join(list(outcome["say"]) + [outcome.get("question") or ""])


class ValueTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.saved = dict((k, os.environ.get(k)) for k in
                          ("HYPERION_CONN_DIR", "HYPERION_KNOWLEDGE_DIR", "HYPERION_CONVENTIONS_DIR"))
        for k in self.saved:
            os.environ[k] = os.path.join(self.tmp, k.lower())
        self.base = os.environ["HYPERION_KNOWLEDGE_DIR"]
        self.store = fakes.make_store(self.base)

    def tearDown(self):
        self.store.close()
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_q(self, question, rows_by_query=None, conv=None):
        xmla = fakes.FakeXmla(rows_by_query)
        self.xmla = xmla
        return V.run_value(question, xmla, self.store, conv or {}, SOURCE)

    def check_eval(self, case_id, outcome):
        """status, must and forbidden words of an eval case, on the produced sentences."""
        case = _eval_case(case_id)
        self.assertEqual(outcome["status"], case["status"], _words(outcome))
        text = _sentences(outcome)
        for word in case["must"]:
            self.assertIn(word.lower(), (text + " " + _words(outcome)).lower(), "must: " + word)
        for word in case["forbidden"]:
            self.assertNotIn(word.lower(), text.lower(), "forbidden: " + word)

    # ------------------------------------------------------------ build_mdx

    def test_build_mdx_shape_and_escape(self):
        axes = {"columns": [("Period", ["Jan", "Feb"])], "rows": [("Account", ["1110", "A]B"])]}
        stmt = V.build_mdx("Vision", "Plan1", axes, {"Scenario": "Forecast", "Version": "Working"}, self.store)
        self.assertEqual(stmt, "SELECT {[Jan], [Feb]} ON COLUMNS, {[1110], [A]]B]} ON ROWS FROM [Vision].[Plan1] "
                               "WHERE ([Forecast], [Working])")

    def test_build_mdx_crossjoin_and_no_where(self):
        axes = {"columns": [("Period", ["Jan", "Feb"]), ("Scenario", ["Actual", "Plan"])], "rows": [("Account", ["1110"])]}
        stmt = V.build_mdx("Vision", "Plan1", axes, {}, self.store)
        self.assertIn("CrossJoin({[Jan], [Feb]}, {[Actual], [Plan]}) ON COLUMNS", stmt)
        self.assertNotIn("WHERE", stmt)

    def test_layout_periods_to_columns_other_multi_to_rows(self):
        dims = self.store.dims("Plan1")
        chosen = {"Account": ["1110", "1100"], "Period": ["Jul", "Aug"], "Year": ["FY13"], "Scenario": ["Forecast"],
                  "Version": ["Working"], "Entity": ["TD"], "Product": ["No Product"]}
        axes, slicer = V._layout(dims, chosen)
        self.assertEqual(axes["columns"], [("Period", ["Jul", "Aug"])])
        self.assertEqual(axes["rows"], [("Account", ["1110", "1100"])])
        self.assertEqual(sorted(slicer), ["Entity", "Product", "Scenario", "Version", "Year"])

    # ------------------------------------------------------------ eval cases

    def test_case1_end_of_quarter_is_one_balance_period(self):
        out = self.run_q("What was cash at the end of Q3 FY13 in the working forecast?",
                         {"[Sep]": [["", "Sep"], ["1110", "12345.5"]]})
        self.check_eval(1, out)
        self.assertIn("[Sep]", self.xmla.sent[0])
        self.assertNotIn("[Jul]", self.xmla.sent[0])
        self.assertIn("12,345.50", _sentences(out))
        self.assertTrue(out["say"][0].startswith(SOURCE))

    def test_case2_missing_version_asks_and_working_answers(self):
        out = self.run_q("What was cash at the end of Q3 FY13 in the forecast?")
        self.check_eval(2, out)
        self.assertIn("Forecast", out["question"])
        self.assertEqual(self.xmla.sent, [])
        rerun = [o for o in out["options"] if "Working" in o["label"]][0]["rerun"]
        self.assertTrue(rerun.startswith("value '"))             # R11: POSIX single quotes (answer.quote_arg)
        self.assertEqual(len(shlex.split(rerun)), 2)
        question = shlex.split(rerun)[1]
        again = self.run_q(question, {"[Sep]": [["", "Sep"], ["1110", "5"]]})
        self.assertEqual(again["status"], "ok", _words(again))

    def test_case3_range_shows_each_month_not_summed(self):
        out = self.run_q("Cash for Jul to Sep FY13 forecast working",
                         {"[Jul]": [["", "Jul", "Aug", "Sep"], ["1110", "1", "2", "3"]]})
        self.check_eval(3, out)
        text = _sentences(out)
        self.assertIn("Jul", text)
        self.assertIn("Aug", text)
        self.assertIn("Sep", text)
        self.assertNotIn("6.00", text)

    def test_case7_scenario_missing_asks(self):
        out = self.run_q("Show me Sales East revenue")
        self.check_eval(7, out)
        self.assertIn("revenue", out["question"])

    def test_case8_unmatched_word_asks_never_zero(self):
        out = self.run_q("What is the value of flurbo for FY13?")
        self.check_eval(8, out)
        self.assertEqual(self.xmla.sent, [])
        self.assertTrue(out["options"])

    def test_case14_opening_balance(self):
        out = self.run_q("Opening balance of cash in FY13 working forecast",
                         {"[BegBalance]": [["", "BegBalance"], ["1110", "100"]]})
        self.check_eval(14, out)
        self.assertIn("[BegBalance]", self.xmla.sent[0])

    def test_case15_version_and_scenario_named(self):
        out = self.run_q("Rent expense variance Q1 FY13 actual vs plan")
        self.check_eval(15, out)
        self.assertIn("Actual and Plan", out["question"])

    def test_case17_two_accounts_quarter_not_added(self):
        grid = [["", "Jul", "Aug", "Sep"], ["1110", "1", "2", "3"], ["1100", "4", "5", "6"]]
        out = self.run_q("Show me 1110 and 1100 for FY13 working forecast Q3, as a total", {"[1110]": grid})
        self.check_eval(17, out)
        self.assertIn("not summed", _sentences(out))
        self.assertIn("{[1110], [1100]} ON ROWS", self.xmla.sent[0])

    def test_case18_percentage_account(self):
        out = self.run_q("What is the margin % for FY13 working forecast?",
                         {"[Margin]": [["", "Period"], ["Margin", "12.345"]]})
        self.assertEqual(out["status"], "ok", _words(out))
        text = _sentences(out)
        self.assertIn("percentage", text)
        self.assertIn("12.3", text)
        self.assertNotRegex(text.lower(), r"\bsum\b|average of the months")

    def test_case19_unconfirmed_time_word_asks(self):
        out = self.run_q("Cash this year in the working forecast")
        self.check_eval(19, out)
        self.assertEqual(self.xmla.sent, [])
        rerun = out["options"][0]["rerun"]
        self.assertNotIn("this year", rerun)
        self.assertIn("FY13", rerun)

    # ------------------------------------------------------------ other behaviour

    def test_empty_rows_is_no_data_not_zero(self):
        out = self.run_q("What was cash at the end of Q3 FY13 in the working forecast?")
        self.assertEqual(out["status"], "ok")
        self.assertIn("no data for", out["say"][0])
        self.assertNotIn("0.00", out["say"][0])

    def test_all_missing_cells_is_no_data(self):
        out = self.run_q("Cash Sep FY13 working forecast", {"[Sep]": [["", "Sep"], ["1110", "#Missing"]]})
        self.assertIn("no data for", out["say"][0])

    def test_more_than_twenty_cells_go_to_csv(self):
        months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul"]
        grid = [[""] + months] + [[a] + ["1.5"] * 7 for a in ("1110", "1100", "6110")]
        out = self.run_q("1110 1100 6110 Jan Feb Mar Apr May Jun Jul FY13 working forecast", {"[1110]": grid})
        self.assertEqual(out["status"], "ok", _words(out))
        self.assertTrue(out["csv"].startswith(os.path.abspath(self.base)))
        self.assertTrue(os.path.isfile(out["csv"]))
        with open(out["csv"], encoding="utf-8") as f:
            self.assertEqual(f.read().splitlines()[1], "1110,1.5,1.5,1.5,1.5,1.5,1.5,1.5")
        self.assertIn(out["csv"], _sentences(out))

    def test_ambiguous_phrase_rerun_replaces_the_phrase(self):
        bid = self.store._active_id()
        for cube in ("Plan1", "Plan2"):                # an alias table is application-wide: every plan type has it
            self.store.conn.execute("INSERT INTO vocab(build, cube, dim, member, kind, text, norm) VALUES (?,?,?,?,?,?,?)",
                                    (bid, cube, "Account", "6110", "alias:English", "Cash", "cash"))
        self.store.conn.commit()
        out = self.run_q("cash Sep FY13 working forecast")
        self.assertEqual(out["status"], "ask")
        self.assertIn("'cash'", out["question"])
        for option in out["options"]:
            self.assertNotIn("cash Sep", option["rerun"])

    def test_rerun_quotes_the_question(self):
        out = self.run_q('Cash "this year" $x in the working forecast')
        for option in out["options"]:                 # R11: one single-quoted argument that a POSIX shell does not expand
            self.assertRegex(option["rerun"], r"^value '.*'$")
            words = shlex.split(option["rerun"])
            self.assertEqual(words[0], "value")
            self.assertEqual(len(words), 2)
            self.assertEqual(option["rerun"], "value " + shlex.quote(words[1]))

    def test_unmatched_words_are_named_first_and_get_only_their_own_options(self):
        out = self.run_q("revenue variance")
        self.assertEqual(out["status"], "ask")
        self.assertTrue(out["question"].startswith("I could not match 'revenue' and 'variance'."), out["question"])
        self.assertEqual([o["label"] for o in out["options"]], ["Ignore 'revenue'", "Ignore 'variance'"])
        self.assertEqual(out["source"], SOURCE)

    def test_unmatched_word_suggests_members_that_contain_it(self):
        out = self.run_q("vable FY13")
        self.assertIn("1210", out["options"][0]["label"])
        self.assertIn("1210", out["options"][0]["rerun"])

    def test_at_most_six_options(self):
        out = self.run_q("Show me Sales East revenue")
        self.assertLessEqual(len(out["options"]), 6)

    def test_no_snapshot_stops(self):
        empty = fakes.make_store(os.path.join(self.tmp, "empty"), build=False)
        out = V.run_value("cash", fakes.FakeXmla(), empty, {}, SOURCE)
        empty.close()
        self.assertEqual(out["status"], "stop")
        self.assertEqual(out["next"], "build")


    # ------------------------------------------------------------ review fixes

    def test_no_member_question_asks_for_an_account_and_runs_no_mdx(self):
        for question in ('""', "?", "'"):
            out = self.run_q(question)
            self.assertEqual(out["status"], "ask", (question, _words(out)))
            self.assertEqual(self.xmla.sent, [], question)
            self.assertIn("find", " ".join(out["say"]))
            self.assertTrue(any("1110" in o["label"] for o in out["options"]))
            self.assertLessEqual(len(out["options"]), 6)

    def test_scenario_only_question_asks_for_an_account(self):
        out = self.run_q("forecast working FY13")
        self.assertEqual(out["status"], "ask")
        self.assertEqual(self.xmla.sent, [])

    def test_end_of_quarter_keeps_the_other_periods(self):
        out = self.run_q("1110 end of Q3 Jan FY13 working forecast",
                         {"[Sep]": [["", "Jan", "Sep"], ["1110", "1", "2"]]})
        self.assertEqual(out["status"], "ok", _words(out))
        mdx = self.xmla.sent[0]
        self.assertIn("[Jan]", mdx)
        self.assertIn("[Sep]", mdx)
        self.assertNotIn("[Jul]", mdx)
        self.assertNotIn("[Aug]", mdx)

    def test_balance_periods_asks_when_the_phrase_periods_are_unknown(self):
        notes = {"1110": {"aggregation": "last"}}
        self.assertIsNone(V._balance_periods(["Jan", "Sep"], "last", notes, []))
        self.assertEqual(V._balance_periods(["Jul", "Aug", "Sep", "Jan"], "last", notes, ["Jul", "Aug", "Sep"]),
                         ["Sep", "Jan"])

    def test_ask_without_options_is_a_stop_not_an_error(self):
        model = self.store.time_model("Plan1")
        model["years"] = []
        self.store.conn.execute("UPDATE time_model SET json=?", (json.dumps(model),))
        out = self.run_q("1110 this year working forecast")
        self.assertEqual(out["status"], "stop", _words(out))
        self.assertIn("this year", " ".join(out["say"]))

    def test_never_sum_and_account_notes_survive_many_sentences(self):
        grid = [["", "Jan", "Feb"], ["1110", "1", "2"], ["1210", "3", "4"], ["1100", "5", "6"], ["6110", "7", "8"]]
        out = self.run_q("1110 1210 1100 6110 Jan Feb FY13 working forecast", {"[1110]": grid})
        self.assertEqual(out["status"], "ok", _words(out))
        self.assertLessEqual(len(out["say"]), 6)
        self.assertIn("not summed", " ".join(out["say"]))

    def test_fit_say_keeps_notes_and_shortens_rows(self):
        say = V._fit_say("scope", ["r1", "r2", "r3", "r4"], ["n1", "n2", "Values are shown per period, not summed."])
        self.assertLessEqual(len(say), 6)
        self.assertEqual(say[-3:], ["n1", "n2", "Values are shown per period, not summed."])
        self.assertIn("r4", " ".join(say))
        many = V._fit_say("scope", ["r1", "r2"], ["n%d" % i for i in range(9)])
        self.assertLessEqual(len(many), 6)
        for i in range(9):
            self.assertIn("n%d" % i, " ".join(many))
        self.assertIn("r1", " ".join(many))

    def test_rerun_has_no_unescaped_dollar_or_backtick(self):
        out = self.run_q("find '$(id) `x`'")
        for option in out.get("options") or []:      # R11: inside single quotes $ and ` are not expanded
            words = shlex.split(option["rerun"])
            self.assertEqual(option["rerun"], "value " + shlex.quote(words[1]))


if __name__ == "__main__":
    unittest.main()

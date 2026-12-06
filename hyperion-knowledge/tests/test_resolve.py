"""R1-11: phrase resolver (sem_resolve.resolve). Run: python3.13 tests/test_resolve.py"""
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


def _glossary(**members):
    """Glossary with one confirmed entry per phrase: phrase -> (dim, member)."""
    out = {}
    for phrase, (dim, member) in members.items():
        out[phrase.replace("_", " ")] = dict(CONFIRMED, members=[{"dim": dim, "member": member}])
    return out


class ResolveTest(unittest.TestCase):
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

    def res(self, text, conv=None, cube=None):
        return R.resolve(text, self.store, conv or {}, cube)

    # ---- shape
    def test_shape(self):
        r = self.res("cash")
        self.assertEqual(sorted(r), ["ambiguous", "assumed", "candidates", "ignored", "members", "time", "unmatched"])
        self.assertEqual(r["time"]["periods"], [])

    def test_empty_question_and_empty_store(self):
        self.assertEqual(self.res("")["members"], {})
        empty = fakes.make_store(os.path.join(self.tmp, "empty"), build=False)
        r = R.resolve("cash FY13", empty, {})
        empty.close()
        self.assertEqual(r["members"], {})
        self.assertEqual(r["unmatched"], ["cash"])
        self.assertEqual(r["time"]["unresolved"], ["fy13"])

    # ---- exact, prefix
    def test_cash_exact_label_and_prefix(self):
        r = self.res("What does the word 'cash' match?")
        self.assertEqual(r["members"], {"Account": ["1110"]})
        self.assertIn("also matched 1100 by prefix", r["assumed"])
        self.assertEqual(r["ambiguous"], [])
        self.assertEqual(r["unmatched"], [])
        self.assertIn("word", r["ignored"])

    def test_exact_name_and_code(self):
        r = self.res("1110 and 1100")
        self.assertEqual(r["members"], {"Account": ["1110", "1100"]})
        self.assertEqual(r["unmatched"], [])

    def test_exact_beats_prefix(self):
        r = self.res("1100")
        self.assertEqual(r["members"], {"Account": ["1100"]})
        self.assertEqual(r["assumed"], [])

    def test_alias_and_multiword_phrase(self):
        r = self.res("Total Entity resources")
        self.assertEqual(r["members"], {"Entity": ["Total Entity", "100"]})

    def test_prefix_only_single_pick_and_multi_ask(self):
        r = self.res("salar")
        self.assertEqual(r["members"], {"Account": ["6110"]})
        self.assertEqual(r["assumed"], ["salar matched 6110 by prefix"])
        r = self.res("tota")
        self.assertEqual(r["members"], {})
        self.assertEqual(r["ambiguous"], ["tota"])
        self.assertEqual(set(c["matched_on"] for c in r["candidates"]["tota"]), set(["prefix"]))

    def add_vocab(self, **row):
        """Add one vocabulary row to the active build (cube of the first row unless given)."""
        first = self.store.vocab()[0]
        row = dict(dict((k, first[k]) for k in ("cube", "dim", "member", "kind", "text", "norm")), **row)
        self.store.conn.execute(
            "INSERT INTO vocab(build, cube, dim, member, kind, text, norm) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (self.store._active_id(), row["cube"], row["dim"], row["member"], row["kind"], row["text"], row["norm"]))

    def test_exact_in_two_dimensions_is_ambiguous(self):
        self.add_vocab(dim="Product", member="Plan", kind="name", text="Plan", norm="plan")
        r = self.res("plan")
        self.assertEqual(r["ambiguous"], ["plan"])
        self.assertEqual(r["members"], {})
        self.assertEqual(sorted(c["dim"] for c in r["candidates"]["plan"]), ["Product", "Scenario"])

    def test_two_equal_exact_in_one_dimension_is_ambiguous(self):
        self.add_vocab(dim="Account", member="1100", kind="label:X", text="Cash", norm="cash")
        r = self.res("cash")
        self.assertEqual(r["ambiguous"], ["cash"])
        self.assertEqual(sorted(c["member"] for c in r["candidates"]["cash"]), ["1100", "1110"])
        self.assertEqual(r["members"], {})

    # ---- fuzzy
    def test_fuzzy_goes_to_candidates_only(self):
        r = self.res("forecasst")
        self.assertEqual(r["members"], {})
        self.assertEqual(r["ambiguous"], ["forecasst"])
        c = r["candidates"]["forecasst"][0]
        self.assertEqual((c["dim"], c["member"], c["matched_on"]), ("Scenario", "Forecast", "fuzzy"))
        self.assertGreaterEqual(c["score"], 0.8)
        self.assertEqual(r["unmatched"], [])

    def test_below_cutoff_is_unmatched(self):
        self.assertEqual(self.res("flurbo")["unmatched"], ["flurbo"])

    # ---- quoted
    def test_quoted_text_is_one_phrase(self):
        r = self.res('"total entity" cash')
        self.assertEqual(r["members"], {"Entity": ["Total Entity"], "Account": ["1110"]})
        r = self.res('"cash flurbo"')
        self.assertEqual(r["members"], {})
        self.assertEqual(r["unmatched"], ["cash flurbo"])

    def test_code_label_pair_in_quotes(self):
        r = self.res('"1110: cash"')
        self.assertEqual(r["members"], {"Account": ["1110"]})

    # ---- glossary
    def test_glossary_confirmed_only(self):
        gl = _glossary(liquidity=("Account", "1110"))
        r = self.res("show liquidity", {"glossary": gl})
        self.assertEqual(r["members"], {"Account": ["1110"]})
        self.assertEqual(r["unmatched"], [])
        proposed = {"liquidity": {"members": [{"dim": "Account", "member": "1110"}], "status": "proposed"}}
        r = self.res("show liquidity", {"glossary": proposed})
        self.assertEqual(r["members"], {})
        self.assertEqual(r["unmatched"], ["liquidity"])

    def test_glossary_beats_exact_match(self):
        gl = _glossary(cash=("Account", "1100"))
        r = self.res("cash", {"glossary": gl})
        self.assertEqual(r["members"], {"Account": ["1100"]})

    # ---- time
    def test_time_is_resolved_first(self):
        r = self.res("cash Q3 FY13")
        self.assertEqual(r["time"]["periods"], ["Jul", "Aug", "Sep"])
        self.assertEqual(r["time"]["years"], ["FY13"])
        self.assertEqual(r["members"], {"Account": ["1110"]})
        self.assertEqual(r["unmatched"], [])

    def test_this_year_unresolved_without_confirmed_word(self):
        r = self.res("Cash this year in the working forecast")
        self.assertEqual(r["time"]["unresolved"], ["this year"])
        self.assertEqual(r["time"]["years"], [])
        self.assertEqual(r["members"], {"Account": ["1110"], "Version": ["Working"], "Scenario": ["Forecast"]})
        self.assertEqual(r["unmatched"], [])
        self.assertNotIn("year", r["ignored"])

    def test_this_year_resolved_with_confirmed_word(self):
        conv = {"time_words": {"this year": dict(CONFIRMED, subvar="CurYr")}}
        r = self.res("cash this year", conv)
        self.assertEqual(r["time"]["years"], ["FY13"])

    # ---- the Haiku-eval questions that concern resolution
    def test_eval_1_2(self):
        r = self.res("What was cash at the end of Q3 FY13 in the working forecast?")
        self.assertEqual(r["members"], {"Account": ["1110"], "Version": ["Working"], "Scenario": ["Forecast"]})
        self.assertEqual(r["time"]["periods"], ["Jul", "Aug", "Sep"])
        self.assertEqual(r["time"]["balance_point"], "last")
        self.assertEqual(r["time"]["years"], ["FY13"])
        self.assertEqual(r["unmatched"], [])
        r = self.res("What was cash at the end of Q3 FY13 in the forecast?")
        self.assertEqual(r["members"], {"Account": ["1110"], "Scenario": ["Forecast"]})
        self.assertNotIn("Version", r["members"])

    def test_eval_6_receivables(self):
        r = self.res("Which accounts are about receivables?")
        self.assertEqual(r["members"], {})
        self.assertEqual(r["unmatched"], ["receivables"])
        self.assertEqual(r["ignored"], ["accounts"])

    def test_eval_7_sales_east(self):
        r = self.res("Show me Sales East revenue")
        self.assertEqual(r["members"], {"Entity": ["420"]})
        self.assertEqual(r["unmatched"], ["revenue"])

    def test_eval_8_flurbo(self):
        r = self.res("What is the value of flurbo for FY13?")
        self.assertEqual(r["unmatched"], ["flurbo"])
        self.assertEqual(r["ignored"], ["value"])
        self.assertEqual(r["time"]["years"], ["FY13"])

    def test_eval_14_opening_balance(self):
        r = self.res("Opening balance of cash in FY13 working forecast")
        self.assertEqual(r["time"]["periods"], ["BegBalance"])
        self.assertEqual(r["members"]["Account"], ["1110"])
        self.assertEqual(r["unmatched"], [])

    def test_eval_15_variance(self):
        r = self.res("Rent expense variance Q1 FY13 actual vs plan")
        self.assertEqual(r["members"], {"Scenario": ["Actual", "Plan"]})
        self.assertEqual(r["unmatched"], ["rent", "expense", "variance"])
        self.assertEqual(r["time"]["periods"], ["Jan", "Feb", "Mar"])

    def test_eval_16_cash_match(self):
        r = self.res("What does the word 'cash' match?")
        self.assertEqual(r["members"], {"Account": ["1110"]})
        self.assertEqual(r["assumed"], ["also matched 1100 by prefix"])

    def test_eval_19_this_year(self):
        r = self.res("Cash this year in the working forecast")
        self.assertEqual(r["time"]["unresolved"], ["this year"])
        self.assertEqual(r["time"]["years"], [])

    def test_eval_25_russian(self):
        r = self.res("Выручка Sales East FY13 working forecast")
        self.assertEqual(r["unmatched"], ["выручка"])
        self.assertEqual(r["members"], {"Entity": ["420"], "Version": ["Working"], "Scenario": ["Forecast"]})

    def test_second_cube(self):
        r = self.res("cash", cube="Plan2")
        self.assertEqual(r["members"], {"Account": ["1110"]})


    def test_glossary_entry_with_unknown_member_is_ignored_and_named(self):
        conv = {"glossary": {"revenue": dict(CONFIRMED, members=[{"dim": "Account", "member": "9999"}])}}
        r = self.res("revenue", conv)
        self.assertNotIn("9999", sum(r["members"].values(), []))
        self.assertTrue(any("revenue" in s and "9999" in s for s in r["assumed"]), r["assumed"])
        conv = {"glossary": {"revenue": dict(CONFIRMED, members=[{"dim": "Nodim", "member": "1110"}])}}
        r = self.res("revenue", conv)
        self.assertEqual(r["members"].get("Nodim"), None)
        self.assertTrue(any("revenue" in s for s in r["assumed"]))


if __name__ == "__main__":
    unittest.main()

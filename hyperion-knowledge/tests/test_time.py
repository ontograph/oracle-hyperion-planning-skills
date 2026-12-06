"""R1-10: time phrases (sem_time). Run: python3.13 tests/test_time.py"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))

import sem_text as S
import sem_time as T

QUARTERS = {"Q1": ["Jan", "Feb", "Mar"], "Q2": ["Apr", "May", "Jun"],
            "Q3": ["Jul", "Aug", "Sep"], "Q4": ["Oct", "Nov", "Dec"]}
MONTHS_12 = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

FULL_MODEL = {"months": MONTHS_12, "special": ["BegBalance"], "quarters": QUARTERS,
              "years": ["FY12", "FY13", "FY14"], "dts": {"YTD": "YTD"}}
NO_BEG_MODEL = dict(FULL_MODEL, special=[])
NO_QUARTERS_MODEL = dict(FULL_MODEL, quarters={})
NO_DTS_MODEL = dict(FULL_MODEL, dts={})
NO_SEP_MODEL = dict(FULL_MODEL, months=MONTHS_12[:8])

SUBVARS = {"CurYr": "FY13", "CurMonth": "Nov", "LastYr": "FY12"}


def _confirmed(subvar, by="NAME"):
    """A confirmed time word entry."""
    return {"subvar": subvar, "status": "confirmed", "confirmed_by": by, "confirmed_on": "2026-12-07"}


CONFIRMED = {"time_words": {"this year": _confirmed("CurYr"), "this month": _confirmed("CurMonth"),
                            "last year": {"subvar": "LastYr", "status": "proposed",
                                          "evidence": "sub-var LastYr is FY12"}}}
UNNAMED = {"time_words": {"this year": {"subvar": "CurYr", "status": "confirmed"}}}

MODELS = {"full": FULL_MODEL, "no_beg": NO_BEG_MODEL, "no_quarters": NO_QUARTERS_MODEL, "no_dts": NO_DTS_MODEL,
          "no_sep": NO_SEP_MODEL}
JUL_TO_SEP = ["Jul", "Aug", "Sep"]
JUL_TO_SEP_SENTENCE = "Jul to Sep read as Jul, Aug, Sep."
CONVS = {"confirmed": CONFIRMED, "none": {}, "unnamed": UNNAMED}

# (question, options, expected keys). options: model=, subvars=, conv= (keys of the dicts above).
CASES = [
    ("What was cash in Q3 FY13?", {},
     {"periods": ["Jul", "Aug", "Sep"], "years": ["FY13"], "consumed": [4, 5], "unresolved": []}),
    ("end of q3 fy13", {},
     {"periods": ["Jul", "Aug", "Sep"], "years": ["FY13"], "balance_point": "last", "consumed": [0, 1, 2, 3]}),
    ("cash at end of Q3 FY13", {},
     {"periods": ["Jul", "Aug", "Sep"], "balance_point": "last", "consumed": [2, 3, 4, 5]}),
    ("end of mar", {},
     {"periods": ["Mar"], "balance_point": "last", "consumed": [0, 1, 2]}),
    ("end", {}, {"periods": [], "balance_point": None, "consumed": [], "unresolved": []}),
    ("Q1 Q2", {}, {"periods": MONTHS_12[:6], "consumed": [0, 1]}),
    ("q1 q1 jan", {}, {"periods": ["Jan", "Feb", "Mar"], "consumed": [0, 1, 2]}),
    ("Jan and Mar", {}, {"periods": ["Jan", "Mar"], "consumed": [0, 2]}),
    ("January sales", {}, {"periods": ["Jan"], "consumed": [0]}),
    ("q2", {"model": "no_quarters"}, {"periods": [], "unresolved": ["q2"], "consumed": []}),
    ("Jan 2013", {}, {"periods": ["Jan"], "years": ["FY13"], "consumed": [0, 1],
                      "assumed": ["2013 read as FY13."]}),
    ("2013 cash", {}, {"years": ["FY13"], "consumed": [0]}),
    ("1110 cash", {}, {"years": [], "consumed": [], "unresolved": []}),
    ("2099", {}, {"years": [], "consumed": []}),
    ("fy14 fy99", {}, {"years": ["FY14"], "unresolved": ["fy99"], "consumed": [0]}),
    ("fy13 fy13", {}, {"years": ["FY13"], "consumed": [0, 1]}),
    ("opening balance of 1110", {}, {"periods": ["BegBalance"], "consumed": [0, 1]}),
    ("opening balance", {"model": "no_beg"}, {"periods": [], "unresolved": ["opening balance"], "consumed": []}),
    ("this year", {"conv": "confirmed"}, {"years": ["FY13"], "consumed": [0, 1], "unresolved": []}),
    ("this year fy13", {"conv": "confirmed"}, {"years": ["FY13"], "consumed": [0, 1, 2]}),
    ("this year", {"conv": "none"}, {"years": [], "unresolved": ["this year"], "consumed": []}),
    ("this year", {"conv": "unnamed"}, {"years": [], "unresolved": ["this year"], "consumed": []}),
    ("this year", {"conv": "confirmed", "subvars": {}}, {"years": [], "unresolved": ["this year"]}),
    ("this year", {"conv": "confirmed", "subvars": {"CurYr": "FY99"}},
     {"years": [], "unresolved": ["this year"]}),
    ("last year", {"conv": "confirmed"}, {"years": [], "unresolved": ["last year"], "consumed": []}),
    ("this month", {"conv": "confirmed"}, {"periods": ["Nov"], "consumed": [0, 1]}),
    ("this month", {"conv": "none"}, {"periods": [], "unresolved": ["this month"]}),
    ("ytd cash", {}, {"periods": ["YTD"], "consumed": [0]}),
    ("year to date cash", {}, {"periods": ["YTD"], "consumed": [0, 1, 2]}),
    ("show year-to-date cash", {}, {"periods": ["YTD"], "consumed": [1]}),
    ("ytd", {"model": "no_dts"}, {"periods": [], "unresolved": ["ytd"], "consumed": []}),
    ("ytd q3", {}, {"periods": ["YTD", "Jul", "Aug", "Sep"], "consumed": [0, 1]}),
    ("this year", {"conv": "confirmed", "model": "no_dts"}, {"years": ["FY13"], "consumed": [0, 1]}),
    # month ranges
    ("Jul to Sep", {}, {"periods": JUL_TO_SEP, "consumed": [0, 1, 2], "unresolved": [],
                        "assumed": [JUL_TO_SEP_SENTENCE]}),
    ("jul-sep", {}, {"periods": JUL_TO_SEP, "consumed": [0], "unresolved": [],
                     "assumed": [JUL_TO_SEP_SENTENCE]}),
    ("from jul to sep", {}, {"periods": JUL_TO_SEP, "consumed": [0, 1, 2, 3], "unresolved": [],
                             "assumed": [JUL_TO_SEP_SENTENCE]}),
    ("july through september", {}, {"periods": JUL_TO_SEP, "consumed": [0, 1, 2], "unresolved": [],
                                     "assumed": [JUL_TO_SEP_SENTENCE]}),
    ("sales Jul to Sep FY13", {}, {"periods": JUL_TO_SEP, "years": ["FY13"], "consumed": [1, 2, 3, 4],
                                   "unresolved": []}),
    ("sep to jul", {}, {"periods": ["Sep", "Jul"], "consumed": [0, 2], "unresolved": ["sep to jul"],
                        "assumed": []}),
    ("nov to feb", {}, {"periods": ["Nov", "Feb"], "consumed": [0, 2], "unresolved": ["nov to feb"],
                        "assumed": []}),
    ("jul to sep", {"model": "no_sep"}, {"periods": ["Jul"], "consumed": [0], "unresolved": ["jul to sep"],
                                         "assumed": []}),
    ("end of q3", {}, {"periods": JUL_TO_SEP, "balance_point": "last", "unresolved": []}),
]


class TimeTest(unittest.TestCase):
    """Table-driven checks of parse_time with temporary convention, snapshot and connection folders."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._saved = {}
        for name in ("HYPERION_CONVENTIONS_DIR", "HYPERION_KNOWLEDGE_DIR", "HYPERION_CONN_DIR"):
            self._saved[name] = os.environ.get(name)
            os.environ[name] = os.path.join(self._tmp.name, name.lower())

    def tearDown(self):
        for name, value in self._saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        self._tmp.cleanup()

    def _parse(self, question, model="full", subvars=None, conv="confirmed"):
        """parse_time on the tokens of a question with the chosen fixtures."""
        sub = SUBVARS if subvars is None else subvars
        return T.parse_time(S.tokens(question), MODELS[model], sub, CONVS[conv])

    def test_table(self):
        """Every table row gives the expected keys."""
        for question, options, expected in CASES:
            with self.subTest(question=question, options=options):
                result = self._parse(question, model=options.get("model", "full"),
                                     subvars=options.get("subvars"), conv=options.get("conv", "confirmed"))
                for key, value in expected.items():
                    self.assertEqual(result[key], value, "key %s for %r" % (key, question))

    def test_result_shape(self):
        """Every result has the six keys of the contract, and lists are lists."""
        result = self._parse("end of q3 this year cash")
        self.assertEqual(sorted(result), ["assumed", "balance_point", "consumed", "periods", "unresolved", "years"])
        self.assertIn(result["balance_point"], ("last", "first", None))
        self.assertIsInstance(result["consumed"], list)

    def test_never_guesses_scenario_version_or_year(self):
        """Without a confirmed time word, 'this year' never becomes a year member."""
        result = self._parse("this year sales", conv="none")
        self.assertEqual(result["years"], [])
        self.assertEqual(result["unresolved"], ["this year"])

    def test_empty_and_missing_inputs(self):
        """No tokens, or no time model, gives an empty result and no error."""
        for tokens, model, subvars, conv in (([], FULL_MODEL, SUBVARS, {}), (["q1"], None, None, None),
                                             (["this", "year"], {}, {}, {})):
            with self.subTest(tokens=tokens):
                result = T.parse_time(tokens, model, subvars, conv)
                self.assertEqual(result["periods"], [])
                self.assertEqual(result["years"], [])
                self.assertEqual(result["consumed"], [])

    def test_tokens_are_not_modified(self):
        """The token list given by the caller is not changed."""
        tokens = S.tokens("End of Q3 FY13")
        before = list(tokens)
        T.parse_time(tokens, FULL_MODEL, SUBVARS, CONFIRMED)
        self.assertEqual(tokens, before)


if __name__ == "__main__":
    unittest.main()

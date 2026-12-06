"""Tests of number semantics (scripts/sem_rules.py). Run: python3.13 tests/test_rules.py"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))

from sem_rules import notes  # noqa: E402

CASH_LABEL = "Cash (1110)"
CASH = {"Name": "1110", "Dimension": "Account", "PlanningAccountType": "Asset",
        "TimeBalance": "Balance", "SkipValue": "none", "VarianceReporting": "NonExpense"}
REVENUE = {"Name": "4110", "Dimension": "Account", "PlanningAccountType": "Revenue",
           "TimeBalance": "Flow", "SkipValue": "none", "VarianceReporting": "NonExpense"}
EXPENSE = {"Name": "6110", "Dimension": "Account", "PlanningAccountType": "Expense",
           "TimeBalance": "Flow", "SkipValue": "none", "VarianceReporting": "Expense"}
PERCENT = {"Name": "9100", "Dimension": "Account", "PlanningAccountType": "Asset",
           "DataType": "Percentage", "TimeBalance": "Average", "SkipValue": "none"}
SMART = {"Name": "9200", "Dimension": "Account", "DataType": "Smart List",
         "TimeBalance": "Flow", "SkipValue": "none"}

PERCENT_SAY = "%s is a percentage, so it is not summed or averaged across periods." % CASH_LABEL


def with_props(base, **changes):
    """Copy of a property dict with some keys changed; None removes a key."""
    out = dict(base)
    for key, value in changes.items():
        if value is None:
            out.pop(key, None)
        else:
            out[key] = value
    return out


class NotesTest(unittest.TestCase):
    """Table-driven checks of notes() output."""

    def check(self, props, periods, years, label, aggregation, never_sum, say=None, say_has=None):
        """Assert the aggregation, never_sum and the sentences of one call."""
        result = notes(props, periods, years, label)
        self.assertEqual(result["aggregation"], aggregation)
        self.assertEqual(result["never_sum"], never_sum)
        self.assertLessEqual(len(result["say"]), 4)
        if say is not None:
            self.assertEqual(result["say"], say)
        for fragment in say_has or []:
            self.assertTrue(any(fragment in s for s in result["say"]),
                            "%r not in %r" % (fragment, result["say"]))
        return result

    def test_cash_balance_cases(self):
        """Cash (Balance) over one period, several periods and years."""
        cases = [
            (["Sep"], [], "last", False,
             ["%s is a balance account, so Sep means the closing balance (last period), not a sum." % CASH_LABEL]),
            (["Jul", "Aug", "Sep"], [], "last", True,
             ["%s is a balance account: show each period's balance, do not add them." % CASH_LABEL]),
            (["Sep"], ["FY12", "FY13"], "last", True,
             ["%s is a balance account, so Sep means the closing balance (last period), not a sum." % CASH_LABEL,
              "Balances are never added across years."]),
            ([], ["FY12", "FY13"], "last", True,
             ["%s is a balance account, so the selected period means the closing balance (last period), not a sum."
              % CASH_LABEL, "Balances are never added across years."]),
            ([], [], "last", False, None),
        ]
        for periods, years, agg, never, say in cases:
            with self.subTest(periods=periods, years=years):
                result = self.check(CASH, periods, years, CASH_LABEL, agg, never)
                if say is not None:
                    self.assertEqual(result["say"], say)

    def test_flow_and_expense(self):
        """Flow revenue adds up; an expense also gets the favourable-variance sentence."""
        self.check(REVENUE, ["Jan", "Feb"], ["FY13"], "Revenue (4110)", "sum", False,
                   say=["Revenue (4110) is a flow account, so periods add up."])
        self.check(REVENUE, ["Jan"], [], "Revenue (4110)", "sum", False)
        result = self.check(EXPENSE, ["Jan", "Feb"], [], "Rent (6110)", "sum", False,
                            say=["Rent (6110) is a flow account, so periods add up.",
                                 "Rent (6110) is an expense: spending below plan is favourable."])
        self.assertEqual(len(result["say"]), 2)

    def test_first_fill_average_weighted(self):
        """Each time-balance type gives its aggregation and sentence."""
        cases = [
            ("First", ["Jan", "Feb"], "first", True, "first-period account"),
            ("Fill", ["Jan", "Feb"], "last", True, "fills missing periods from the last value"),
            ("Average", ["Jan", "Feb"], "average", True, "is averaged over the periods"),
            ("Weighted Average - Actual_Actual", ["Jan"], "average", False, "weighted average over days"),
            ("weighted average - actual_365", ["Jan", "Feb"], "average", True, "weighted average over days"),
        ]
        for tb, periods, agg, never, fragment in cases:
            with self.subTest(time_balance=tb):
                props = with_props(CASH, TimeBalance=tb)
                self.check(props, periods, [], CASH_LABEL, agg, never, say_has=[fragment])

    def test_first_single_period_and_balance_years(self):
        """First with one period names it; Fill and First across years never add."""
        self.check(with_props(CASH, TimeBalance="First"), ["Sep"], [], CASH_LABEL, "first", False,
                   say_has=["Sep means the opening/first period, not a sum."])
        self.check(with_props(CASH, TimeBalance="Fill"), ["Sep"], ["FY12", "FY13"], CASH_LABEL, "last", True,
                   say_has=["Balances are never added across years."])
        self.check(with_props(CASH, TimeBalance="First"), [], ["FY12", "FY13"], CASH_LABEL, "first", True,
                   say_has=["Balances are never added across years."])

    def test_skip_value_variants(self):
        """SkipValue other than none names the skipped periods, only for time-balance types that pick a value."""
        cases = [
            ("missing", "missing periods are skipped"),
            ("zeros", "zero periods are skipped"),
            ("missing and zeros", "missing and zero periods are skipped"),
            ("Missing And Zeros", "missing and zero periods are skipped"),
        ]
        for skip, fragment in cases:
            with self.subTest(skip=skip):
                props = with_props(CASH, SkipValue=skip)
                result = self.check(props, ["Sep"], [], CASH_LABEL, "last", False, say_has=[fragment])
                self.assertIn("Skip value '%s'" % skip, result["say"][-1])
        for skip in ("none", "None", "NONE"):
            with self.subTest(skip=skip):
                self.check(with_props(CASH, SkipValue=skip), ["Sep"], [], CASH_LABEL, "last", False,
                           say=["%s is a balance account, so Sep means the closing balance (last period), not a sum."
                                % CASH_LABEL])
        with self.subTest(skip="flow"):
            self.check(with_props(REVENUE, SkipValue="zeros"), ["Jan"], [], "Revenue (4110)", "sum", False,
                       say=["Revenue (4110) is a flow account, so periods add up."])
        with self.subTest(skip="missing key"):
            self.check(with_props(CASH, SkipValue=None), ["Sep"], [], CASH_LABEL, "last", False,
                       say=["%s is a balance account, so Sep means the closing balance (last period), not a sum."
                            % CASH_LABEL])

    def test_percentage_account(self):
        """Percentage accounts never sum or average; they say so and drop the time sentence."""
        result = self.check(PERCENT, ["Jan", "Feb", "Mar"], [], CASH_LABEL, "none", True, say=[PERCENT_SAY])
        self.assertEqual(len(result["say"]), 1)
        self.check(PERCENT, ["Jan"], [], CASH_LABEL, "none", False, say=[PERCENT_SAY])
        self.check(with_props(PERCENT, DataType=None, PlanningAccountType="Ratio"), ["Jan", "Feb"], [],
                   CASH_LABEL, "none", True, say=[PERCENT_SAY])
        self.check(with_props(CASH, PlanningAccountType="Percentage", DataType=None), ["Jan", "Feb", "Mar"],
                   [], CASH_LABEL, "none", True, say=[PERCENT_SAY])
        self.check(with_props(PERCENT, DataType="Percentage", TimeBalance=None), ["Jan", "Feb", "Mar"], [],
                   CASH_LABEL, "none", True, say=[PERCENT_SAY])

    def test_smart_list(self):
        """Smart List values get the show-the-label sentence."""
        self.check(SMART, ["Jan"], [], "Method (9200)", "sum", False,
                   say=["Method (9200) is a flow account, so periods add up.",
                        "Method (9200) holds Smart List values; show the label, not the code."])
        self.check(with_props(SMART, DataType="smart list", TimeBalance=None), [], [], "Method (9200)", "none",
                   False, say=["Method (9200) holds Smart List values; show the label, not the code."])

    def test_unknown_properties_say_nothing(self):
        """A missing key is unknown: no time sentence, no aggregation, no skip."""
        self.check({}, ["Sep"], [], CASH_LABEL, "none", False, say=[])
        self.check({}, ["Jan", "Feb", "Mar"], [], CASH_LABEL, "none", True, say=[])
        self.check(with_props(CASH, TimeBalance="Mystery"), ["Sep"], ["FY12", "FY13"], CASH_LABEL,
                   "none", True, say=[])
        self.check(with_props(CASH, TimeBalance=None, SkipValue="zeros"), ["Sep"], [], CASH_LABEL,
                   "none", False, say=[])
        self.check(None, None, None, CASH_LABEL, "none", False, say=[])

    def test_begbalance(self):
        """BegBalance adds its sentence and counts as a single period."""
        result = self.check(CASH, ["BegBalance"], [], CASH_LABEL, "last", False,
                            say=["%s is a balance account, so BegBalance means the closing balance (last period), "
                                 "not a sum." % CASH_LABEL,
                                 "BegBalance is the opening balance and lies outside YearTotal."])
        self.assertEqual(len(result["say"]), 2)
        self.check(CASH, ["begbalance", "Jan", "Feb"], [], CASH_LABEL, "last", False,
                   say_has=["lies outside YearTotal."])
        self.check(REVENUE, ["BEGBALANCE"], [], "Revenue (4110)", "sum", False,
                   say_has=["lies outside YearTotal.", "flow account"])

    def test_sentence_cap_and_no_numbers(self):
        """Never more than four sentences; sentences hold no digits apart from the member label."""
        props = {"TimeBalance": "Balance", "SkipValue": "missing", "VarianceReporting": "Expense",
                 "DataType": "Smart List"}
        result = notes(props, ["BegBalance", "Jan"], ["FY12", "FY13"], "Label")
        self.assertEqual(len(result["say"]), 4)
        for sentence in notes(CASH, ["Sep"], ["FY12", "FY13"], "Cash")["say"] + \
                notes(EXPENSE, ["Jan"], [], "Rent")["say"] + \
                notes(PERCENT, ["Jan"], [], "Pct")["say"]:
            self.assertFalse(any(ch.isdigit() for ch in sentence), sentence)

    def test_never_sum_truth_table(self):
        """never_sum is True for last/first/average/none with several periods or years; False for sum."""
        time_cases = [
            ("Flow", "sum"), ("Balance", "last"), ("Fill", "last"), ("First", "first"),
            ("Average", "average"), ("Weighted Average - Actual_365", "average"), ("Unknown", "none"),
        ]
        shapes = [
            (["Sep"], [], False), ([], ["FY13"], False), (["Sep"], ["FY13"], False),
            (["Jul", "Aug"], [], True), ([], ["FY12", "FY13"], True), (["Jul"], ["FY12", "FY13"], True),
            ([], [], False),
        ]
        for tb, agg in time_cases:
            for periods, years, expected in shapes:
                with self.subTest(time_balance=tb, periods=periods, years=years):
                    result = notes(with_props(CASH, TimeBalance=tb), periods, years, CASH_LABEL)
                    self.assertEqual(result["aggregation"], agg)
                    expect = False if agg == "sum" else expected
                    self.assertEqual(result["never_sum"], expect)
        for periods, years, expected in shapes:
            with self.subTest(percent=True, periods=periods, years=years):
                result = notes(PERCENT, periods, years, CASH_LABEL)
                self.assertEqual(result["never_sum"], expected)


if __name__ == "__main__":
    unittest.main()

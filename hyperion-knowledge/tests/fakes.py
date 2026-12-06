"""Offline fakes for the knowledge skill: FakeSV answers Smart View requests from tests/fixtures, FakeXmla returns canned MDX rows.

No network: FakeSV never opens a connection. Every request name that reaches the wire is recorded in .sent.
"""
import html
import os
import re

import _paths                                      # noqa: F401  puts the API clients on sys.path
from sem_build import GuardedSmartView

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
NOT_VALID = b'<exception errcode="10005" type="error"><desc>Not a valid request</desc></exception>'


def fixture_path(base):
    """Path of tests/fixtures/<base>.xml, else <base>.synthetic.xml; None when neither exists."""
    for fname in (base + ".xml", base + ".synthetic.xml"):
        path = os.path.join(FIXTURES, fname)
        if os.path.isfile(path):
            return path
    return None


def member_info_answer(dim, member_to_fixture, default="GetMemberInformation"):
    """Callable answer for GetMemberInformation of one dimension: the fixture name (no .xml) mapped to the requested member.

    Requests for other dimensions, or for members not in the mapping, get the default fixture."""
    def answer(xml):
        dim_m = re.search(r"<dimension>(.*?)</dimension>", xml, re.S)
        mbr_m = re.search(r"<member>(.*?)</member>", xml, re.S)
        if not mbr_m or (dim_m and html.unescape(dim_m.group(1)) != dim):
            return default
        return member_to_fixture.get(html.unescape(mbr_m.group(1)), default)
    return answer


class FakeSV(GuardedSmartView):
    """SmartView client that answers from fixtures or from the `answers` given.

    answers: request name -> bytes (the answer), a fixture name without .xml, or a callable(request_xml) returning either.
    A request name without an entry is answered from tests/fixtures/<name>.xml (or <name>.synthetic.xml).
    """

    def __init__(self, answers=None):
        super().__init__(url="http://offline.invalid/SmartView", password="offline", server="srv")
        self.app = "Vision"
        self.cube = "Plan1"
        self.answers = dict(answers or {})
        self.sent = []

    def _post(self, xml, name="?"):
        """Return the answer bytes for request `name`; record the name in .sent first."""
        self.sent.append(name)
        answer = self.answers.get(name, name)
        if callable(answer):
            answer = answer(xml)
        if isinstance(answer, bytes):
            return answer
        path = fixture_path(answer)
        if path is None:
            if answer == name and name not in self.answers:
                return NOT_VALID
            raise FileNotFoundError("no fixture named %r in tests/fixtures" % answer)
        with open(path, "rb") as f:
            return f.read()

    def export_rule_repository(self):
        """The Calc Manager repository (HBRRepo) as bytes: the sample export in tests/fixtures/HBRRepo.xml."""
        self.sent.append("ExportBusinessRuleXML")
        with open(os.path.join(FIXTURES, "HBRRepo.xml"), "rb") as f:
            return f.read()


class FakeXmla:
    """XMLA client stand-in: mdx() returns the rows of the first rows_by_query key that the statement contains."""

    def __init__(self, rows_by_query=None):
        self.rows_by_query = dict(rows_by_query or {})
        self.sent = []

    def mdx(self, stmt, catalog):
        """Record the statement; return {"rows": [...]} (a copy of the rows), or {"rows": []} when no key matches."""
        self.sent.append(stmt)
        for key, rows in self.rows_by_query.items():
            if key in stmt:
                return {"rows": [list(r) for r in rows]}
        return {"rows": []}


# ---------------------------------------------------------------- make_store

PERIOD_MEMBERS = [("Period", 0, "Period"), ("BegBalance", 1, "Beginning Balance"), ("YearTotal", 1, "Year Total"),
                  ("Q1", 2, "Quarter 1"), ("Jan", 3, "January"), ("Feb", 3, "February"), ("Mar", 3, "March"),
                  ("Q2", 2, "Quarter 2"), ("Apr", 3, "April"), ("May", 3, "May"), ("Jun", 3, "June"),
                  ("Q3", 2, "Quarter 3"), ("Jul", 3, "July"), ("Aug", 3, "August"), ("Sep", 3, "September"),
                  ("Q4", 2, "Quarter 4"), ("Oct", 3, "October"), ("Nov", 3, "November"), ("Dec", 3, "December")]
FIXTURE_DIM_MEMBERS = {
    "Account": [("Account", 0, "Account"), ("1100", 1, "1100: Cash and Short Term Equivalents"), ("1110", 2, "1110: Cash"),
                ("1210", 1, "1210: Accounts Receivable"), ("6110", 1, "6110: Salaries"), ("Margin", 1, "Margin")],
    "Period": PERIOD_MEMBERS,
    "Year": [("Year", 0, "Year"), ("No Year", 1, "No Year"), ("FY12", 1, "FY12"), ("FY13", 1, "FY13"), ("FY14", 1, "FY14")],
    "Scenario": [("Scenario", 0, "Scenario"), ("Actual", 1, "Actual"), ("Forecast", 1, "Forecast"), ("Plan", 1, "Plan")],
    "Version": [("Version", 0, "Version"), ("Working", 1, "Working"), ("Final", 1, "Final")],
    "Product": [("Product", 0, "Product"), ("No Product", 1, "No Product")],
}      # the Entity dimension keeps the sample fixture (TD, 000, 100, ...)
FIXTURE_MEMBER_INFO = {("Account", "6110"): "GetMemberInformation.expense.synthetic",
                       ("Account", "1210"): "GetMemberInformation.receivable.synthetic",
                       ("Account", "Margin"): "GetMemberInformation.margin.synthetic",
                       ("Scenario", "Forecast"): "GetMemberInformation.scenario.synthetic",
                       ("Version", "Working"): "GetMemberInformation.version.synthetic",
                       ("Version", "Final"): "GetMemberInformation.version2.synthetic"}
FIXTURE_ENGLISH_ALIAS = {"1110": "1110: Cash"}


def _xml_bytes(root, **fields):
    """A minimal answer: <root><field enc="1">a|b|c</field>...</root>."""
    body = "".join('<%s enc="1">%s</%s>' % (k, "|".join(str(x) for x in v), k) for k, v in fields.items())
    return ('<?xml version="1.0" standalone="yes"?><%s>%s</%s>' % (root, body, root)).encode("utf-8")


def _dim_and_member(xml):
    dim = re.search(r"<dim(?:ension)?>(.*?)</dim(?:ension)?>", xml, re.S)
    mbr = re.search(r"<member>(.*?)</member>", xml, re.S)
    return (html.unescape(dim.group(1)) if dim else None), (html.unescape(mbr.group(1)) if mbr else None)


def _members_answer(xml):
    """EnumMembersForDimForCube: the small synthetic dimensions above; any other dimension answers the sample Entity fixture."""
    members = FIXTURE_DIM_MEMBERS.get(_dim_and_member(xml)[0])
    if members is None:
        return "EnumMembersForDimForCube"
    return _xml_bytes("res_EnumMembersForDimForCube", mbrs=[m[0] for m in members], gens=[m[1] for m in members],
                      alss=[m[2] for m in members])


def _member_info_answer(xml):
    dim, member = _dim_and_member(xml)
    return FIXTURE_MEMBER_INFO.get((dim, member), "GetMemberInformation")


def _aliases_answer(xml):
    names = html.unescape(re.search(r"<mbrs>(.*?)</mbrs>", xml, re.S).group(1)).split("|")
    return _xml_bytes("res_EnumAliases", alss=[FIXTURE_ENGLISH_ALIAS.get(n, "") for n in names])


ONE_FORM = (b'<?xml version="1.0" standalone="yes"?><res_ListDocuments>'
            b'<forms><names enc="1">Revenue Input</names><types enc="1">8</types>'
            b'<planTypes enc="1">Plan1</planTypes><descriptions enc="1">x</descriptions></forms></res_ListDocuments>')


def fixture_answers():
    """FakeSV `answers` for a whole build on the fixtures: small synthetic dimensions, per-member property fixtures,
    English aliases for 1110 only, and one form in the root folder (the sample ListDocuments would loop)."""
    return {"EnumMembersForDimForCube": _members_answer, "GetMemberInformation": _member_info_answer,
            "EnumAliases": _aliases_answer, "ListDocuments": ONE_FORM}


def make_store(tmp, build=True):
    """Open a Store in folder `tmp` (connection "dev", application "Vision"); with build=True it holds one finished build.

    The build runs sem_build.build() against FakeSV(fixture_answers()) with a large budget and no throttle sleep.
    Cubes Plan1 and Plan2, each with the dimensions Account, Period, Year, Scenario, Version, Entity, Product.
    Members: Account 1100, 1110 (alias "1110: Cash"; English alias too), 1210 ("1210: Accounts Receivable", Asset, Balance),
    6110 (expense properties), Margin (alias "Margin", Percentage, Average); Period BegBalance, YearTotal,
    Q1..Q4 and Jan..Dec; Year No Year, FY12, FY13, FY14; Scenario Actual, Forecast, Plan; Version Working, Final; Product No Product;
    Entity TD, 000, 100 ... (sample fixture). Properties are stored for Account, Scenario and Version members (1110 and 1210
    are Balance accounts). Smart list "Method" (fixture). Subvars CurYr=FY13, CurEntity=TD, ... (fixture GetOutline), time model
    with months, Q1..Q4, years FY12..FY14, special BegBalance and no YTD. Rules: the sample repository (rules and rule sets
    of plan type Plan1, e.g. "Allocate Plan Targets", rule set "Financial Statements - Forecast"), attached to form Revenue Input.
    """
    import kstore
    from sem_build import build as run_build
    store = kstore.Store.open("dev", "Vision", base=tmp)
    if build:
        sv = FakeSV(fixture_answers())
        outcome = run_build(sv, store, "Vision", "admin", budget_s=10 ** 9, throttle_per_s=0, sleep=lambda s: None)
        if outcome["status"] != "ok":
            raise RuntimeError("make_store: the fixture build did not finish: %r" % (outcome["say"],))
    return store

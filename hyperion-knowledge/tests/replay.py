"""Replay harness: Smart View and XMLA stand-ins that answer with the REAL captured responses of the Hyperion server.

ReplaySV answers every request from <api>/xml_examples/<Name>.response.xml, else from <api>/python/fixtures/<Name>.xml,
else (no real capture) from tests/fixtures; the last case is recorded in
.fallbacks. It also compares the element names of each request sent with the captured <Name>.request.xml and records the
differences in .shape_diffs (it never fails a request for that). ReplayXmla parses the captured XMLA answers with the real
hyperion_xmla.parse_mddataset. Nothing here touches the network; the capture files are only read.
<api> is the folder above the API clients (hyperion_conn.find_api()). A release ships the clients without the captures:
then HAVE_CAPTURES is False and the replay tests skip (ReplayXmla has no grids, the rule export falls back to tests/fixtures).
"""
import os
import re
import xml.etree.ElementTree as ET

import _paths                                      # noqa: F401  puts the API clients on sys.path
import fakes
import hyperion_xmla

API = os.path.dirname(os.path.dirname(os.path.abspath(hyperion_xmla.__file__)))
EXAMPLES = os.path.join(API, "xml_examples")
PY_FIXTURES = os.path.join(API, "python", "fixtures")
XMLA_FIXTURES = os.path.join(API, "python", "xmla_fixtures")
REAL_HBR = os.path.join(API, "sample_Vision_HBRRepo.xml")
HAVE_CAPTURES = all(os.path.isdir(d) for d in (EXAMPLES, PY_FIXTURES, XMLA_FIXTURES)) and os.path.isfile(REAL_HBR)
NO_CAPTURES = "captured Hyperion answers (api/xml_examples, api/python/fixtures, xmla_fixtures) are not installed"
EMPTY_FOLDER = b'<?xml version="1.0" standalone="yes"?><res_ListDocuments></res_ListDocuments>'
# The capture lists only the root folder ("Forms"). Below it ReplaySV lists ONE form whose name is the one the real
# GetFormMembers/EnumBusinessRulesForForm captures were made for (the answers below are real, the listing is synthetic).
CAPTURED_FORM = "Balance Sheet - Forecast"
FORMS_FOLDER = ('<?xml version="1.0" standalone="yes"?><res_ListDocuments><forms><names enc="1">%s</names><types enc="1">8</types>'
                '<planTypes enc="1">Plan1</planTypes><descriptions enc="1"></descriptions></forms></res_ListDocuments>'
                % CAPTURED_FORM).encode("utf-8")
IGNORED_TAGS = frozenset({"sID", "ODL_ECID"})


def real_response_path(name):
    """Path of the captured answer for request `name` (xml_examples first, then python/fixtures); None when none exists."""
    for path in (os.path.join(EXAMPLES, name + ".response.xml"), os.path.join(PY_FIXTURES, name + ".xml")):
        if os.path.isfile(path):
            return path
    return None


def tag_set(xml_text):
    """The set of element names in `xml_text` without sID/ODL_ECID (comments, values, whitespace and the root are ignored)."""
    root = ET.fromstring(xml_text.strip())
    return frozenset(e.tag for e in root.iter() if e is not root and e.tag not in IGNORED_TAGS)


def captured_request_tags(name):
    """Tag set of the captured request <Name>.request.xml, or None when there is no capture."""
    path = os.path.join(EXAMPLES, name + ".request.xml")
    if not os.path.isfile(path):
        return None
    with open(path, "rb") as f:
        return tag_set(f.read().decode("utf-8"))


class ReplaySV(fakes.FakeSV):
    """FakeSV that serves the real captures. .fallbacks: request names answered from tests/fixtures (no real capture).

    .shape_diffs: {name: (tags only in the sent request, tags only in the captured request)}."""

    def __init__(self, answers=None):
        super().__init__(answers)
        self.fallbacks = set()
        self.shape_diffs = {}

    def _check_shape(self, xml, name):
        want = captured_request_tags(name)
        if want is None:
            return
        got = tag_set(xml)
        if got != want:
            self.shape_diffs[name] = (tuple(sorted(got - want)), tuple(sorted(want - got)))

    def _post(self, xml, name="?"):
        """Answer bytes for request `name`: the real capture, else the synthetic fixture (recorded in .fallbacks)."""
        if name in self.answers:
            return super()._post(xml, name)
        self.sent.append(name)
        self._check_shape(xml, name)
        if name == "ListDocuments" and not re.search(r"<folder>/</folder>", xml):
            self.fallbacks.add("ListDocuments(subfolder)")     # the capture is the root folder only; it lists "Forms" again below
            return FORMS_FOLDER if re.search(r"<folder>/Forms</folder>", xml) else EMPTY_FOLDER
        path = real_response_path(name)
        if path is None:
            self.fallbacks.add(name)
            self.sent.pop()
            return super()._post(xml, name)
        with open(path, "rb") as f:
            return f.read()

    def export_rule_repository(self):
        """The real Calc Manager export captured from the Vision sample (api/sample_Vision_HBRRepo.xml)."""
        self.sent.append("ExportBusinessRuleXML")
        path = REAL_HBR if os.path.isfile(REAL_HBR) else os.path.join(fakes.FIXTURES, "HBRRepo.xml")
        with open(path, "rb") as f:
            return f.read()


class ReplayXmla:
    """XMLA stand-in: mdx() returns the real parse_mddataset() of a captured answer when the statement names its members.

    grids: {file name: parsed result}; default every execute_*.xml that parses as an MDDataSet. .matched counts the real hits."""

    def __init__(self, files=None):
        self.sent = []
        self.matched = 0
        self.grids = {}
        if files is None:
            files = sorted(os.listdir(XMLA_FIXTURES)) if os.path.isdir(XMLA_FIXTURES) else []
        for fname in files:
            if fname.startswith("execute_"):
                try:
                    self.grids[fname] = hyperion_xmla.parse_mddataset(ET.parse(os.path.join(XMLA_FIXTURES, fname)).getroot())
                except hyperion_xmla.XmlaError:
                    continue                                    # the Tabular capture has no MDDataSet

    @staticmethod
    def _members_of(grid):
        """Member names the grid answers: column captions and the code part of row captions."""
        cols = [c for c in grid["rows"][0][1:]]
        rows = [re.split(r":", r[0])[0].strip() for r in grid["rows"][1:]]
        return cols, rows

    @staticmethod
    def _axis_names(stmt, axis):
        """Member names inside the `{...} ON <axis>` set of an MDX statement (empty list when the axis is absent)."""
        m = re.search(r"\{([^}]*)\}\s+ON\s+%s" % axis, stmt, re.I)
        return re.findall(r"\[((?:[^\]]|\]\])*)\]", m.group(1)) if m else []

    def find(self, stmt):
        """The captured result whose column members and row accounts are EXACTLY the ones on the statement's axes, else None."""
        cols_in, rows_in = self._axis_names(stmt, "COLUMNS"), self._axis_names(stmt, "ROWS")
        for grid in self.grids.values():
            cols, rows = self._members_of(grid)
            if cols and rows and sorted(cols) == sorted(cols_in) and sorted(rows) == sorted(rows_in):
                return grid
        return None

    def mdx(self, stmt, catalog):
        """Record the statement; return the matching real result, or {"rows": []} when no capture answers it."""
        self.sent.append(stmt)
        grid = self.find(stmt)
        if grid is None:
            return {"rows": []}
        self.matched += 1
        return grid

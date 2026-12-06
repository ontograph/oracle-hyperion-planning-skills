"""Build tests/fixtures/ from the captured Smart View answers and the Rule repository sample.

Idempotent: running it again rewrites the same bytes. Run once: python3.13 tests/make_fixtures.py (prints OK).
The API folder comes from hyperion_conn.find_api() (HYPERION_API_PY, else api/python next to the skills folder, see
contracts.md section 0). The captured answers are not part of a release: then HAVE_CAPTURES is False and main() says so.
"""
import os
import re
import sys
from xml.sax.saxutils import escape

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURES = os.path.join(HERE, "fixtures")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), os.pardir,
                                "hyperion-connections", "scripts"))
import hyperion_conn  # noqa: E402

API = hyperion_conn.find_api()
EXAMPLES = os.path.join(os.path.dirname(API), "xml_examples")
REPO_SAMPLE = os.path.join(os.path.dirname(API), "sample_Vision_HBRRepo.xml")
HAVE_CAPTURES = os.path.isfile(os.path.join(API, "fixtures", "EnumDims.xml")) and os.path.isfile(REPO_SAMPLE)
NO_CAPTURES = "captured Hyperion answers (api/python/fixtures, api/sample_Vision_HBRRepo.xml) are not installed"

# (captured file in api/python/fixtures without .xml, fixture name used by the fakes)
CAPTURED = [
    ("EnumDims", "EnumDims"),
    ("EnumAliasTables", "EnumAliasTables"),
    ("EnumAliases", "EnumAliases"),
    ("EnumMembersForDimForCube", "EnumMembersForDimForCube"),
    ("GetMemberInformation", "GetMemberInformation"),
    ("GetEnumerations", "GetEnumerations"),
    ("GetOutline", "GetOutline"),
    ("EnumJobs", "EnumJobs"),
    ("GetJobDetails__2", "GetJobDetails"),
    ("EnumBusinessRulesForForm", "EnumBusinessRulesForForm"),
    ("EnumBusinessRules", "EnumBusinessRules"),
    ("ListDocuments", "ListDocuments"),
]

# Requests whose answers were only captured as requests: use a captured response when one exists, else the synthetic body.
# Values are the inner XML of the answer; the root element is res_<name>.
SYNTHETIC_ANSWERS = {
    "ListServers": "<srvs>srv</srvs>",
    "ListApplications": "<apps>Vision|cld_hr</apps>",
    "ListCubes": "<cubes>Plan1|Plan2</cubes>",
    "ConnectToProvider": "<sID>synthetic</sID><provider>synthetic</provider><ver>11.1.2.4</ver><build>0</build>"
                         "<providerXMLVersion>0</providerXMLVersion><intver>0</intver><clientExtVersion></clientExtVersion>"
                         "<inst>synthetic</inst><lng>en_US</lng>",
    "OpenApplication": "",
    "OpenCube": "",
    "Logout": "",
}

# Replacement for the ~95 KB binary <outline> payload of GetOutline (letter-encoded, even length).
OUTLINE_STUB = "abcdefgh"

# Synthetic member-info answers: fixture name -> (name, dimension, properties in answer order).
MEMBER_INFO = {
    "GetMemberInformation.flow.synthetic": ("4110", "Account", [
        ("PlanningAccountType", "Revenue"), ("SkipValue", "none"), ("TimeBalance", "Flow"),
        ("VarianceReporting", "NonExpense")]),
    "GetMemberInformation.expense.synthetic": ("6110", "Account", [
        ("PlanningAccountType", "Expense"), ("SkipValue", "none"), ("TimeBalance", "Flow"),
        ("VarianceReporting", "Expense")]),
    "GetMemberInformation.percent.synthetic": ("9100", "Account", [
        ("DataType", "Percentage"), ("TimeBalance", "Average")]),
    "GetMemberInformation.receivable.synthetic": ("1210", "Account", [
        ("PlanningAccountType", "Asset"), ("SkipValue", "none"), ("TimeBalance", "Balance"),
        ("VarianceReporting", "NonExpense")]),
    "GetMemberInformation.margin.synthetic": ("Margin", "Account", [
        ("DataType", "Percentage"), ("TimeBalance", "Average")]),
    "GetMemberInformation.smartlist.synthetic": ("9200", "Account", [
        ("DataType", "Smart List"), ("SmartList", "Method")]),
    "GetMemberInformation.scenario.synthetic": ("Forecast", "Scenario", [
        ("StartYear", "FY13"), ("EndYear", "FY14"), ("StartPeriod", "Jan"), ("EndPeriod", "Dec")]),
    "GetMemberInformation.version.synthetic": ("Working", "Version", [
        ("VersionType", "Bottom Up")]),
    "GetMemberInformation.version2.synthetic": ("Final", "Version", [
        ("VersionType", "Target")]),
}


def _read(path):
    """Bytes of a file."""
    with open(path, "rb") as f:
        return f.read()


def _write(path, data):
    """Write bytes, replacing the file."""
    with open(path, "wb") as f:
        f.write(data)


def _answer_doc(root, body):
    """A Smart View answer document: XML declaration, <root>body</root>, UTF-8."""
    return ('<?xml version="1.0" standalone="yes"?>\n\n<%s>%s</%s>\n' % (root, body, root)).encode("utf-8")


def _member_info_doc(name, dim, props):
    """Member-info answer in the shape of the captured GetMemberInformation.xml."""
    pairs = [("Name", name), ("Dimension", dim)] + list(props)
    body = "\n".join('<property name="%s">%s</property>' % (k, escape(v)) for k, v in pairs)
    return _answer_doc("res_GetMemberInformation", body)


def _outline_stub(data):
    """GetOutline with every element kept except the content of <outline>, which becomes OUTLINE_STUB."""
    text = data.decode("utf-8")
    text = re.sub(r"<outline>.*?</outline>", "<outline>%s</outline>" % OUTLINE_STUB, text, count=1, flags=re.S)
    return text.encode("utf-8")


TRANSFORMS = {"GetOutline": _outline_stub}


def _captured_answer(src):
    """Path of a captured answer for a request name (api/python/fixtures first, then xml_examples), or None."""
    for path in (os.path.join(API, "fixtures", src + ".xml"), os.path.join(EXAMPLES, src + ".response.xml")):
        if os.path.isfile(path):
            return path
    return None


def _copy_captured(out_dir, written):
    """Copy the captured answers listed in CAPTURED, applying TRANSFORMS."""
    for src, name in CAPTURED:
        data = _read(os.path.join(API, "fixtures", src + ".xml"))
        data = TRANSFORMS.get(name, lambda d: d)(data)
        _write(os.path.join(out_dir, name + ".xml"), data)
        written.append(name + ".xml")


def _write_optional(out_dir, written):
    """Captured answer when one exists, else a synthetic answer file named <name>.synthetic.xml."""
    for name, body in sorted(SYNTHETIC_ANSWERS.items()):
        captured = _captured_answer(name)
        if captured:
            _write(os.path.join(out_dir, name + ".xml"), _read(captured))
            written.append(name + ".xml")
        else:
            _write(os.path.join(out_dir, name + ".synthetic.xml"), _answer_doc("res_" + name, body))
            written.append(name + ".synthetic.xml")


def _write_member_info(out_dir, written):
    """Synthetic member-info answers (see MEMBER_INFO)."""
    for base, (name, dim, props) in sorted(MEMBER_INFO.items()):
        _write(os.path.join(out_dir, base + ".xml"), _member_info_doc(name, dim, props))
        written.append(base + ".xml")


def build(out_dir=FIXTURES):
    """Write every fixture into out_dir (created if missing). Returns the file names written, in order."""
    os.makedirs(out_dir, exist_ok=True)
    written = []
    _copy_captured(out_dir, written)
    _write_optional(out_dir, written)
    _write_member_info(out_dir, written)
    _write(os.path.join(out_dir, "HBRRepo.xml"), _read(REPO_SAMPLE))
    written.append("HBRRepo.xml")
    return written


def main():
    """Build tests/fixtures/ and report."""
    if not HAVE_CAPTURES:
        print("captured answers not found under %s: the checked-in tests/fixtures are kept" % API)
        print("OK")
        return
    names = build()
    print("wrote %d fixture files to %s" % (len(names), FIXTURES))
    print("OK")


if __name__ == "__main__":
    main()

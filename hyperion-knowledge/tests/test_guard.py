"""R1-00: the read-only allow-list (architect). Run: python3.13 tests/test_guard.py"""
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
sys.path.insert(0, HERE)

import forms_text  # noqa: E402
import kstore  # noqa: E402
import replay  # noqa: E402
import sem_build as B  # noqa: E402
from hyperion_sv import SmartViewError  # noqa: E402

CELL_DATA_REQUESTS = ("GetCompositeForm", "GetFormSlice", "GetFormGridNoData")


class Probe(B.GuardedSmartView):
    def __init__(self):
        super().__init__(url="http://offline.invalid/SmartView", password="offline", server="srv")
        self.sent = []

    def _post(self, xml, name="?"):
        self.sent.append(name)
        return b"<res_x></res_x>"


class GuardTests(unittest.TestCase):
    def test_lists_are_disjoint(self):
        self.assertFalse(B.ALLOWED & B.REFUSED)
        self.assertIn("LaunchBusinessRule", B.REFUSED)
        self.assertIn("GetFormSlice", B.REFUSED)

    def test_allowed_request_is_sent(self):
        p = Probe()
        p.request("EnumDims", "<cube>Plan1</cube>")
        self.assertEqual(p.sent, ["EnumDims"])

    def test_refused_and_unknown_requests_never_leave(self):
        p = Probe()
        for name in ("LaunchBusinessRule", "GetFormSlice", "SaveGrid", "SomethingNew"):
            with self.assertRaises(SmartViewError):
                p.request(name)
        self.assertEqual(p.sent, [])

    def test_cell_data_requests_are_refused(self):
        p = Probe()
        for name in CELL_DATA_REQUESTS:
            self.assertIn(name, B.REFUSED)
            self.assertNotIn(name, B.ALLOWED)
            with self.assertRaises(SmartViewError):
                p.request(name, "<name>Dash</name>")
        self.assertEqual(p.sent, [])


def _listing(xml):
    """ListDocuments for the replay: the root lists folder Forms; Forms lists the captured form and a composite form."""
    if "<folder>/</folder>" in xml:
        return (b'<?xml version="1.0" standalone="yes"?><res_ListDocuments><folders><names enc="1">Forms</names></folders>'
                b'</res_ListDocuments>')
    if "<folder>/Forms</folder>" in xml:
        return ('<?xml version="1.0" standalone="yes"?><res_ListDocuments><forms><names enc="1">%s|Dash</names>'
                '<types enc="1">8|16</types><planTypes enc="1">Plan1|</planTypes><descriptions enc="1">|</descriptions>'
                '</forms></res_ListDocuments>' % replay.CAPTURED_FORM).encode("utf-8")
    return b'<?xml version="1.0" standalone="yes"?><res_ListDocuments></res_ListDocuments>'


class ReplayBuildSendsNoDataRequest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for var in ("HYPERION_CONN_DIR", "HYPERION_KNOWLEDGE_DIR", "HYPERION_CONVENTIONS_DIR"):
            old = os.environ.get(var)
            os.environ[var] = os.path.join(self.tmp.name, var)
            self.addCleanup(lambda v=var, o=old: os.environ.pop(v, None) if o is None else os.environ.__setitem__(v, o))

    def test_full_replay_build_never_sends_a_cell_data_request(self):
        sv = replay.ReplaySV({"ListDocuments": _listing})
        store = kstore.Store.open("dev", "Vision", base=os.path.join(self.tmp.name, "k"))
        self.addCleanup(store.close)
        out = B.build(sv, store, "Vision", "admin", budget_s=10 ** 9, throttle_per_s=0, sleep=lambda s: None)
        self.assertEqual(out["status"], "ok", out["say"])
        for name in CELL_DATA_REQUESTS:
            self.assertNotIn(name, sv.sent)
        self.assertIn("GetFormMembers", sv.sent)
        self.assertEqual((store.form("Dash")["composite"], store.form_parts("Dash")), (1, []))
        self.assertFalse([w for w in out["data"]["warnings"] if "not-allowed" in w], out["data"]["warnings"])
        self.assertIn("parts not read", " ".join(forms_text.describe_form("Dash", store)["say"]))


if __name__ == "__main__":
    unittest.main()

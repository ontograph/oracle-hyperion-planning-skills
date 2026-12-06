"""Collectors of dimensions and members (sem_build.py). Offline: FakeSV only. Run: python3.13 tests/test_collect_members.py"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
sys.path.insert(0, HERE)

import sem_build as B  # noqa: E402
from fakes import FakeSV  # noqa: E402

ACCOUNT_ANSWER = (b'<?xml version="1.0" standalone="yes"?><res_EnumMembersForDimForCube>'
                  b'<mbrs enc="1">Account|1110|Total Cash|1120</mbrs>'
                  b'<gens enc="1">0|1|1|2</gens>'
                  b'<alss enc="1">Account|1110: Cash|Total Cash|1120: Bank</alss></res_EnumMembersForDimForCube>')


def vocab_of(rows, member):
    """(kind, text) pairs of one member's vocab rows, in order."""
    return [(r["kind"], r["text"]) for r in rows if r["member"] == member]


class DimsTests(unittest.TestCase):
    def test_dims_from_enum_dims(self):
        dims = {d["dim"]: d["type"] for d in B.collect_dims(FakeSV(), "Plan1")["dims"]}
        self.assertEqual(dims["Account"], "Accounts")
        self.assertEqual(dims["Entity"], "Entity")
        self.assertEqual(dims["Product"], "None")
        self.assertEqual(len(dims), 7)

    def test_dim_rows_carry_the_cube(self):
        rows = B.collect_dims(FakeSV(), "Plan1")["dims"]
        self.assertTrue(all(r["cube"] == "Plan1" and set(r) == {"cube", "dim", "type"} for r in rows))


class MemberTests(unittest.TestCase):
    def test_member_count_and_order_from_fixture(self):
        out = B.collect_members(FakeSV(), "Plan1", "Entity")
        names = [m["name"] for m in out["members"]]
        self.assertEqual(names[:3], ["Entity", "Total Entity", "TD"])
        self.assertEqual([m["ord"] for m in out["members"]], list(range(len(names))))

    def test_parent_comes_from_generation_stack(self):
        members = {m["name"]: m for m in B.collect_members(FakeSV(), "Plan1", "Entity")["members"]}
        self.assertIsNone(members["Entity"]["parent"])
        self.assertEqual(members["Total Entity"]["parent"], "Entity")
        self.assertEqual(members["TD"]["parent"], "Total Entity")
        self.assertEqual(members["000"]["parent"], "TD")
        self.assertEqual(members["000"]["generation"], 3)

    def test_member_rows_have_table_columns_only(self):
        row = B.collect_members(FakeSV(), "Plan1", "Entity")["members"][0]
        self.assertEqual(set(row), {"cube", "dim", "name", "generation", "parent", "ord"})

    def test_code_label_alias_split_into_vocab(self):
        out = B.collect_members(FakeSV(answers={"EnumMembersForDimForCube": ACCOUNT_ANSWER}), "Plan1", "Account")
        self.assertEqual(vocab_of(out["vocab"], "1110"), [
            ("name", "1110"), ("code", "1110"), ("alias:Default", "1110: Cash"), ("label:Default", "Cash")])

    def test_alias_without_code_gives_no_code_or_label(self):
        out = B.collect_members(FakeSV(answers={"EnumMembersForDimForCube": ACCOUNT_ANSWER}), "Plan1", "Account")
        self.assertEqual(vocab_of(out["vocab"], "Total Cash"), [("name", "Total Cash"), ("alias:Default", "Total Cash")])

    def test_vocab_norm_is_normalized_text(self):
        out = B.collect_members(FakeSV(answers={"EnumMembersForDimForCube": ACCOUNT_ANSWER}), "Plan1", "Account")
        cash = [r for r in out["vocab"] if r["member"] == "1110" and r["kind"] == "label:Default"][0]
        self.assertEqual(cash["norm"], "cash")

    def test_excluded_dimension_is_not_requested(self):
        sv = FakeSV()
        out = B.collect_members(sv, "Plan1", "Entity", exclude_dims=("Entity",))
        self.assertEqual(out, {"members": [], "vocab": []})
        self.assertEqual(sv.sent, [])

    def test_only_allowed_requests_are_sent(self):
        sv = FakeSV()
        B.collect_members(sv, "Plan1", "Entity")
        self.assertEqual(sv.sent, ["EnumMembersForDimForCube"])
        self.assertTrue(set(sv.sent) <= B.ALLOWED)


if __name__ == "__main__":
    unittest.main()

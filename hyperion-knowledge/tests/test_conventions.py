"""R1-05: conventions file: load, env override, validate, propose, save, confirm, folder choice."""
import copy
import datetime
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))

import conventions
import kstore

ENV_KEYS = ("HYPERION_KNOWLEDGE_DIR", "HYPERION_CONN_DIR", "HYPERION_CONVENTIONS_DIR")
SCENARIO = ("Forecast", "Plan", "Actual")
VERSION = ("Working", "Final", "Best Case")
YEAR = ("FY12", "FY13")
SUBVARS = (("CurYr", "FY13"), ("CurMonth", "Jul"))


def fill(store, scenario=SCENARIO, version=VERSION, year=YEAR, subvars=SUBVARS):
    """Build one finished snapshot with dimensions Scenario, Version, Year and Account in cube Plan1."""
    dims = [{"cube": "Plan1", "dim": "Scenario", "type": "Scenario"},
            {"cube": "Plan1", "dim": "Version", "type": "Version"},
            {"cube": "Plan1", "dim": "Year", "type": "Year"},
            {"cube": "Plan1", "dim": "Account", "type": "Accounts"}]
    members = []
    for dim, names in (("Scenario", scenario), ("Version", version), ("Year", year), ("Account", ("4110", "Revenue"))):
        for ord_, name in enumerate(names):
            members.append({"cube": "Plan1", "dim": dim, "name": name, "generation": 1, "parent": None, "ord": ord_})
    subs = [{"cube": "Plan1", "name": name, "value": value} for name, value in subvars]
    build_id = store.begin_build("admin")
    store.commit_chunk(build_id, {"stage": "done", "cursor": {}},
                       {"dims": dims, "members": members, "subvars": subs})
    store.finish_build(build_id, {}, {}, [])


def proposed(member, evidence="x"):
    """A proposed default entry."""
    return {"member": member, "status": "proposed", "evidence": evidence}


def confirmed(member, by="Anna", on="2026-01-01"):
    """A confirmed default entry."""
    return {"member": member, "status": "confirmed", "confirmed_by": by, "confirmed_on": on, "evidence": "x"}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = dict((k, os.environ.get(k)) for k in ENV_KEYS)
        root = self.tmp.name
        os.environ["HYPERION_KNOWLEDGE_DIR"] = os.path.join(root, "k")
        os.environ["HYPERION_CONN_DIR"] = os.path.join(root, "c")
        os.environ["HYPERION_CONVENTIONS_DIR"] = os.path.join(root, "conv")
        self.store = kstore.Store.open("dev", "Vision")

    def tearDown(self):
        self.store.close()
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    def conv_with(self, **sections):
        """A conventions dict for Vision with the given sections."""
        conv = {"app": "Vision", "glossary": {}, "defaults": {}, "time_words": {}, "exclude_dims": [],
                "number_format": {}}
        conv.update(sections)
        return conv


class ConventionsDirTest(Base):
    def test_env_override_is_used(self):
        want = os.path.join(self.tmp.name, "conv")
        self.assertEqual(os.path.normpath(conventions.conventions_dir()), os.path.normpath(want))

    def test_without_env_ends_in_conventions(self):
        del os.environ["HYPERION_CONVENTIONS_DIR"]
        folder = conventions.conventions_dir()
        self.assertEqual(os.path.basename(folder), "conventions")


class LoadTest(Base):
    def test_missing_file_gives_empty_sections(self):
        self.assertEqual(conventions.load("Vision"),
                         {"app": "Vision", "glossary": {}, "defaults": {}, "time_words": {},
                          "exclude_dims": [], "number_format": {}})

    def test_env_override_merges_per_key_and_replaces_exclude_dims(self):
        base = self.conv_with(
            glossary={"revenue": {"members": [{"dim": "Account", "member": "4110"}], "status": "proposed"},
                      "margin": {"members": [{"dim": "Account", "member": "4200"}], "status": "proposed"}},
            defaults={"Scenario": proposed("Forecast"), "Version": proposed("Working")},
            exclude_dims=["Employee"],
            number_format={"currency": 2, "percent": 1},
            env={"prod": {"defaults": {"Version": confirmed("Final")},
                          "glossary": {"margin": {"members": [{"dim": "Account", "member": "4300"}],
                                                  "status": "proposed"}},
                          "number_format": {"percent": 0},
                          "exclude_dims": ["Entity"]},
                 "test": {"defaults": {"Scenario": proposed("Plan")}}})
        conventions.save("Vision", base)

        out = conventions.load("Vision", "prod")
        self.assertNotIn("env", out)
        self.assertEqual(out["defaults"]["Version"]["member"], "Final")
        self.assertEqual(out["defaults"]["Scenario"]["member"], "Forecast")
        self.assertEqual(out["glossary"]["revenue"]["status"], "proposed")
        self.assertEqual(out["glossary"]["revenue"]["members"], [{"dim": "Account", "member": "4110"}])
        self.assertEqual(out["glossary"]["margin"]["members"][0]["member"], "4300")
        self.assertEqual(out["number_format"], {"currency": 2, "percent": 0})
        self.assertEqual(out["exclude_dims"], ["Entity"])

    def test_env_without_exclude_dims_keeps_base(self):
        conventions.save("Vision", self.conv_with(exclude_dims=["Employee"],
                                                  env={"test": {"defaults": {"Scenario": proposed("Plan")}}}))
        out = conventions.load("Vision", "test")
        self.assertEqual(out["exclude_dims"], ["Employee"])
        self.assertEqual(out["defaults"]["Scenario"]["member"], "Plan")

    def test_no_env_argument_keeps_base_and_drops_env_key(self):
        conventions.save("Vision", self.conv_with(defaults={"Version": proposed("Working")},
                                                  env={"prod": {"defaults": {"Version": proposed("Final")}}}))
        out = conventions.load("Vision")
        self.assertNotIn("env", out)
        self.assertEqual(out["defaults"]["Version"]["member"], "Working")


class IsConfirmedTest(unittest.TestCase):
    def test_truth_table(self):
        cases = [
            ({"status": "confirmed", "confirmed_by": "Anna", "confirmed_on": "2026-01-01"}, True),
            ({"status": "proposed", "confirmed_by": "Anna", "confirmed_on": "2026-01-01"}, False),
            ({"status": "confirmed", "confirmed_on": "2026-01-01"}, False),
            ({"status": "confirmed", "confirmed_by": "", "confirmed_on": "2026-01-01"}, False),
            ({"status": "confirmed", "confirmed_by": "   ", "confirmed_on": "2026-01-01"}, False),
            ({"status": "confirmed", "confirmed_by": "Anna"}, False),
            ({"status": "confirmed", "confirmed_by": "Anna", "confirmed_on": ""}, False),
            ({"confirmed_by": "Anna", "confirmed_on": "2026-01-01"}, False),
            (None, False),
            ("confirmed", False),
        ]
        for entry, want in cases:
            with self.subTest(entry=entry):
                self.assertIs(conventions.is_confirmed(entry), want)


class ValidateTest(Base):
    def test_no_snapshot(self):
        self.assertEqual(conventions.validate(self.conv_with(), self.store), ["no snapshot"])

    def test_valid_conventions_have_no_problems(self):
        fill(self.store)
        conv = self.conv_with(glossary={"revenue": {"members": [{"dim": "Account", "member": "4110"}],
                                                    "status": "proposed"}},
                              defaults={"Version": proposed("working")},
                              time_words={"this year": {"subvar": "CurYr", "status": "proposed"}})
        self.assertEqual(conventions.validate(conv, self.store), [])

    def test_unknown_glossary_member_is_named(self):
        fill(self.store)
        conv = self.conv_with(glossary={"revenue": {"members": [{"dim": "Account", "member": "9999"}],
                                                    "status": "proposed"}})
        problems = conventions.validate(conv, self.store)
        self.assertEqual(len(problems), 1)
        self.assertIn("glossary", problems[0])
        self.assertIn("revenue", problems[0])
        self.assertIn("9999", problems[0])

    def test_unknown_default_member_is_named(self):
        fill(self.store)
        problems = conventions.validate(self.conv_with(defaults={"Version": proposed("Nope")}), self.store)
        self.assertEqual(len(problems), 1)
        self.assertIn("defaults", problems[0])
        self.assertIn("Version", problems[0])
        self.assertIn("Nope", problems[0])

    def test_confirmed_without_by_or_on_is_reported(self):
        fill(self.store)
        conv = self.conv_with(glossary={"revenue": {"status": "confirmed", "confirmed_on": "2026-01-01",
                                                    "members": [{"dim": "Account", "member": "4110"}]}},
                              time_words={"this year": {"subvar": "CurYr", "status": "confirmed"}})
        problems = conventions.validate(conv, self.store)
        self.assertEqual(len(problems), 3, problems)
        self.assertIn("glossary.revenue: confirmed but no confirmed_by", problems)
        self.assertIn("time_words.this year: confirmed but no confirmed_by", problems)
        self.assertIn("time_words.this year: confirmed but no confirmed_on", problems)

    def test_unknown_subvar_is_named(self):
        fill(self.store)
        problems = conventions.validate(
            self.conv_with(time_words={"this year": {"subvar": "NoSuch", "status": "proposed"}}), self.store)
        self.assertEqual(len(problems), 1)
        self.assertIn("this year", problems[0])
        self.assertIn("NoSuch", problems[0])

    def test_member_check_is_case_insensitive(self):
        fill(self.store)
        conv = self.conv_with(defaults={"Scenario": proposed("FORECAST")})
        self.assertEqual(conventions.validate(conv, self.store), [])


class ProposeTest(Base):
    def test_proposes_defaults_and_time_words(self):
        fill(self.store)
        conv = self.conv_with()
        out = conventions.propose(self.store, conv)
        self.assertEqual(out["defaults"]["Scenario"]["member"], "Forecast")
        self.assertEqual(out["defaults"]["Version"]["member"], "Working")
        self.assertEqual(out["defaults"]["Year"]["member"], "FY13")
        self.assertEqual(out["time_words"]["this year"]["subvar"], "CurYr")
        self.assertEqual(out["time_words"]["this month"]["subvar"], "CurMonth")
        for entry in list(out["defaults"].values()) + list(out["time_words"].values()):
            self.assertEqual(entry["status"], "proposed")
            self.assertTrue(entry["evidence"])

    def test_scenario_falls_back_to_plan(self):
        fill(self.store, scenario=("Plan", "Actual"))
        out = conventions.propose(self.store, self.conv_with())
        self.assertEqual(out["defaults"]["Scenario"]["member"], "Plan")

    def test_year_needs_curyr_to_be_a_year_member(self):
        fill(self.store, subvars=(("CurYr", "FY99"),))
        out = conventions.propose(self.store, self.conv_with())
        self.assertNotIn("Year", out["defaults"])

    def test_existing_confirmed_entry_is_not_overwritten(self):
        fill(self.store)
        conv = self.conv_with(defaults={"Version": confirmed("Final")},
                              time_words={"this year": {"subvar": "CurYr", "status": "confirmed",
                                                        "confirmed_by": "Anna", "confirmed_on": "2026-01-01"}})
        out = conventions.propose(self.store, conv)
        self.assertEqual(out["defaults"]["Version"], confirmed("Final"))
        self.assertEqual(out["time_words"]["this year"]["status"], "confirmed")

    def test_never_emits_confirmed_and_leaves_input_alone(self):
        fill(self.store)
        conv = self.conv_with()
        before = copy.deepcopy(conv)
        out = conventions.propose(self.store, conv)
        self.assertEqual(conv, before)
        statuses = [e.get("status") for sec in ("defaults", "time_words") for e in out[sec].values()]
        self.assertTrue(statuses)
        self.assertNotIn("confirmed", statuses)


class SaveLoadTest(Base):
    def test_round_trip_keeps_non_ascii_text(self):
        conv = self.conv_with(glossary={"выручка": {"members": [{"dim": "Account", "member": "Выручка, тыс. руб."}],
                                                    "status": "proposed", "evidence": "«выручка» из формы"}})
        conventions.save("Vision", conv)
        path = os.path.join(os.environ["HYPERION_CONVENTIONS_DIR"], "Vision.json")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("выручка", text)
        self.assertEqual(conventions.load("Vision")["glossary"], conv["glossary"])

    def test_save_creates_folder_and_sanitizes_app(self):
        conventions.save("Vision/Prod", self.conv_with())
        self.assertTrue(os.path.exists(os.path.join(os.environ["HYPERION_CONVENTIONS_DIR"], "Vision_Prod.json")))


class ConfirmTest(Base):
    def setUp(self):
        super().setUp()
        conventions.save("Vision", self.conv_with(glossary={"revenue": proposed("4110")},
                                                  env={"prod": {"exclude_dims": ["Entity"]}}))

    def test_empty_by_is_rejected(self):
        for by in ("", "   ", None):
            with self.subTest(by=by):
                with self.assertRaises(ValueError):
                    conventions.confirm("Vision", "glossary", "revenue", by, today="2026-12-06")

    def test_confirm_sets_three_fields(self):
        conv = conventions.confirm("Vision", "glossary", "revenue", "Anna", today="2026-12-06")
        entry = conv["glossary"]["revenue"]
        self.assertEqual(entry["status"], "confirmed")
        self.assertEqual(entry["confirmed_by"], "Anna")
        self.assertEqual(entry["confirmed_on"], "2026-12-06")
        self.assertTrue(conventions.is_confirmed(conventions.load("Vision")["glossary"]["revenue"]))

    def test_confirm_defaults_to_today(self):
        conv = conventions.confirm("Vision", "glossary", "revenue", "Anna")
        self.assertEqual(conv["glossary"]["revenue"]["confirmed_on"], datetime.date.today().isoformat())

    def test_confirm_keeps_env_block(self):
        conventions.confirm("Vision", "glossary", "revenue", "Anna", today="2026-12-06")
        path = os.path.join(os.environ["HYPERION_CONVENTIONS_DIR"], "Vision.json")
        with open(path, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["env"], {"prod": {"exclude_dims": ["Entity"]}})

    def test_unknown_key_or_section_raises_key_error(self):
        with self.assertRaises(KeyError):
            conventions.confirm("Vision", "glossary", "nope", "Anna", today="2026-12-06")
        with self.assertRaises(KeyError):
            conventions.confirm("Vision", "nosection", "revenue", "Anna", today="2026-12-06")


    def test_only_entry_sections_can_be_confirmed(self):
        before = conventions.load("Vision")
        for section, key in (("env", "prod"), ("exclude_dims", "Entity"), ("number_format", "currency"), ("app", "x")):
            with self.subTest(section=section):
                with self.assertRaises(KeyError) as ctx:
                    conventions.confirm("Vision", section, key, "Anna", today="2026-12-06")
                self.assertIn("cannot be confirmed", str(ctx.exception))
        self.assertEqual(conventions.load("Vision"), before)
        self.assertEqual(conventions.ENTRY_SECTIONS, ("glossary", "defaults", "time_words"))


if __name__ == "__main__":
    unittest.main()

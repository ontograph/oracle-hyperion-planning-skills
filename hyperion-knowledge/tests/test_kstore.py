"""R1-03/R1-04: snapshot store, schema 3 robustness, staleness, forms."""
import datetime
import os
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))

import kstore


def count(store, table, build=None):
    sql = "SELECT COUNT(*) FROM %s" % table
    if build is not None:
        sql += " WHERE build=%d" % build
    return store.conn.execute(sql).fetchone()[0]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = dict((k, os.environ.get(k)) for k in ("HYPERION_KNOWLEDGE_DIR", "HYPERION_CONN_DIR"))
        os.environ["HYPERION_KNOWLEDGE_DIR"] = os.path.join(self.tmp.name, "k")
        os.environ["HYPERION_CONN_DIR"] = os.path.join(self.tmp.name, "c")
        self.store = kstore.Store.open("dev", "Vision")

    def tearDown(self):
        try:
            self.store.close()
        except Exception:
            pass
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    def build(self, rows=None, finish=True):
        bid = self.store.begin_build("user")
        self.store.commit_chunk(bid, {"stage": "x", "cursor": {"n": 1}},
                                rows or {"dims": [{"cube": "Plan1", "dim": "Account", "type": "Accounts"}]})
        if finish:
            self.store.finish_build(bid, {"rule_hash": "h"}, {"dims": 1}, [])
        return bid


class OpenTests(Base):
    def test_open_creates_files_and_meta(self):
        path = kstore.db_path("dev", "Vision")
        self.assertTrue(os.path.isfile(path))
        meta = dict(tuple(r) for r in self.store.conn.execute("SELECT key, value FROM meta"))
        self.assertEqual(meta, {"schema_version": "3", "connection": "dev", "app": "Vision"})
        self.assertTrue(self.store.schema_ok())

    @unittest.skipIf(os.name == "nt", "POSIX modes")
    def test_modes(self):
        self.build(finish=False)
        path = kstore.db_path("dev", "Vision")
        self.assertEqual(os.stat(os.path.dirname(path)).st_mode & 0o777, 0o700)
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        for suffix in ("-wal", "-shm"):
            if os.path.exists(path + suffix):
                self.assertEqual(os.stat(path + suffix).st_mode & 0o777, 0o600)

    def test_names_sanitized(self):
        p = kstore.db_path("a b/c", "x:y", base="B")
        self.assertEqual(p, os.path.join("B", "a_b_c", "x_y.db"))

    def test_windows_base_dir(self):
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": "L"}):
            os.environ.pop("HYPERION_KNOWLEDGE_DIR")
            with mock.patch("os.name", "nt"):
                self.assertEqual(kstore.base_dir(), os.path.join("L", "Hyperion", "knowledge"))

    def test_default_base_dir_uses_conn_dir(self):
        os.environ.pop("HYPERION_KNOWLEDGE_DIR")
        self.assertTrue(kstore.base_dir().endswith("knowledge"))

    def test_schema_mismatch(self):
        self.build()
        self.store.conn.execute("UPDATE meta SET value='99' WHERE key='schema_version'")
        self.store.close()
        s = kstore.Store.open("dev", "Vision")
        self.store = s
        self.assertFalse(s.schema_ok())
        self.assertEqual(s.cubes(), [])
        self.assertEqual(s.dims("Plan1"), [])


class BuildTests(Base):
    def test_atomic_switch(self):
        bid = self.build(finish=False)
        self.assertIsNone(self.store.active_build())
        self.assertEqual(self.store.cubes(), [])
        self.store.finish_build(bid, {"rule_hash": "h"}, {}, ["w"])
        self.assertEqual(self.store.cubes(), ["Plan1"])
        ab = self.store.active_build()
        self.assertEqual(ab["id"], bid)
        self.assertEqual(ab["signals"], {"rule_hash": "h"})
        self.assertEqual(ab["warnings"], ["w"])
        self.assertEqual(ab["status"], "ok")

    def test_crash_and_resume(self):
        bid = self.build(finish=False)
        self.store.close()
        self.store = kstore.Store.open("dev", "Vision")
        got = self.store.resume()
        self.assertEqual(got, (bid, {"stage": "x", "cursor": {"n": 1}}))
        self.assertEqual(count(self.store, "dims", bid), 1)
        self.store.finish_build(bid, {}, {}, [])
        self.assertEqual(self.store.cubes(), ["Plan1"])
        self.assertIsNone(self.store.resume())

    def test_begin_state(self):
        bid = self.store.begin_build("admin")
        self.assertEqual(self.store.resume(), (bid, {"stage": "dims", "cursor": {}}))

    def test_bad_column_rolls_back(self):
        bid = self.build(finish=False)
        with self.assertRaises(Exception):
            self.store.commit_chunk(bid, {"stage": "y"}, {"dims": [{"cube": "C2", "dim": "D", "type": "t"}],
                                                          "members": [{"bogus": 1}]})
        self.assertEqual(count(self.store, "dims", bid), 1)
        self.assertEqual(self.store.resume()[1], {"stage": "x", "cursor": {"n": 1}})

    def test_sql_error_rolls_back(self):
        bid = self.build(finish=False)
        self.store.conn.execute("DROP TABLE members")
        with self.assertRaises(Exception):
            self.store.commit_chunk(bid, {"stage": "z"}, {"dims": [{"cube": "C2"}],
                                                          "members": [{"name": "a"}]})
        self.assertEqual(count(self.store, "dims", bid), 1)
        self.assertEqual(self.store.resume()[1]["stage"], "x")

    def test_unknown_table(self):
        bid = self.store.begin_build("user")
        with self.assertRaises(ValueError):
            self.store.commit_chunk(bid, {}, {"nope": [{"a": 1}]})

    def test_prune_keeps_three(self):
        ids = [self.build() for _ in range(5)]
        self.assertEqual(count(self.store, "dims"), 3)
        self.assertEqual(count(self.store, "dims", ids[0]), 0)
        self.assertEqual(count(self.store, "dims", ids[1]), 0)
        self.assertEqual(count(self.store, "dims", ids[4]), 1)
        self.assertEqual(self.store.active_build()["id"], ids[4])

    def test_failed_removed_after_next_finish(self):
        bad = self.build(finish=False)
        self.store.fail_build(bad, "boom")
        self.assertEqual(count(self.store, "dims", bad), 1)
        self.build()
        self.assertEqual(count(self.store, "dims", bad), 0)
        row = self.store.conn.execute("SELECT status, warnings FROM builds WHERE id=?", (bad,)).fetchone()
        self.assertEqual(row[0], "failed")
        self.assertIn("boom", row[1])
        self.assertIsNone(self.store.resume())

    def test_other_running_build_left_alone(self):
        old = self.build(finish=False)
        new = self.build(finish=False)
        self.store.finish_build(new, {}, {}, [])
        self.assertEqual(count(self.store, "dims", old), 1)
        self.assertEqual(self.store.resume()[0], old)


class ReadTests(Base):
    def test_empty(self):
        s = self.store
        self.assertEqual((s.cubes(), s.dims("c"), s.members("c", "d"), s.vocab(), s.smart_lists(), s.rules()),
                         ([], [], [], [], [], []))
        self.assertEqual((s.props("c", "d", "m"), s.subvars("c"), s.time_model("c"), s.rule_forms("r")),
                         ({}, {}, {}, []))
        self.assertIsNone(s.active_build())

    def test_shapes(self):
        rows = {
            "dims": [{"cube": "Plan1", "dim": "Account", "type": "Accounts"},
                     {"cube": "Plan2", "dim": "Entity", "type": "Entity"}],
            "members": [{"cube": "Plan1", "dim": "Account", "name": "B", "generation": 2, "parent": "A", "ord": 2},
                        {"cube": "Plan1", "dim": "Account", "name": "A", "generation": 1, "parent": None, "ord": 1}],
            "vocab": [{"cube": "Plan1", "dim": "Account", "member": "A", "kind": "name", "text": "A", "norm": "a"},
                      {"cube": "Plan1", "dim": "Account", "member": "A", "kind": "alias:Default", "text": "Sales",
                       "norm": "sales"},
                      {"cube": "Plan2", "dim": "Entity", "member": "E", "kind": "alias:Long", "text": "Sales",
                       "norm": "sales"}],
            "props": [{"cube": "Plan1", "dim": "Account", "member": "A", "json": '{"storage": "Never"}'}],
            "smart_lists": [{"list_id": 1, "name": "YN"}],
            "smart_list_entries": [{"list_name": "YN", "value": 2, "name": "no", "label": "No", "ord": 2},
                                   {"list_name": "YN", "value": 1, "name": "yes", "label": "Yes", "ord": 1}],
            "subvars": [{"cube": "Plan1", "name": "CurYr", "value": "FY13"}],
            "time_model": [{"cube": "Plan1", "json": '{"start": 2013}'}],
            "rules": [{"rule_id": 5, "name": "R", "kind": "rule", "plan_type": "Plan1", "script_hash": "x",
                       "json": '{"extra": 1, "name": "ignored"}'},
                      {"rule_id": 6, "name": "S", "kind": "ruleset", "plan_type": "Plan1", "script_hash": "y",
                       "json": None}],
            "rule_forms": [{"rule_name": "R", "form": "Zed"}, {"rule_name": "R", "form": "Abc"}],
        }
        self.build(rows)
        s = self.store
        self.assertEqual(s.cubes(), ["Plan1", "Plan2"])
        self.assertEqual(s.dims("Plan1"), [{"dim": "Account", "type": "Accounts"}])
        self.assertEqual([m["name"] for m in s.members("Plan1", "Account")], ["A", "B"])
        self.assertEqual(s.members("Plan1", "Account")[0],
                         {"name": "A", "generation": 1, "parent": None, "ord": 1})
        self.assertEqual(len(s.vocab()), 3)
        self.assertEqual(len(s.vocab(norm="sales")), 2)
        self.assertEqual(len(s.vocab(kind_prefix="alias:")), 2)
        self.assertEqual(len(s.vocab(kind_prefix="alias:", cube="Plan2")), 1)
        self.assertEqual(len(s.vocab(dim="Account", norm="sales")), 1)
        self.assertEqual(s.vocab(kind_prefix="name")[0],
                         {"cube": "Plan1", "dim": "Account", "member": "A", "kind": "name", "text": "A",
                          "norm": "a"})
        self.assertEqual(s.props("Plan1", "Account", "A"), {"storage": "Never"})
        self.assertEqual(s.props("Plan1", "Account", "zz"), {})
        sl = s.smart_lists()
        self.assertEqual(sl, [{"list_id": 1, "name": "YN", "entries": [
            {"value": 1, "name": "yes", "label": "Yes"}, {"value": 2, "name": "no", "label": "No"}]}])
        self.assertEqual(s.subvars("Plan1"), {"CurYr": "FY13"})
        self.assertEqual(s.subvars("Plan2"), {})
        self.assertEqual(s.time_model("Plan1"), {"start": 2013})
        rules = s.rules()
        self.assertEqual(rules[0], {"rule_id": 5, "name": "R", "kind": "rule", "plan_type": "Plan1",
                                    "script_hash": "x", "extra": 1})
        self.assertEqual(len(rules), 2)
        self.assertEqual([r["name"] for r in s.rules(kind="ruleset")], ["S"])
        self.assertEqual(s.rule_forms("R"), ["Abc", "Zed"])


class RobustTests(Base):
    """Schema 2: unique rows, indexes, journal mode fallback, connect timeout."""

    def test_commit_chunk_ignores_duplicate_rows(self):
        bid = self.store.begin_build("admin")
        rows = {"members": [{"cube": "C", "dim": "D", "name": "m", "generation": 1, "parent": None, "ord": 0}],
                "vocab": [{"cube": "C", "dim": "D", "member": "m", "kind": "name", "text": "m", "norm": "m"}],
                "props": [{"cube": "C", "dim": "D", "member": "m", "json": "{}"}]}
        self.store.commit_chunk(bid, {"stage": "dims", "cursor": {}}, rows)
        self.store.commit_chunk(bid, {"stage": "dims", "cursor": {}}, rows)
        for table in ("members", "vocab", "props"):
            self.assertEqual(self.store.conn.execute("SELECT COUNT(*) FROM %s" % table).fetchone()[0], 1, table)

    def test_shared_member_under_two_parents_keeps_both_rows(self):
        bid = self.store.begin_build("admin")
        rows = {"members": [{"cube": "C", "dim": "D", "name": "m", "generation": 2, "parent": "P1", "ord": 1},
                            {"cube": "C", "dim": "D", "name": "m", "generation": 2, "parent": "P2", "ord": 5}]}
        self.store.commit_chunk(bid, {"stage": "dims", "cursor": {}}, rows)
        self.store.commit_chunk(bid, {"stage": "dims", "cursor": {}}, rows)
        parents = sorted(r[0] for r in self.store.conn.execute("SELECT parent FROM members WHERE name='m'"))
        self.assertEqual(parents, ["P1", "P2"])

    def test_indexes_exist(self):
        names = {r[0] for r in self.store.conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
        self.assertTrue({"ux_members", "ux_vocab", "ux_props", "ix_vocab_norm", "ix_vocab_member"} <= names)

    def test_live_cache_is_gone(self):
        tables = {r[0] for r in self.store.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertNotIn("live_cache", tables)
        self.assertFalse(hasattr(self.store, "cache_get") or hasattr(self.store, "cache_put"))

    def test_wal_is_used_normally(self):
        self.assertEqual(self.store.conn.execute("PRAGMA journal_mode").fetchone()[0].lower(), "wal")

    def test_journal_mode_falls_back_to_delete_when_wal_is_not_returned(self):
        asked = []

        def fake(conn, mode):
            asked.append(mode)
            return "memory" if mode == "WAL" else mode.lower()
        original = kstore._journal_pragma
        kstore._journal_pragma = fake
        self.addCleanup(setattr, kstore, "_journal_pragma", original)
        conn = sqlite3.connect(os.path.join(self.tmp.name, "x.db"))
        self.addCleanup(conn.close)
        self.assertEqual(kstore._set_journal_mode(conn), "delete")
        self.assertEqual(asked, ["WAL", "DELETE"])

    def test_open_survives_a_database_that_refuses_wal(self):
        original = kstore._journal_pragma
        kstore._journal_pragma = lambda conn, mode: "delete"
        self.addCleanup(setattr, kstore, "_journal_pragma", original)
        store = kstore.Store.open("dev", "NoWal", base=os.path.join(self.tmp.name, "k2"))
        self.addCleanup(store.close)
        self.assertTrue(store.schema_ok())

    def test_old_schema_file_with_duplicates_still_opens(self):
        path = os.path.join(self.tmp.name, "old.db")
        conn = sqlite3.connect(path)
        conn.execute("CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT)")
        conn.execute("INSERT INTO meta VALUES ('schema_version', '1')")
        conn.execute("CREATE TABLE props(build INTEGER, cube, dim, member, json)")
        conn.executemany("INSERT INTO props VALUES (1, 'C', 'D', 'm', '{}')", [()] * 2)
        conn.commit()
        conn.close()
        folder = os.path.join(self.tmp.name, "k3", "dev")
        os.makedirs(folder)
        os.replace(path, os.path.join(folder, "Vision.db"))
        store = kstore.Store.open("dev", "Vision", base=os.path.join(self.tmp.name, "k3"))
        self.addCleanup(store.close)
        self.assertFalse(store.schema_ok())


class StalenessTests(unittest.TestCase):
    NOW = datetime.datetime(2026, 12, 6, 12, 0, 0)

    def bd(self, **kw):
        b = {"finished": "2026-12-05T10:00:00",
             "signals": {"outline_stamp": {"P": "o1"}, "schema_stamp": {"P": "s1"}, "rule_hash": "h1"}}
        b.update(kw)
        return b

    def sig(self, **kw):
        s = {"outline_stamp": {"P": "o1"}, "schema_stamp": {"P": "s1"}, "last_refresh_job": None,
             "rule_hash": "h1"}
        s.update(kw)
        return s

    def test_none(self):
        self.assertEqual(kstore.staleness(self.bd(), self.sig(), now=self.NOW), [])

    def test_no_build(self):
        self.assertEqual(kstore.staleness(None, self.sig()), ["no_build"])

    def test_outline_stamp(self):
        self.assertEqual(kstore.staleness(self.bd(), self.sig(outline_stamp={"P": "o2"}), now=self.NOW),
                         ["outline"])

    def test_schema_stamp(self):
        self.assertEqual(kstore.staleness(self.bd(), self.sig(schema_stamp={"P": "s2"}), now=self.NOW),
                         ["outline"])

    def test_cube_missing_in_build(self):
        self.assertEqual(kstore.staleness(self.bd(), self.sig(outline_stamp={"Q": "z"}), now=self.NOW), [])

    def test_refresh_job(self):
        self.assertEqual(kstore.staleness(self.bd(), self.sig(last_refresh_job="20261205110000"), now=self.NOW),
                         ["outline"])
        self.assertEqual(kstore.staleness(self.bd(), self.sig(last_refresh_job="2026-12-05T11:00:00"),
                                          now=self.NOW), ["outline"])
        self.assertEqual(kstore.staleness(self.bd(), self.sig(last_refresh_job="20261205090000"), now=self.NOW),
                         [])

    def test_rules(self):
        self.assertEqual(kstore.staleness(self.bd(), self.sig(rule_hash="h2"), now=self.NOW), ["rules"])

    def test_age(self):
        b = self.bd(finished="2026-11-20T10:00:00")
        self.assertEqual(kstore.staleness(b, self.sig(), now=self.NOW), ["age"])
        self.assertEqual(kstore.staleness(b, self.sig(), now=self.NOW, max_age_days=30), [])

    def test_order_and_missing(self):
        b = self.bd(finished="2026-11-20T10:00:00")
        s = self.sig(outline_stamp={"P": "o2"}, rule_hash="h2")
        self.assertEqual(kstore.staleness(b, s, now=self.NOW), ["outline", "rules", "age"])
        self.assertEqual(kstore.staleness(self.bd(), {}, now=self.NOW), [])
        self.assertEqual(kstore.staleness(self.bd(), {"rule_hash": None, "outline_stamp": None}, now=self.NOW),
                         [])


class FormTests(Base):
    """W5: forms, form_axes, form_parts and the attach flags of rule_forms."""

    def setUp(self):
        super().setUp()
        self.build({
            "forms": [{"form": "Rev", "folder": "/Forms", "cube": "Plan1", "read_only": 0, "hidden": 0, "composite": 0,
                       "description": "d"},
                      {"form": "Dash", "folder": "/Forms", "cube": "", "composite": 1}],
            "form_axes": [
                {"form": "Rev", "axis": "column", "dim": "Period", "member": "Jan", "selection": "Jan", "ord": 0},
                {"form": "Rev", "axis": "row", "dim": "Account", "member": "1110", "selection": "1110: Cash", "ord": 0},
                {"form": "Rev", "axis": "row", "dim": "Account", "member": None, "selection": "IDescendants(Account)", "ord": 1},
                {"form": "Rev", "axis": "pov", "dim": "Scenario", "member": "Forecast", "selection": "Forecast", "ord": 0},
                {"form": "Rev", "axis": "page", "dim": "Entity", "member": "TD", "selection": "TD", "ord": 0}],
            "form_parts": [{"form": "Dash", "part_form": "B", "ord": 1}, {"form": "Dash", "part_form": "A", "ord": 0}],
            "rule_forms": [{"rule_name": "R", "form": "Rev", "run_on_save": 1, "run_on_load": 0, "hide_prompt": 1,
                            "use_mru": 1, "rtp": 1, "ord": 1, "flags": '{"page": "0"}'},
                           {"rule_name": "S", "form": "Rev", "ord": 0}]})

    def test_forms_and_form(self):
        self.assertEqual([f["form"] for f in self.store.forms()], ["Dash", "Rev"])
        self.assertEqual(self.store.form("Rev")["cube"], "Plan1")
        self.assertEqual(self.store.form("Rev")["read_only"], 0)
        self.assertIsNone(self.store.form("Nope"))

    def test_axes_are_in_axis_order(self):
        axes = self.store.form_axes("Rev")
        self.assertEqual([a["axis"] for a in axes], ["pov", "page", "row", "row", "column"])
        self.assertIsNone(axes[3]["member"])
        self.assertEqual(axes[3]["selection"], "IDescendants(Account)")
        self.assertEqual(self.store.form_axes("Nope"), [])

    def test_parts_in_order(self):
        self.assertEqual(self.store.form_parts("Dash"), ["A", "B"])
        self.assertEqual(self.store.form_parts("Rev"), [])

    def test_forms_with_member_is_equality_on_member(self):
        hit = self.store.forms_with_member("Account", "1110")
        self.assertEqual([(h["form"], h["axis"]) for h in hit], [("Rev", "row")])
        self.assertEqual(self.store.forms_with_member("Account", "111"), [])
        self.assertEqual(self.store.forms_with_member(None, "TD")[0]["axis"], "page")
        self.assertEqual(self.store.forms_with_member("Period", "1110"), [])

    def test_rule_forms_full_flags(self):
        rows = self.store.rule_forms_full(form="Rev")
        self.assertEqual([r["rule_name"] for r in rows], ["S", "R"])
        r = rows[1]
        self.assertEqual((r["run_on_save"], r["run_on_load"], r["hide_prompt"], r["use_mru"], r["rtp"]), (1, 0, 1, 1, 1))
        self.assertEqual(r["flags"], {"page": "0"})
        self.assertIsNone(rows[0]["run_on_save"])
        self.assertEqual(len(self.store.rule_forms_full(rule_name="R")), 1)
        self.assertEqual(self.store.rule_forms("R"), ["Rev"])

    def test_unique_and_pruned(self):
        bid = self.store.resume() or None
        self.assertIsNone(bid)
        self.build({"forms": [{"form": "Rev"}, {"form": "Rev"}]}, finish=False)
        self.assertEqual(count(self.store, "forms", build=2), 1)

    def test_no_active_build(self):
        s2 = kstore.Store.open("dev", "Other")
        self.assertEqual((s2.forms(), s2.form("x"), s2.form_axes("x"), s2.form_parts("x"), s2.forms_with_member("d", "m"),
                          s2.rule_forms_full()), ([], None, [], [], [], []))
        s2.close()


if __name__ == "__main__":
    unittest.main()

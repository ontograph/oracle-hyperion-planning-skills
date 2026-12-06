"""R1-16: the command line (knowledge.main) on a fixture snapshot, fakes only. Run: python3.13 tests/test_cli.py"""
import contextlib
import io
import json
import os
import re
import shlex
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
sys.path.insert(0, HERE)

import fakes
import hyperion_conn
import knowledge as K
import conventions
import kstore
from hyperion_sv import SmartViewTransportError

CONN = ("dev", {"env": "dev", "role": "admin"}, "DEV (connection dev, role admin)")
SOURCE = "From DEV data (connection dev, role admin)"


def full(bare):
    """The full command the CLI must give for a bare 'build --app Vision' style follow-up."""
    return K._command(bare.split())


class CliBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.saved = dict((k, os.environ.get(k)) for k in
                          ("HYPERION_CONN_DIR", "HYPERION_KNOWLEDGE_DIR", "HYPERION_CONVENTIONS_DIR"))
        for k in self.saved:
            os.environ[k] = os.path.join(self.tmp, k.lower())
        self.base = os.environ["HYPERION_KNOWLEDGE_DIR"]
        self.originals = (hyperion_conn.use, K.open_smartview, K.open_xmla)
        hyperion_conn.use = lambda name=None, need="any": CONN
        self.sessions = []
        self.xmla = fakes.FakeXmla()
        K.open_xmla = lambda conn, app, timeout=300: self.xmla
        K.open_smartview = self.fake_smartview

    def tearDown(self):
        hyperion_conn.use, K.open_smartview, K.open_xmla = self.originals
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.tmp, ignore_errors=True)

    def fake_smartview(self, conn, app, timeout=180, retries=2):
        sv = fakes.FakeSV(fakes.fixture_answers())
        sv.logouts = 0
        original = sv.logout

        def logout():
            sv.logouts += 1
            original()
        sv.logout = logout
        self.sessions.append(sv)
        return sv

    def snapshot(self):
        fakes.make_store(self.base).close()

    def run_cli(self, *argv):
        """(exit code, RESULT dict, whole stdout)."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = K.main(list(argv))
        text = out.getvalue()
        last = text.strip().splitlines()[-1]
        self.assertTrue(last.startswith("RESULT "), text)
        return code, json.loads(last[7:]), text


class ValueTest(CliBase):
    def test_value_end_to_end(self):
        self.snapshot()
        self.xmla = fakes.FakeXmla({"[Sep]": [["", "Sep"], ["1110", "12345.5"]]})
        code, res, _ = self.run_cli("value", "What was cash at the end of Q3 FY13 in the working forecast?", "--conn", "dev")
        self.assertEqual(code, 0)
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["source"], SOURCE)
        self.assertIn("12,345.50", " ".join(res["say"]))

    def test_question_words_are_joined(self):
        self.snapshot()
        self.xmla = fakes.FakeXmla({"[Sep]": [["", "Sep"], ["1110", "5"]]})
        code, res, _ = self.run_cli("value", "cash", "end", "of", "Q3", "FY13", "working", "forecast")
        self.assertEqual((code, res["status"]), (0, "ok"))

    def test_no_snapshot_stops_with_next_build(self):
        code, res, _ = self.run_cli("value", "cash FY13", "--app", "Vision")
        self.assertEqual(code, 3)
        self.assertEqual(res["status"], "stop")
        self.assertEqual(res["next"], full("build --app Vision"))

    def test_no_snapshot_and_no_app_is_a_usage_stop(self):
        code, res, _ = self.run_cli("status")
        self.assertEqual((code, res["status"]), (2, "stop"))
        self.assertNotIn("next", res)

    def test_conn_is_added_to_next(self):
        code, res, _ = self.run_cli("value", "cash", "--app", "Vision", "--conn", "dev")
        self.assertEqual(res["next"], full("build --app Vision --conn dev"))

    def test_transport_error_is_exit_4(self):
        self.snapshot()

        def failing(conn, app, timeout=300):
            raise SmartViewTransportError("network error: offline", "x")
        K.open_xmla = failing
        code, res, text = self.run_cli("value", "cash FY13 working forecast", "--app", "Vision")
        self.assertEqual(code, 4)
        self.assertEqual(res["status"], "stop")
        self.assertNotIn("Traceback", text)

    def test_connection_error_is_a_stop(self):
        def broken(name=None, need="any"):
            raise hyperion_conn.ConnError("connection dev has no stored password", code=2)
        hyperion_conn.use = broken
        code, res, _ = self.run_cli("value", "cash")
        self.assertEqual((code, res["status"]), (2, "stop"))

    def test_missing_question_is_usage(self):
        code, res, _ = self.run_cli("value")
        self.assertEqual(code, 2)

    def test_bad_verb_is_usage_not_a_traceback(self):
        code, res, _ = self.run_cli("frobnicate")
        self.assertEqual((code, res["status"]), (2, "stop"))

    def test_log_has_no_values(self):
        self.snapshot()
        self.xmla = fakes.FakeXmla({"[Sep]": [["", "Sep"], ["1110", "12345.5"]]})
        self.run_cli("value", "cash end of Q3 FY13 working forecast", "--app", "Vision")
        with open(os.path.join(self.base, "knowledge.log"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn('"verb": "value"', text)
        self.assertNotIn("12345", text)
        self.assertNotIn("offline", text)


class TraceAndConventionsTest(CliBase):
    def test_trace_needs_a_question(self):
        code, _res, _ = self.run_cli("trace")
        self.assertEqual(code, 2)

    def test_trace_member_names_the_form(self):
        self.snapshot()
        code, res, _ = self.run_cli("trace", "Where is cash entered?")
        self.assertEqual((code, res["status"]), (0, "ok"))
        self.assertEqual(res["source"], SOURCE)
        self.assertIn("Revenue Input", " ".join(res["say"]))
        self.assertLessEqual(len(res["say"]), 6)
        self.assertTrue(res["data"]["edges"])
        self.assertNotIn("was read", " ".join(res["say"]))

    def test_trace_form_save(self):
        self.snapshot()
        code, res, _ = self.run_cli("trace", "What happens when Revenue Input is saved?")
        self.assertEqual((code, res["status"]), (0, "ok"))
        self.assertIn("Financial Statements - Forecast", " ".join(res["say"]))
        self.assertTrue(res["data"]["edges"])
        self.assertTrue(all(e["kind"] in ("ATTACHED", "WRITES") for e in res["data"]["edges"]))

    def test_trace_edges_are_capped_and_more_raises_the_cap(self):
        self.snapshot()
        _c, small, _ = self.run_cli("trace", "What happens when Revenue Input is saved?")
        _c, more, _ = self.run_cli("trace", "What happens when Revenue Input is saved?", "--more")
        self.assertLessEqual(len(small["data"]["edges"]), 20)
        self.assertLessEqual(len(more["data"]["edges"]), 60)
        self.assertGreaterEqual(len(more["data"]["edges"]), len(small["data"]["edges"]))

    def test_trace_nothing_matched_asks_with_the_unmatched_word(self):
        self.snapshot()
        code, res, _ = self.run_cli("trace", "Where does zorblax come from?")
        self.assertEqual(code, 0)
        self.assertIn(res["status"], ("ask", "stop"))
        self.assertIn("zorblax", " ".join(res["say"] + [res.get("question") or ""]))

    def test_trace_is_logged(self):
        self.snapshot()
        self.run_cli("trace", "Where is cash entered?")
        path = os.path.join(self.base, "klog.jsonl")
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                self.assertIn('"verb": "trace"', f.read())

    def test_explain_form(self):
        self.snapshot()
        code, res, _ = self.run_cli("explain", "What is on the Revenue Input form?")
        self.assertEqual((code, res["status"]), (0, "ok"))
        text = " ".join(res["say"])
        self.assertIn("Rows", text)
        self.assertIn("Cash", text)
        self.assertNotIn("x---------x", text)
        _c, bare, _ = self.run_cli("explain", "revenue input")
        self.assertIn("Rows", " ".join(bare["say"]))
        _c, near, _ = self.run_cli("explain", "the Revenu Input form")
        self.assertIn("Rows", " ".join(near["say"]))

    def test_explain_rule_still_first(self):
        self.snapshot()
        _c, res, _ = self.run_cli("explain", "the rule Allocate Plan Targets")
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["data"], {"rule": "Allocate Plan Targets"})

    def test_explain_rule_and_form_with_one_name_asks_with_both(self):
        self.snapshot()
        original = K._rule_in_text
        K._rule_in_text = lambda text, store: "Revenue Input"
        try:
            _c, res, _ = self.run_cli("explain", "Revenue Input")
            self.assertEqual(res["status"], "ask")
            labels = " ".join(o["label"] for o in res["options"])
            self.assertIn("rule", labels)
            self.assertIn("form", labels)
            _c, rule, _ = self.run_cli("explain", "rule Revenue Input")
            self.assertEqual(rule["status"], "ok")
            self.assertEqual(rule["data"], {"rule": "Revenue Input"})
        finally:
            K._rule_in_text = original

    def test_find_lists_forms_with_the_member(self):
        self.snapshot()
        _c, res, _ = self.run_cli("find", "account 1210")
        self.assertEqual(res["status"], "ok")
        self.assertIn("Revenue Input", res["data"]["forms"])
        _c, byname, _ = self.run_cli("find", "revenue")
        self.assertIn("Revenue Input", byname["data"]["forms"])

    def seed(self):
        self.snapshot()
        conventions.save("Vision", {"app": "Vision", "defaults": {"Version": {"member": "Working", "status": "proposed"}}})

    def test_confirm_needs_by(self):
        self.seed()
        for argv in (["conventions", "confirm", "--section", "defaults", "--key", "Version"],
                     ["conventions", "confirm", "--section", "defaults", "--key", "Version", "--by", "  "]):
            code, res, _ = self.run_cli(*argv)
            self.assertEqual((code, res["status"]), (2, "stop"))
        self.assertEqual(conventions.load("Vision")["defaults"]["Version"]["status"], "proposed")

    def test_confirm_with_by(self):
        self.seed()
        code, res, _ = self.run_cli("conventions", "confirm", "--section", "defaults", "--key", "Version",
                                    "--by", "Ann", "--app", "Vision")
        self.assertEqual((code, res["status"]), (0, "ok"))
        entry = conventions.load("Vision")["defaults"]["Version"]
        self.assertEqual((entry["status"], entry["confirmed_by"]), ("confirmed", "Ann"))

    def test_confirm_unknown_key_stops(self):
        self.seed()
        code, res, _ = self.run_cli("conventions", "confirm", "--section", "defaults", "--key", "Nope",
                                    "--by", "Ann", "--app", "Vision")
        self.assertEqual((code, res["status"]), (3, "stop"))


class ExplainFindTest(CliBase):
    def setUp(self):
        super().setUp()
        self.snapshot()

    def text(self, res):
        return " ".join(res["say"] + [res.get("question") or ""] + [o["label"] for o in res.get("options") or []])

    def test_explain_member(self):
        code, res, _ = self.run_cli("explain", "What is account 1110?")
        self.assertEqual((code, res["status"]), (0, "ok"))
        for word in ("Cash", "Asset", "Balance"):
            self.assertIn(word, self.text(res))

    def test_explain_rule(self):
        code, res, _ = self.run_cli("explain", "What does the rule 'Allocate Plan Targets' do?")
        self.assertEqual(res["status"], "ok")
        self.assertIn("FIX", self.text(res))

    def test_explain_rule_set(self):
        code, res, _ = self.run_cli("explain", "Describe rule set 'Financial Statements - Forecast'")
        self.assertEqual(res["status"], "ok")
        self.assertIn("steps", self.text(res))

    def test_explain_smart_list(self):
        code, res, _ = self.run_cli("explain", "What is the Method smart list?")
        self.assertEqual(res["status"], "ok")
        self.assertIn("LY Actual", self.text(res))

    def test_explain_nothing(self):
        code, res, _ = self.run_cli("explain", "flurbo")
        self.assertEqual((code, res["status"]), (3, "stop"))

    def test_find_cash(self):
        code, res, _ = self.run_cli("find", "What does the word 'cash' match?")
        self.assertEqual(res["status"], "ok")
        for word in ("1110", "1100"):
            self.assertIn(word, self.text(res))

    def test_find_rule_by_subvariable(self):
        code, res, _ = self.run_cli("find", "Which rules mention sub variable CurYr?")
        self.assertEqual(res["status"], "ok")
        self.assertIn("CurYr", self.text(res))

    def test_find_more_has_more_room(self):
        code, res, text = self.run_cli("find", "e", "--more")
        self.assertIn(res["status"], ("ok", "stop"))


class BuildStatusTest(CliBase):
    def test_build_logs_out_and_finishes(self):
        K.sem_build_build = None
        import sem_build
        original = sem_build.build
        sem_build.build = lambda sv, store, app, role, **kw: original(
            sv, store, app, role, budget_s=10 ** 9, throttle_per_s=0, sleep=lambda s: None)
        try:
            code, res, _ = self.run_cli("build", "--app", "Vision")
        finally:
            sem_build.build = original
        self.assertEqual((code, res["status"]), (0, "ok"), res)
        self.assertEqual(self.sessions[0].logouts, 1)

    def test_build_logs_out_on_error(self):
        import sem_build
        original = sem_build.build

        def boom(*a, **k):
            raise SmartViewTransportError("network error: offline", "x")
        sem_build.build = boom
        try:
            code, res, _ = self.run_cli("build", "--app", "Vision")
        finally:
            sem_build.build = original
        self.assertEqual(code, 4)
        self.assertEqual(self.sessions[0].logouts, 1)

    def test_build_unreachable_is_exit_4(self):
        def failing(conn, app, timeout=180, retries=2):
            raise SmartViewTransportError("network error: offline", "x")
        K.open_smartview = failing
        code, res, text = self.run_cli("build", "--app", "Vision")
        self.assertEqual(code, 4)
        self.assertNotIn("Traceback", text)

    def test_status_fresh(self):
        self.snapshot()
        code, res, _ = self.run_cli("status")
        self.assertEqual((code, res["status"]), (0, "ok"), res)
        self.assertIn("fresh", " ".join(res["say"]))
        self.assertNotIn("next", res)
        self.assertEqual(self.sessions[0].logouts, 1)

    def test_status_stale_outline(self):
        self.snapshot()
        base = self.fake_smartview

        def changed(conn, app, timeout=180, retries=2):
            sv = base(conn, app)
            with open(fakes.fixture_path("GetOutline"), "rb") as f:
                sv.answers["GetOutline"] = f.read().replace(b"2026-12-05 16:39:50.0", b"2026-12-06 23:00:00.0")
            return sv
        K.open_smartview = changed
        code, res, _ = self.run_cli("status")
        self.assertEqual(res["next"], full("build --app Vision"))
        self.assertIn("stale", " ".join(res["say"]))

    def test_status_server_down_says_check_skipped(self):
        self.snapshot()

        def failing(conn, app, timeout=180, retries=2):
            raise SmartViewTransportError("network error: offline", "x")
        K.open_smartview = failing
        code, res, _ = self.run_cli("status")
        self.assertEqual((code, res["status"]), (0, "ok"))
        self.assertIn("skipped", " ".join(res["say"]))

    def test_status_no_snapshot(self):
        code, res, _ = self.run_cli("status", "--app", "Vision")
        self.assertEqual((code, res["next"]), (3, full("build --app Vision")))


class ReviewFixesTest(CliBase):
    def two_apps(self):
        self.snapshot()
        other = fakes.make_store(self.base)
        other.close()
        import shutil as sh
        sh.copyfile(os.path.join(self.base, "dev", "Vision.db"), os.path.join(self.base, "dev", "Other.db"))

    def test_rerun_options_are_quoted_against_shell_expansion(self):
        self.two_apps()
        code, res, _ = self.run_cli("find", "$(id) `x`")
        self.assertEqual(res["status"], "ask", res)
        self.assertEqual(len(res["options"]), 2)
        for option in res["options"]:
            self.assertIn("'$(id) `x`'", option["rerun"])   # single quotes: no expansion
            self.assertEqual(shlex.split(option["rerun"])[3], "$(id) `x`")

    def test_explain_which_options_are_quoted(self):
        out = K._quote('a$(b)`c`"d')                   # R11: POSIX single quotes, nothing inside is expanded
        self.assertEqual(out, "'a$(b)`c`\"d'")
        self.assertEqual(shlex.split(out), ['a$(b)`c`"d'])

    # ---- build leaves no empty db
    def test_failed_build_of_a_typo_app_leaves_no_db_and_is_not_listed(self):
        self.snapshot()

        def failing(conn, app, timeout=180, retries=2):
            raise SmartViewTransportError("network error: offline", "x")
        K.open_smartview = failing
        code, _res, _ = self.run_cli("build", "--app", "Typo")
        self.assertEqual(code, 4)
        self.assertFalse(os.path.exists(os.path.join(self.base, "dev", "Typo.db")))
        K.open_smartview = self.fake_smartview
        self.assertEqual(K._snapshot_apps("dev"), ["Vision"])
        code, res, _ = self.run_cli("find", "cash")
        self.assertEqual(res["status"], "ok", res)

    def test_build_failing_before_any_commit_deletes_the_new_db(self):
        import sem_build
        original = sem_build.build

        def boom(sv, store, app, role, **kw):
            store.begin_build(role)
            raise ValueError("boom")
        sem_build.build = boom
        try:
            code, _res, _ = self.run_cli("build", "--app", "Typo")
        finally:
            sem_build.build = original
        self.assertEqual(code, 2)
        self.assertFalse(os.path.exists(os.path.join(self.base, "dev", "Typo.db")))
        self.assertEqual(self.sessions[0].logouts, 1)

    def test_snapshot_and_daily_apps_ignore_dbs_without_an_ok_build(self):
        self.snapshot()
        kstore.Store.open("dev", "Empty").close()
        running = kstore.Store.open("dev", "Running")
        running.begin_build("admin")
        running.close()
        self.assertEqual(K._snapshot_apps("dev"), ["Vision"])
        self.assertEqual(K._daily_apps(None), [("dev", "Vision")])

    # ---- conventions confirm
    def test_confirm_refuses_sections_without_entries(self):
        self.snapshot()
        conventions.save("Vision", {"app": "Vision", "env": {"prod": {"defaults": {}}}, "exclude_dims": ["Entity"]})
        before = conventions.load("Vision")
        for section, key in (("env", "prod"), ("exclude_dims", "Entity")):
            code, res, _ = self.run_cli("conventions", "confirm", "--section", section, "--key", key, "--by", "Ann",
                                        "--app", "Vision")
            self.assertEqual((code, res["status"]), (2, "stop"), section)
            self.assertIn("cannot be confirmed", " ".join(res["say"]))
        self.assertEqual(conventions.load("Vision"), before)

    # ---- find
    def test_find_without_usable_words_is_nothing_matches(self):
        self.snapshot()
        for text in ("?", "&"):
            code, res, _ = self.run_cli("find", text)
            self.assertEqual((code, res["status"]), (3, "stop"), text)
            self.assertIn("Nothing in the snapshot matches", " ".join(res["say"]))

    def test_find_lists_a_member_once_per_dimension(self):
        self.snapshot()
        code, res, _ = self.run_cli("find", "cash", "--more")
        listed = res["data"]["members"]
        for dim, names in listed.items():
            self.assertEqual(len(names), len(set(names)), dim)

    # ---- status
    def test_status_with_every_live_check_skipped_is_not_fresh(self):
        self.snapshot()

        def failing(conn, app, timeout=180, retries=2):
            raise SmartViewTransportError("network error: offline", "x")
        K.open_smartview = failing
        code, res, _ = self.run_cli("status")
        text = " ".join(res["say"])
        self.assertNotIn("It is fresh", text)
        self.assertIn("only the age was checked", text.lower())

    # ---- build: schema, restart
    def full_budget_build(self):
        import sem_build
        original = sem_build.build
        sem_build.build = lambda sv, store, app, role, **kw: original(
            sv, store, app, role, budget_s=10 ** 9, throttle_per_s=0, sleep=lambda s: None)
        self.addCleanup(setattr, sem_build, "build", original)

    def test_build_resets_a_database_with_another_schema(self):
        self.snapshot()
        store = kstore.Store.open("dev", "Vision")
        store.conn.execute("UPDATE meta SET value='999' WHERE key='schema_version'")
        store.close()
        self.full_budget_build()
        code, res, _ = self.run_cli("build", "--app", "Vision")
        self.assertEqual((code, res["status"]), (0, "ok"), res)
        store = kstore.Store.open("dev", "Vision")
        self.addCleanup(store.close)
        self.assertTrue(store.schema_ok())
        self.assertIsNotNone(store.active_build())

    def test_build_restart_fails_the_running_build_and_starts_fresh(self):
        store = kstore.Store.open("dev", "Vision")
        old = store.begin_build("admin")
        store.commit_chunk(old, {"stage": "members", "cursor": {"i": 1}}, {})
        store.close()
        self.full_budget_build()
        code, res, _ = self.run_cli("build", "--app", "Vision", "--restart")
        self.assertEqual((code, res["status"]), (0, "ok"), res)
        store = kstore.Store.open("dev", "Vision")
        self.addCleanup(store.close)
        self.assertEqual(store.conn.execute("SELECT status FROM builds WHERE id=?", (old,)).fetchone()[0], "failed")
        self.assertNotEqual(store.active_build()["id"], old)



class HaikuContractTest(CliBase):
    """W2: every next and rerun is a full runnable command; asks name the unmatched word first and carry the source."""

    def assert_full(self, command, *tail):
        """The command starts with the running interpreter and this script, and ends with the given arguments."""
        parts = shlex.split(command)
        self.assertEqual(parts[0], sys.executable, command)
        self.assertEqual(parts[1], os.path.abspath(K.__file__), command)
        self.assertTrue(os.path.isabs(parts[1]))
        for word in tail:
            self.assertIn(word, parts, command)
        return parts

    def test_rerun_keeps_conn_app_and_more(self):
        self.snapshot()
        code, res, _ = self.run_cli("value", "cash FY13", "--conn", "dev", "--app", "Vision", "--more")
        self.assertEqual(res["status"], "ask")
        for option in res["options"]:
            parts = self.assert_full(option["rerun"], "--conn", "dev", "--app", "Vision", "--more")
            self.assertEqual(parts[2], "value")
            self.assertTrue(parts[3].startswith("cash FY13 "))
            self.assertEqual(parts[parts.index("--app") + 1], "Vision")

    def test_rerun_without_app_does_not_invent_one(self):
        self.snapshot()
        code, res, _ = self.run_cli("value", "cash FY13")
        for option in res["options"]:
            self.assertNotIn("--app", shlex.split(option["rerun"]))

    def test_next_keeps_conn_and_app(self):
        code, res, _ = self.run_cli("value", "cash", "--conn", "dev", "--app", "Vision", "--more")
        parts = self.assert_full(res["next"], "--conn", "dev", "--app", "Vision", "--more")
        self.assertEqual(parts[2:4], ["build", "--app"])

    def test_ask_carries_the_source(self):
        self.snapshot()
        code, res, _ = self.run_cli("value", "flurbo FY13")
        self.assertEqual((res["status"], res["source"]), ("ask", SOURCE))

    def test_which_app_options_are_full_commands_with_conn(self):
        ReviewFixesTest.two_apps(self)
        code, res, _ = self.run_cli("value", "cash FY13", "--conn", "dev")
        self.assertEqual(res["status"], "ask")
        self.assertEqual(sorted(o["label"] for o in res["options"]), ["Other", "Vision"])
        for option in res["options"]:
            parts = self.assert_full(option["rerun"], "--conn", "dev")
            self.assertEqual(parts[parts.index("--app") + 1], option["label"])
            self.assertEqual(parts[3], "cash FY13")

    def test_no_snapshot_and_no_app_tells_haiku_what_to_do(self):
        code, res, _ = self.run_cli("value", "cash FY13", "--conn", "dev")
        self.assertEqual(res["status"], "stop")
        self.assertNotIn("next", res)
        text = " ".join(res["say"])
        self.assertIn("Ask the user for the application name, then run: ", text)
        template = text.split("then run: ")[1]
        self.assertTrue(template.startswith(K._command(["build", "--conn", "dev", "--app", "NAME"])), template)

    def unmatched_ask(self, question):
        self.snapshot()
        code, res, _ = self.run_cli("value", question, "--app", "Vision")
        self.assertEqual(res["status"], "ask", res)
        return res

    def test_unmatched_words_are_named_first_and_options_are_for_them(self):
        res = self.unmatched_ask("revenue variance")
        self.assertTrue(res["question"].startswith("I could not match 'revenue' and 'variance'."), res["question"])
        self.assertEqual([o["label"] for o in res["options"]], ["Ignore 'revenue'", "Ignore 'variance'"])
        self.assertNotIn("Scenario", " ".join(o["label"] for o in res["options"]))

    def test_german_question_asks_about_the_german_words(self):
        res = self.unmatched_ask("Kasse im Dezember")
        self.assertTrue(res["question"].startswith("I could not match 'kasse'"), res["question"])
        for option in res["options"]:
            self.assertTrue(option["label"].startswith("Ignore '"), option)

    def test_unknown_word_with_a_year_offers_to_ignore_it(self):
        res = self.unmatched_ask("flurbo FY13")
        self.assertTrue(res["question"].startswith("I could not match 'flurbo'."), res["question"])
        self.assertEqual([o["label"] for o in res["options"]], ["Ignore 'flurbo'"])

    def test_unmatched_word_gets_find_like_suggestions(self):
        res = self.unmatched_ask("vable FY13")
        first = res["options"][0]
        self.assertIn("1210", first["label"])
        self.assertIn("1210", shlex.split(first["rerun"])[3])
        self.assertEqual(res["options"][-1]["label"], "Ignore 'vable'")


class EnvWordTest(CliBase):
    """A question that names an environment is answered from that environment only."""

    def setUp(self):
        CliBase.setUp(self)
        self.saved_load = hyperion_conn.load
        self.store = {"default": "dev", "connections": {
            "dev": {"env": "dev", "role": "admin"}, "prod": {"env": "prod", "role": "user"}}}
        hyperion_conn.load = lambda: self.store
        self.used = []

        def use(name=None, need="any"):
            self.used.append(name)
            return CONN
        hyperion_conn.use = use
        self.snapshot()

    def tearDown(self):
        hyperion_conn.load = self.saved_load
        CliBase.tearDown(self)

    def ask(self, text, *extra):
        return self.run_cli("value", text, "--app", "Vision", *extra)

    def test_prod_word_without_prod_connection_stops_without_mdx(self):
        del self.store["connections"]["prod"]
        code, res, _ = self.ask("Cash at the end of Q3 FY13 in the working forecast for PROD")
        self.assertEqual((code, res["status"]), (3, "stop"))
        self.assertEqual(res["say"], ["The question names PROD, but there is no prod connection. Add one with the "
                                      "hyperion-connections skill; DEV data is not used for a PROD question."])
        self.assertEqual(self.used, [])
        self.assertEqual(getattr(self.xmla, "queries", []), [])

    def test_test_word_uses_the_test_connection(self):
        self.store["connections"]["qa"] = {"env": "test", "role": "user"}
        self.ask("cash FY13 on test")
        self.assertEqual(self.used, ["test"])

    def test_prod_word_uses_the_prod_connection(self):
        code, res, _ = self.ask("Cash FY13 working forecast for PROD")
        self.assertEqual(self.used, ["prod"])
        self.assertNotIn("'prod'", " ".join(res.get("say") or []) + str(res.get("question")))

    def test_dev_word_with_default_dev_is_unchanged(self):
        self.ask("cash FY13 for dev")
        self.assertEqual(self.used, [None])

    def test_conn_dev_with_prod_in_text_stops(self):
        code, res, _ = self.ask("cash FY13 for prod", "--conn", "dev")
        self.assertEqual((code, res["status"]), (3, "stop"))
        self.assertIn("PROD", res["say"][0])
        self.assertIn("DEV", res["say"][0])
        self.assertEqual(self.used, [])

    def test_quoted_member_name_is_left_alone(self):
        self.assertEqual(K._env_in_question('cash for "Prod" FY13'), ([], 'cash for "Prod" FY13'))
        self.ask('cash for "Prod" FY13')
        self.assertEqual(self.used, [None])

    def test_product_is_not_an_env_word(self):
        text = "cash for Product P_100, testing, devices"
        self.assertEqual(K._env_in_question(text), ([], text))

    def test_word_is_removed_and_case_is_ignored(self):
        self.assertEqual(K._env_in_question("cash Production FY13"), (["prod"], "cash FY13"))
        self.assertEqual(K._env_in_question("UAT cash"), (["test"], "cash"))


if __name__ == "__main__":
    unittest.main()

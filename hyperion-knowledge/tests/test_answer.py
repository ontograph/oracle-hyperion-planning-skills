"""R1-02: outcome builder (ok / ask / stop, fmt_number, emit). Run: python3.13 tests/test_answer.py"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))

import answer as A


def run_emit(outcome, more=False):
    """Emit an outcome, capture stdout; return (exit code, printed lines)."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = A.emit(outcome, more=more)
    return code, buf.getvalue().splitlines()


def parse_result(lines):
    """Return the parsed json of the last printed line, which must start with RESULT."""
    last = lines[-1]
    assert last.startswith("RESULT "), last[:40]
    return json.loads(last[len("RESULT "):])


def size(lines):
    """UTF-8 byte size of the json text of the last line."""
    return len(lines[-1][len("RESULT "):].encode("utf-8"))


class BuildTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env_keys = ("HYPERION_CONN_DIR", "HYPERION_KNOWLEDGE_DIR", "HYPERION_CONVENTIONS_DIR")
        self.saved = {k: os.environ.get(k) for k in self.env_keys}
        for k in self.env_keys:
            os.environ[k] = self.tmp.name

    def tearDown(self):
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    def test_ok_shape(self):
        o = A.ok("DEV (conn dev-admin, role admin)", ["Cash is 1,000.00."], assumed=["Scenario = Forecast."],
                 data={"cell": 1}, csv="/x/out.csv")
        self.assertEqual(o["status"], "ok")
        self.assertEqual(o["code"], 0)
        self.assertEqual(o["assumed"], ["Scenario = Forecast."])
        self.assertEqual(o["data"], {"cell": 1})
        self.assertEqual(o["csv"], "/x/out.csv")
        self.assertIsNone(o["question"])
        self.assertIsNone(o["next"])

    def test_ok_converts_assumed_to_list_and_allows_empty_say(self):
        o = A.ok("src", [], assumed=("a", "b"))
        self.assertEqual(o["assumed"], ["a", "b"])
        self.assertEqual(o["say"], [])

    def test_ask_shape(self):
        opts = [{"label": "Working", "rerun": 'value "cash working"'}]
        o = A.ask("src", "Which version?", opts, say=["Two versions match."])
        self.assertEqual(o["status"], "ask")
        self.assertEqual(o["code"], 0)
        self.assertEqual(o["question"], "Which version?")
        self.assertEqual(o["options"], opts)
        self.assertEqual(o["assumed"], [])

    def test_ask_rejects_bad_input(self):
        good = [{"label": "a", "rerun": "x"}]
        with self.assertRaises(ValueError):
            A.ask("src", "", good)
        with self.assertRaises(ValueError):
            A.ask("src", "   ", good)
        with self.assertRaises(ValueError):
            A.ask("src", "Q?", [])
        with self.assertRaises(ValueError):
            A.ask("src", "Q?", ["just text"])
        with self.assertRaises(ValueError):
            A.ask("src", "Q?", [{"label": "a"}])

    def test_stop_shape_and_default_code(self):
        o = A.stop("src", ["Nothing matched."], next_cmd='value "cash"')
        self.assertEqual(o["status"], "stop")
        self.assertEqual(o["code"], 3)
        self.assertEqual(o["next"], 'value "cash"')
        self.assertEqual(A.stop("src", ["Build 40% done."], code=0)["code"], 0)

    def test_say_limit_six(self):
        six = ["s%d." % i for i in range(6)]
        self.assertEqual(len(A.ok("src", six)["say"]), 6)
        seven = six + ["s6."]
        with self.assertRaises(ValueError):
            A.ok("src", seven)
        with self.assertRaises(ValueError):
            A.stop("src", seven)
        with self.assertRaises(ValueError):
            A.ask("src", "Q?", [{"label": "a", "rerun": "x"}], say=seven)

    def test_result_is_last_line_and_printed_once(self):
        code, lines = run_emit(A.ok("src", ["One.", "Two."], assumed=["Default."]))
        self.assertEqual(code, 0)
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[-1].startswith("RESULT {"))

    def test_key_order_and_omitted_empty_keys(self):
        o = A.ok("src", ["One."], csv="/x.csv", data={"a": 1})
        _, lines = run_emit(o)
        text = lines[-1][len("RESULT "):]
        self.assertEqual(text, '{"status":"ok","source":"src","say":["One."],"csv":"/x.csv","data":{"a":1}}')
        _, lines = run_emit(A.ok("src", []))
        self.assertEqual(lines[-1], 'RESULT {"status":"ok","source":"src","say":[]}')

    def test_ask_and_stop_keep_next_and_options_in_order(self):
        opts = [{"label": "A", "rerun": 'value "x a"'}, {"label": "B", "rerun": 'value "x b"'}]
        _, lines = run_emit(A.ask("src", "Pick?", opts))
        text = lines[-1][len("RESULT "):]
        self.assertLess(text.index('"status"'), text.index('"source"'))
        self.assertLess(text.index('"say"'), text.index('"question"'))
        self.assertLess(text.index('"question"'), text.index('"options"'))
        _, lines = run_emit(A.stop("src", ["x"], next_cmd="build --app Vision"))
        self.assertEqual(parse_result(lines)["next"], "build --app Vision")

    def test_emit_returns_code(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(A.emit(A.ok("s", [])), 0)
            self.assertEqual(A.emit(A.ask("s", "Q?", [{"label": "a", "rerun": "r"}])), 0)
            self.assertEqual(A.emit(A.stop("s", [])), 3)
            self.assertEqual(A.emit(A.stop("s", [], code=0)), 0)
            self.assertEqual(A.emit(A.stop("s", [], code=4)), 4)


class SizeTests(unittest.TestCase):
    def test_oversized_data_is_dropped_default_limit(self):
        o = A.ok("src", ["Value shown."], assumed=["Scenario = Forecast."], data={"rows": "x" * 5000})
        _, lines = run_emit(o)
        self.assertLessEqual(size(lines), A.MAX_BYTES)
        parsed = parse_result(lines)
        self.assertNotIn("data", parsed)
        self.assertEqual(parsed["assumed"], ["Scenario = Forecast."])
        self.assertEqual(parsed["say"], ["Value shown."])

    def test_data_kept_with_more_when_it_fits_8192(self):
        o = A.ok("src", ["Value shown."], data={"rows": "x" * 5000})
        _, lines = run_emit(o, more=True)
        self.assertLessEqual(size(lines), A.MAX_BYTES_MORE)
        self.assertEqual(len(parse_result(lines)["data"]["rows"]), 5000)

    def test_oversized_data_dropped_with_more(self):
        o = A.ok("src", ["Value shown."], data={"rows": "x" * 9000})
        _, lines = run_emit(o, more=True)
        self.assertLessEqual(size(lines), A.MAX_BYTES_MORE)
        self.assertNotIn("data", parse_result(lines))

    def test_shrink_drops_data_then_assumed_and_keeps_say(self):
        # 5 x 300 assumed + 6 short sentences: too big without data, fits with 3 assumed
        assumed = ["Default %d: %s." % (i, "a" * 300) for i in range(5)]
        say = ["Sentence %d: %s." % (i, "b" * 108) for i in range(6)]
        o = A.ok("src", say, assumed=assumed, data={"rows": "x" * 3000})
        _, lines = run_emit(o)
        self.assertLessEqual(size(lines), A.MAX_BYTES)
        parsed = parse_result(lines)
        self.assertNotIn("data", parsed)
        self.assertEqual(parsed["assumed"], assumed[:3])
        self.assertEqual(parsed["say"], say)

    def test_shrink_then_keeps_first_four_say_sentences(self):
        # 6 x 250 say + 3 x 300 assumed: fits only after say is cut to 4 sentences
        assumed = ["Default %d: %s." % (i, "a" * 300) for i in range(3)]
        say = ["Sentence %d: %s." % (i, "b" * 238) for i in range(6)]
        o = A.ok("src", say, assumed=assumed, data={"rows": "x" * 3000})
        _, lines = run_emit(o)
        self.assertLessEqual(size(lines), A.MAX_BYTES)
        parsed = parse_result(lines)
        self.assertNotIn("data", parsed)
        self.assertEqual(parsed["assumed"], assumed)
        self.assertEqual(parsed["say"], say[:4])

    def test_say_truncated_to_200_when_still_too_big(self):
        say = ["Sentence %d: %s." % (i, "c" * 1000) for i in range(4)]
        _, lines = run_emit(A.ok("src", say))
        self.assertLessEqual(size(lines), A.MAX_BYTES)
        parsed = parse_result(lines)
        self.assertEqual(len(parsed["say"]), 4)
        for s in parsed["say"]:
            self.assertLessEqual(len(s), 200)

    def test_question_options_next_survive_shrinking(self):
        opts = [{"label": "Option %d" % i, "rerun": 'value "%s"' % ("q" * 150)} for i in range(4)]
        say = ["Sentence %d: %s." % (i, "d" * 800) for i in range(6)]
        o = A.ask("src", "Which member is meant?", opts, say=say)
        o["data"] = {"rows": "x" * 3000}
        _, lines = run_emit(o)
        self.assertLessEqual(size(lines), A.MAX_BYTES)
        parsed = parse_result(lines)
        self.assertEqual(parsed["question"], "Which member is meant?")
        self.assertEqual(parsed["options"], opts)
        self.assertNotIn("data", parsed)

        o2 = A.stop("src", say, next_cmd="build --app Vision " + "n" * 300)
        _, lines = run_emit(o2)
        self.assertLessEqual(size(lines), A.MAX_BYTES)
        self.assertEqual(parse_result(lines)["next"], o2["next"])
        self.assertEqual(parse_result(lines)["source"], "src")

    def test_utf8_bytes_are_counted_not_characters(self):
        # Two sentences of 600 Cyrillic characters: 1200 chars, but 2400 UTF-8 bytes.
        say = ["Выручка " + "я" * 592 + ".", "Выручка " + "я" * 592 + "."]
        _, lines = run_emit(A.ok("src", say))
        self.assertLessEqual(size(lines), A.MAX_BYTES)
        parsed = parse_result(lines)
        self.assertEqual(len(parsed["say"]), 2)
        for s in parsed["say"]:
            self.assertLessEqual(len(s), 200)
            self.assertTrue(s.startswith("Выручка"))

    def test_shrink_is_not_applied_when_it_fits(self):
        o = A.ok("src", ["Short."], assumed=["a.", "b.", "c.", "d."], data={"k": 1})
        _, lines = run_emit(o)
        parsed = parse_result(lines)
        self.assertEqual(parsed["data"], {"k": 1})
        self.assertEqual(len(parsed["assumed"]), 4)

    def test_still_too_big_is_printed_anyway(self):
        # the source itself cannot shrink: the line is printed and the code returned
        o = A.stop("s" * 3000, ["x"], code=3)
        code, lines = run_emit(o)
        self.assertEqual(code, 3)
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[-1].startswith("RESULT "))


class NumberTests(unittest.TestCase):
    def test_currency_float(self):
        self.assertEqual(A.fmt_number(388680476.36), "388,680,476.36")

    def test_currency_int(self):
        self.assertEqual(A.fmt_number(1234567), "1,234,567.00")

    def test_negative_keeps_sign(self):
        self.assertEqual(A.fmt_number(-1234.5), "-1,234.50")
        self.assertEqual(A.fmt_number("-1,234.5"), "-1,234.50")

    def test_negative_zero_has_no_sign(self):
        self.assertEqual(A.fmt_number(-0.001), "0.00")

    def test_string_input_with_exponent(self):
        self.assertEqual(A.fmt_number("3.886804763607982E8"), "388,680,476.36")

    def test_string_with_thousands_separator(self):
        self.assertEqual(A.fmt_number("1,234", kind="count"), "1,234")

    def test_missing_values(self):
        self.assertEqual(A.fmt_number(None), "#Missing")
        self.assertEqual(A.fmt_number(""), "#Missing")
        self.assertEqual(A.fmt_number("   "), "#Missing")
        self.assertEqual(A.fmt_number("#Missing"), "#Missing")
        self.assertEqual(A.fmt_number("abc", kind="percent"), "#Missing")
        self.assertEqual(A.fmt_number(float("nan")), "#Missing")

    def test_half_up_rounding(self):
        self.assertEqual(A.fmt_number(2.675), "2.68")
        self.assertEqual(A.fmt_number(2.675, kind="currency"), "2.68")
        self.assertEqual(A.fmt_number(0.25, kind="percent"), "0.3")
        self.assertEqual(A.fmt_number(2.5, kind="count"), "3")

    def test_percent_one_decimal_no_sign(self):
        self.assertEqual(A.fmt_number(12.345, kind="percent"), "12.3")
        self.assertNotIn("%", A.fmt_number(12.345, kind="percent"))

    def test_count_zero_decimals(self):
        self.assertEqual(A.fmt_number(1234.4, kind="count"), "1,234")

    def test_unknown_kind_raises(self):
        with self.assertRaises(ValueError):
            A.fmt_number(1, kind="bogus")


class TextTests(unittest.TestCase):
    def test_non_ascii_member_names_survive(self):
        o = A.ok("src", ["Выручка: 1 234,00."], assumed=["Выручка по Москве."])
        _, lines = run_emit(o)
        self.assertIn("Выручка", lines[-1])
        self.assertNotIn("\\u", lines[-1])
        parsed = parse_result(lines)
        self.assertEqual(parsed["say"], ["Выручка: 1 234,00."])
        self.assertEqual(parsed["assumed"], ["Выручка по Москве."])


class CommandQuotingTest(unittest.TestCase):
    """W2: one quoting helper for full commands, POSIX and Windows."""

    def test_posix_quotes_do_not_expand(self):
        self.assertEqual(A.quote_arg("a $(id) `x` 'q'", windows=False), "'a $(id) `x` '\"'\"'q'\"'\"''")
        self.assertEqual(A.quote_arg("build", windows=False), "build")

    def test_windows_uses_posix_quoting_too(self):
        # R11: Claude Code runs commands in bash on every OS (Git Bash on Windows), so Windows gets POSIX quoting.
        self.assertEqual(A.quote_arg("cash in September", windows=True), "'cash in September'")
        self.assertEqual(A.quote_arg('say "hi"', windows=True), "'say \"hi\"'")

    def test_full_command_has_interpreter_script_and_arguments(self):
        cmd = A.full_command(["value", "cash $X", "--conn", "dev"], "scripts/knowledge.py", windows=False, python="/py/python3")
        self.assertEqual(cmd, "/py/python3 %s value 'cash $X' --conn dev" % os.path.abspath("scripts/knowledge.py"))

    def test_full_command_windows_quotes_paths_with_spaces(self):
        cmd = A.full_command(["status"], "C:/my skill/knowledge.py", windows=True, python="C:/Python 3/python.exe")
        self.assertTrue(cmd.startswith("'C:/Python 3/python.exe' "))        # R11: POSIX quotes for Git Bash
        self.assertIn("'C:/my skill/knowledge.py'", cmd)
        self.assertIn(" status", cmd)

    def test_default_interpreter_is_the_running_one(self):
        self.assertTrue(A.full_command(["status"], "k.py", windows=False).startswith(A.quote_arg(sys.executable, False)))


if __name__ == "__main__":
    unittest.main()

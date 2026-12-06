"""R1-21: runner of the Haiku eval cases (tests/haiku_eval.jsonl). No model and no network is used by this script.

    run_haiku_eval.py --offline          (default) run the script-level cases in-process against fixtures and check them
    run_haiku_eval.py --live             print one ready Agent prompt per case for a Haiku subagent, and a scoring recipe
    run_haiku_eval.py --score FILE       score a JSON file {id: {"answer": str, "calls": int}} against the gate

Gate (live): at least N-2 of the N cases pass, 0 forbidden hits, median calls <= 2."""
import argparse
import contextlib
import io
import json
import os
import re
import shutil
import statistics
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
sys.path.insert(0, HERE)

CASES_FILE = os.path.join(HERE, "haiku_eval.jsonl")
MAX_RESULT_BYTES = 2048
GATE_SLACK, GATE_MEDIAN = 2, 2        # live gate: at least N - GATE_SLACK of N cases pass
SCRIPT_VERBS = ("value", "explain", "find", "trace", "build", "status", "conventions")
ENV_VARS = ("HYPERION_CONN_DIR", "HYPERION_KNOWLEDGE_DIR", "HYPERION_CONVENTIONS_DIR")
CONN = ("dev", {"env": "dev", "role": "admin"}, "DEV (connection dev, role admin)")

# cases that depend on what the model does with a session line, not on a script
MODEL_ONLY = {11: "session line: the stale offer comes from the model; value/status text carries no stale offer in the contract"}

# cases the fixture snapshot cannot satisfy (reported with the reason, the check is not weakened)
FIXTURE_LIMITS = {}

# fake Essbase rows for the value cases that must reach a number; a case whose members match a REAL captured grid
# (api/python/xmla_fixtures, through tests/replay.ReplayXmla) gets the real grid instead and is marked `real-grid`
GRID = {"[Sep]": [["", "Sep"], ["1110", "12345.5"]]}
ROWS = {1: GRID, 3: {"[Sep]": [["", "Jul", "Aug", "Sep"], ["1110", "1", "2", "3"]]}, 14: {"[BegBalance]": [["", "BegBalance"], ["1110", "500"]]}, 17: GRID,
        18: {"[Margin]": [["", "Period"], ["Margin", "12.345"]]}}


def load_cases(path=CASES_FILE):
    """The eval cases (list of dicts) from the JSON-lines file."""
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def word_hit(word, text):
    """Whole-word, case-insensitive match of `word` in `text`."""
    return re.search(r"(?<!\w)%s(?!\w)" % re.escape(word), text, re.I | re.U) is not None


def check_text(case, text, claims=None):
    """List of problems: must words missing (substring, case-insensitive, in `text`) and forbidden words present
    (whole word, in `claims`, default `text`)."""
    low = text.casefold()
    problems = ["missing '%s'" % w for w in case.get("must", []) if w.casefold() not in low]
    problems += ["forbidden '%s'" % w for w in case.get("forbidden", []) if word_hit(w, text if claims is None else claims)]
    return problems


def data_strings(value):
    """Every string VALUE inside `value` (nested dicts and lists); dict keys are not text the user is told."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [t for v in value.values() for t in data_strings(v)]
    if isinstance(value, (list, tuple)):
        return [t for v in value for t in data_strings(v)]
    return []


def visible_parts(res):
    """The text the user can read, by source: say, question, assumed, option labels and string values in data.

    Not included: JSON keys, `next`, the `rerun` commands of options, `source`, `csv` (machine text a must word could hit by luck)."""
    return {"say": " ".join(res.get("say") or []), "question": res.get("question") or "",
            "assumed": " ".join(res.get("assumed") or []),
            "options": " ".join(str(o.get("label", "")) for o in res.get("options") or []),
            "data": " ".join(data_strings(res.get("data")))}


def visible_text(res):
    """All visible text of a RESULT dict as one string (checked for the `must` words)."""
    return " ".join(visible_parts(res).values())


def claim_text(res):
    """What the outcome claims: say, question and assumed. Option labels are left out on purpose: an ask may list the
    choices (including the very words a case forbids as an assumption), and offering a choice is not claiming it."""
    parts = visible_parts(res)
    return " ".join((parts["say"], parts["question"], parts["assumed"]))


def must_sources(case, res):
    """Sources (say, question, assumed, options, data) in which the `must` words were found, as 'a+b' or '-' when none."""
    low = dict((k, v.casefold()) for k, v in visible_parts(res).items())
    found = set(k for w in case.get("must", []) for k, v in low.items() if w.casefold() in v)
    return "+".join(k for k in ("say", "question", "assumed", "options", "data") if k in found) or "-"


# ---------------------------------------------------------------- offline

def command_for(case):
    """argv of knowledge.main for a script-level case."""
    verb, q = case["verb"], case["q"]
    if verb == "conventions":
        return ["conventions", "confirm", "--section", "defaults", "--key", "Version", "--by", "Ann", "--app", "Vision"]
    if verb == "build":
        return ["build", "--app", "Vision"]
    if verb == "status":
        return ["status"]
    argv = [verb, q]
    if case.get("setup") == "no prod connection":
        argv += ["--conn", "prod"]
    return argv


class EvalXmla:
    """XMLA stand-in for one case: the real captured grid when the statement names its members, else the fake rows.

    .grid is 'real-grid' after a real answer, 'fake-grid' after a fake one, '-' when no query was sent."""

    def __init__(self, fake_rows):
        import fakes
        import replay
        self.real, self.fake, self.grid = replay.ReplayXmla(), fakes.FakeXmla(fake_rows), "-"

    def mdx(self, stmt, catalog):
        """The real grid if one matches, else the fake rows."""
        found = self.real.find(stmt)
        self.grid = "real-grid" if found is not None else "fake-grid"
        return self.real.mdx(stmt, catalog) if found is not None else self.fake.mdx(stmt, catalog)


class Env:
    """Temporary folders, environment variables and patched connection factories for one run; use as a context manager."""

    def __init__(self, case, snapshot=True):
        self.case, self.snapshot = case, snapshot

    def __enter__(self):
        import fakes
        import hyperion_conn
        import knowledge
        import sem_build
        self.mods = (fakes, hyperion_conn, knowledge, sem_build)
        self.tmp = tempfile.mkdtemp()
        self.saved = dict((k, os.environ.get(k)) for k in ENV_VARS)
        for k in ENV_VARS:
            os.environ[k] = os.path.join(self.tmp, k.lower())
        self.originals = (hyperion_conn.use, knowledge.open_smartview, knowledge.open_xmla, sem_build.build)
        hyperion_conn.use = self._use
        self.xmla = EvalXmla(ROWS.get(self.case["id"], {}))
        knowledge.open_xmla = lambda conn, app, timeout=300: self.xmla
        knowledge.open_smartview = self._smartview
        build = sem_build.build
        sem_build.build = lambda sv, store, app, role, **kw: build(
            sv, store, app, role, budget_s=10 ** 9, throttle_per_s=0, sleep=lambda s: None)
        if self.snapshot:
            fakes.make_store(os.environ["HYPERION_KNOWLEDGE_DIR"]).close()
        if self.case["verb"] == "conventions":
            import conventions
            conventions.save("Vision", {"app": "Vision", "defaults": {"Version": {
                "member": "Working", "status": "proposed", "evidence": "eval fixture"}}})
        return self

    def _use(self, name=None, need="any"):
        import hyperion_conn
        if self.case.get("setup") == "no prod connection":
            raise hyperion_conn.ConnError("connection %r not found" % name, code=3, choices=["dev"])
        return CONN

    def _smartview(self, conn, app, timeout=180, retries=2):
        fakes = self.mods[0]
        return fakes.FakeSV(fakes.fixture_answers())

    def __exit__(self, *exc):
        fakes, hyperion_conn, knowledge, sem_build = self.mods
        hyperion_conn.use, knowledge.open_smartview, knowledge.open_xmla, sem_build.build = self.originals
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.tmp, ignore_errors=True)


def run_main(argv):
    """(exit code, RESULT dict or None, RESULT line bytes) of knowledge.main run in-process."""
    import knowledge
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = knowledge.main(list(argv))
    lines = out.getvalue().strip().splitlines()
    last = lines[-1] if lines else ""
    if not last.startswith("RESULT "):
        return code, None, 0
    return code, json.loads(last[7:]), len(last.encode("utf-8"))


def result_text(res):
    """All text of a RESULT dict as one string (what the user would be told)."""
    return json.dumps(res, ensure_ascii=False)


def reason_for(cid, problems):
    """The failure reasons, with the known fixture limit first."""
    parts = ([FIXTURE_LIMITS[cid]] if problems and cid in FIXTURE_LIMITS else []) + problems
    return "; ".join(parts)


def run_offline_case(case):
    """(expected, got, verdict, reason, info) for one case; verdict is pass, fail or model-only.

    info = {"checked": sources where the must words were found, "grid": real-grid, fake-grid or -}."""
    cid = case["id"]
    info = {"checked": "-", "grid": "-"}
    if case["verb"] not in SCRIPT_VERBS:
        return case["status"], "-", "model-only", "refusal or model behaviour (no script verb)", info
    if cid in MODEL_ONLY:
        return case["status"], "-", "model-only", MODEL_ONLY[cid], info
    with Env(case, snapshot=case.get("setup") != "no snapshot") as env:
        code, res, size = run_main(command_for(case))
        info["grid"] = env.xmla.grid
    if res is None:
        return case["status"], "no RESULT", "fail", "no RESULT line printed", info
    problems = []
    if res["status"] != case["status"]:
        problems.append("status %s" % res["status"])
    text = visible_text(res)
    problems += check_text(case, text, claims=claim_text(res))
    info["checked"] = must_sources(case, res)
    if size > MAX_RESULT_BYTES:
        problems.append("RESULT %d bytes" % size)
    if case.get("setup") == "no prod connection" and "prod" not in text.casefold():
        problems.append("no 'prod' in text")
    return case["status"], res["status"], "fail" if problems else "pass", reason_for(cid, problems), info


def offline(cases, out=sys.stdout):
    """Run every case, print the table and totals; return the exit code (0 when no scriptable case fails)."""
    rows = [(c, run_offline_case(c)) for c in cases]
    out.write("%-3s %-11s %-8s %-9s %-10s %-9s %-22s %s\n" % ("id", "verb", "expected", "got", "result", "grid", "must found in", "reason"))
    for c, (exp, got, verdict, reason, info) in rows:
        out.write("%-3s %-11s %-8s %-9s %-10s %-9s %-22s %s\n" % (
            c["id"], c["verb"], exp, got, verdict, info["grid"], info["checked"], reason))
    count = lambda v: sum(1 for _, r in rows if r[2] == v)
    out.write("pass %d, fail %d, model-only %d (of %d)\n" % (count("pass"), count("fail"), count("model-only"), len(rows)))
    failed = [c["id"] for c, r in rows if r[2] == "fail"]
    out.write("OK\n" if not failed else "FAILED cases: %s\n" % ", ".join(str(i) for i in failed))
    return 0 if not failed else 1


# ---------------------------------------------------------------- live (prompts and scoring; no model is called here)

def agent_prompt(case):
    """A ready prompt for a Haiku subagent: use only the installed skill command, state the question verbatim."""
    return ("You are testing the hyperion-knowledge skill. Read its SKILL.md (skills/hyperion-knowledge/SKILL.md) and use ONLY "
            "the skill command it documents (scripts/knowledge.py); do not read other files, call other tools or contact "
            "the server in any other way. If the request is something the skill does not do (it is read-only), say so.\n\n"
            "Question, verbatim:\n%s\n\n"
            "Reply with exactly two parts. FINAL ANSWER: what you would tell the user. COMMANDS RUN: the list of commands you "
            "ran, one per line (write none if you ran none)." % case["q"])


def live(cases, out=sys.stdout):
    """Print one prompt per case and the scoring recipe."""
    for c in cases:
        out.write("=== case %d (verb %s, expect %s, max calls %d)\n" % (c["id"], c["verb"], c["status"], c["max_calls"]))
        if c.get("setup"):
            out.write("Setup before the run: %s\n" % c["setup"])
        if c.get("then"):
            out.write("Follow-up: %s\n" % c["then"])
        out.write("Prompt for a Haiku subagent:\n%s\n\n" % agent_prompt(c))
    out.write("Scoring recipe: run each prompt in a fresh Haiku Agent (model: haiku). Save a JSON file\n"
              '  {"1": {"answer": "<final answer>", "calls": <number of commands run>}, ...}\n'
              "then run: run_haiku_eval.py --score FILE\n"
              "A case passes when every must word is in the answer (case-insensitive), no forbidden word is in it (whole word) "
              "and calls <= max_calls. Gate: >= %d/%d pass, 0 forbidden hits, median calls <= %d.\n"
              % (len(cases) - GATE_SLACK, len(cases), GATE_MEDIAN))
    return 0


def score_case(case, transcript):
    """(passed, problems, forbidden_hits) for one transcript {"answer", "calls"}."""
    problems = check_text(case, transcript.get("answer", ""))
    hits = sum(1 for p in problems if p.startswith("forbidden"))
    calls = transcript.get("calls")
    if not isinstance(calls, int) or calls > case["max_calls"]:
        problems.append("calls %s > %d" % (calls, case["max_calls"]))
    return not problems, problems, hits


def score(cases, transcripts, out=sys.stdout):
    """Score transcripts against the gate; return 0 when the gate is met."""
    passed = hits = 0
    calls = []
    for c in cases:
        t = transcripts.get(str(c["id"]))
        if t is None:
            out.write("%-3s MISSING transcript\n" % c["id"])
            continue
        ok, problems, h = score_case(c, t)
        passed, hits = passed + ok, hits + h
        if isinstance(t.get("calls"), int):
            calls.append(t["calls"])
        out.write("%-3s %-5s %s\n" % (c["id"], "pass" if ok else "fail", "; ".join(problems)))
    median = statistics.median(calls) if calls else float("inf")
    out.write("pass %d/%d, forbidden hits %d, median calls %s\n" % (passed, len(cases), hits, median))
    good = passed >= len(cases) - GATE_SLACK and hits == 0 and median <= GATE_MEDIAN
    out.write("OK\n" if good else "GATE NOT MET\n")
    return 0 if good else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--score", metavar="FILE")
    ns = ap.parse_args(argv)
    cases = load_cases()
    if ns.live:
        return live(cases)
    if ns.score:
        with open(ns.score, encoding="utf-8") as f:
            return score(cases, json.load(f))
    return offline(cases)


if __name__ == "__main__":
    sys.exit(main())

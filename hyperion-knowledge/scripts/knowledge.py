"""CLI of the knowledge skill.

Contract: docs/contracts.md sections 9, 10 and 13.

    knowledge.py <verb> [question] [--conn NAME] [--app APP] [--more]
    verbs: value, explain, find, build, status, conventions confirm, daily (hook only), trace

Nothing here writes except the snapshot store (build), the log, the conventions file (conventions confirm), a CSV of a
big grid (value) and the daily stamp/lock files. The server is only read. The connections to the server are made by the
module-level factories open_smartview and open_xmla, which tests replace with fakes."""
import argparse
import datetime
import difflib
import json
import os
import re
import shlex
import sqlite3
import sys
import time

import _paths  # noqa: F401  puts the connection manager and the API clients on sys.path
import hyperion_conn
import answer
import conventions
import forms_text
import klog
import kstore
import rule_text
import sem_build
import sem_resolve
import sem_rules
import sem_text
import value_query
from hyperion_sv import SmartViewError, SmartViewConfigError
from hyperion_xmla import XmlaError, XmlaConfigError

VERBS = ("value", "explain", "find", "build", "status", "conventions", "daily", "trace")
NO_SOURCE = "Hyperion knowledge"
FIND_LIMIT, FIND_LIMIT_MORE = 10, 40
FIND_NOISE = frozenset("""about which word words match matches does what mention mentions mentioned sub variable variables
    var vars substitution use uses using used account accounts member members rule rules form forms smart list lists find
    all any with from that this these those""".split())
FIND_CHUNK = 8
DAILY_BUDGET_S = 15.0
DAILY_REQUEST_S = 5
DAILY_MAX_APPS = 5
DAILY_MAX_LINES = 4
DAILY_LOCK_WAIT_S = 1.0
DAILY_LOCK_STALE_S = 60
STALE_TEXT = {"outline": "the outline or a refresh job changed", "rules": "the business rules changed",
              "age": "it is older than 7 days", "no_build": "there is no finished build"}


# ---------------------------------------------------------------- connection factories (replaced in tests)

def open_smartview(conn_name, app, timeout=180, retries=2):
    """A logged-in Smart View client (read-only allow-list) with the application opened. The caller logs out.

    hyperion_conn.use() has already put URL, user and password into the environment."""
    sv = sem_build.GuardedSmartView(timeout=timeout, retries=retries)
    try:
        sv.connect()
        sv.open_application(app)
    except BaseException:
        _logout(sv)
        raise
    return sv


def open_xmla(conn_name, app, timeout=300):
    """An XMLA client (Provider Services). Nothing is sent until the first query."""
    from hyperion_xmla import Xmla
    return Xmla(timeout=timeout)


def _logout(sv):
    """Log out of a Smart View session; a failure here is never reported."""
    try:
        sv.logout()
    except Exception:
        pass


# ---------------------------------------------------------------- small helpers

class _UsageError(Exception):
    """Bad command line."""


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise _UsageError(message)


def _parse(args):
    """Parse the arguments (after --conn was removed); the free-text question is the remaining words joined by a space."""
    ap = _Parser(prog="knowledge.py", add_help=False)
    ap.add_argument("verb", choices=VERBS)
    ap.add_argument("words", nargs="*")
    ap.add_argument("--app")
    ap.add_argument("--more", action="store_true")
    ap.add_argument("--restart", action="store_true")
    ap.add_argument("--section")
    ap.add_argument("--key")
    ap.add_argument("--by")
    ns = ap.parse_args(args)
    ns.question = re.sub(r"[\r\n\x00]+", " ", " ".join(ns.words)).strip()      # a newline cannot be quoted safely
    return ns


def _source_text(label):
    """'DEV (connection dev-admin, role admin)' -> 'From DEV data (connection dev-admin, role admin)'."""
    m = re.match(r"^(\S+) \((.*)\)$", label or "")
    return "From %s data (%s)" % (m.group(1), m.group(2)) if m else "From %s" % label


def _quote(text):
    """The text as one command argument for bash (answer.quote_arg: POSIX single quotes on every OS)."""
    return answer.quote_arg(str(text))


def _rerun(ns, app=None):
    """Command arguments that repeat the verb with an application."""
    parts = [ns.verb] + ([_quote(ns.question)] if ns.question else [])
    if app:
        parts += ["--app", _quote(app)]
    return " ".join(parts)


def _script_path():
    """Absolute path of this script (the one the follow-up commands run)."""
    return os.path.abspath(__file__)


def _command(args):
    """A full runnable command line: running interpreter, absolute script path, then the quoted arguments."""
    return answer.full_command(args, _script_path())


def _split_bare(bare):
    """The words of a bare follow-up, split like a POSIX shell does (the modules quote with answer.quote_arg)."""
    return shlex.split(bare)


def _complete(bare, ns, conn_arg):
    """A bare follow-up ('build --app X') as a full command with the original --conn, --app and --more kept."""
    tokens = _split_bare(bare)
    for flag, value in (("--conn", conn_arg), ("--app", getattr(ns, "app", None))):
        if value and flag not in tokens:
            tokens += [flag, value]
    if getattr(ns, "more", False) and "--more" not in tokens:
        tokens.append("--more")
    return _command(tokens)


def _with_conn(outcome, ns, conn_arg):
    """Turn every next and rerun of an outcome into a complete command (interpreter, script, --conn, --app, --more).

    A follow-up that cannot be quoted safely (a newline or NUL in an argument) is not offered."""
    if outcome.get("next"):
        try:
            outcome["next"] = _complete(outcome["next"], ns, conn_arg)
        except ValueError:
            outcome["next"] = None
    if outcome.get("options"):
        kept = []
        for option in outcome["options"]:
            try:
                kept.append(dict(option, rerun=_complete(option["rerun"], ns, conn_arg)))
            except ValueError:
                continue
        if kept:
            outcome["options"] = kept
        else:
            outcome = answer.stop(outcome["source"], list(outcome["say"])[:5] + [
                "No follow-up command can be offered for this question; ask it again in other words."])
    return outcome


def _flat_members(outcome):
    """The member names of the outcome's data (for the log; never values)."""
    members = (outcome.get("data") or {}).get("members")
    if isinstance(members, dict):
        return [str(n) for names in members.values() for n in (names if isinstance(names, list) else [names])]
    return []


def _transport_errors():
    return (SmartViewError, XmlaError, OSError)


def _error_outcome(source, exc):
    """A stop outcome with a ready sentence for an error; never a traceback."""
    if isinstance(exc, hyperion_conn.ConnError):
        say = [str(exc)]
        choices = (getattr(exc, "extra", None) or {}).get("choices")
        if choices:
            say.append("Choices: %s." % ", ".join(choices))
        return answer.stop(source, say, code=exc.code if exc.code in (2, 3) else 2)
    if isinstance(exc, (SmartViewConfigError, XmlaConfigError)):
        return answer.stop(source, ["The connection is not set up completely: %s" % str(exc)[:200]], code=2)
    if isinstance(exc, _transport_errors()):
        return answer.stop(source, ["The Hyperion server could not be read (%s). Nothing was changed. "
                                    "Try again later or test the connection with the hyperion-connections skill."
                                    % str(exc)[:160]], code=4)
    return answer.stop(source, ["Something unexpected went wrong (%s: %s). Nothing was changed."
                                % (type(exc).__name__, str(exc)[:160])], code=2)


def _snapshot_apps(conn):
    """Application names that have a snapshot file for this connection."""
    folder = os.path.dirname(kstore.db_path(conn, "x"))
    if not os.path.isdir(folder):
        return []
    return sorted(f[:-3] for f in os.listdir(folder) if f.endswith(".db") and _has_ok_build(os.path.join(folder, f)))


def _has_ok_build(path):
    """True when the snapshot file holds a finished (ok) build; an empty or unfinished file is not a snapshot."""
    try:
        conn = sqlite3.connect("file:%s?mode=ro" % path.replace("\\", "/").replace("?", "%3f").replace("#", "%23"),
                               uri=True)
        try:
            return conn.execute("SELECT 1 FROM builds WHERE status='ok' LIMIT 1").fetchone() is not None
        finally:
            conn.close()
    except sqlite3.Error:
        return False


def _pick_app(ns, conn, source):
    """(app, None) or (None, outcome) when the application is unknown or must be chosen."""
    if ns.app:
        return ns.app, None
    apps = _snapshot_apps(conn)
    if len(apps) == 1:
        return apps[0], None
    if not apps:
        template = _command(["build", "--conn", conn, "--app", "NAME"])
        return None, answer.stop(source, ["There is no snapshot yet and no application was named.",
                                          "Ask the user for the application name, then run: %s" % template], code=2)
    options = [{"label": a, "rerun": _rerun(ns, app=a)} for a in apps]
    return None, answer.ask(source, "Which application do you mean?", options)


def _open_snapshot(conn, app, source):
    """(store, None) when the snapshot has an active build, else (None, stop outcome with next=build)."""
    path = kstore.db_path(conn, app)
    nxt = "build --app %s" % _quote(app)
    if not os.path.exists(path):
        return None, answer.stop(source, ["There is no snapshot of %s yet. Build it first." % app], next_cmd=nxt)
    store = kstore.Store.open(conn, app)
    if not store.schema_ok():
        store.close()
        return None, answer.stop(source, ["The snapshot of %s was made by another version. Build it again." % app],
                                 next_cmd=nxt)
    if store.active_build() is None:
        running = store.resume() is not None
        store.close()
        say = "The snapshot of %s is not finished." % app if running else "There is no finished snapshot of %s yet." % app
        return None, answer.stop(source, [say + " Run the build."], next_cmd=nxt, code=0 if running else 3)
    return store, None


# ---------------------------------------------------------------- environment word in the question

ENV_WORDS = {"prod": "prod", "production": "prod", "test": "test", "uat": "test", "dev": "dev", "development": "dev"}
_QUOTED = re.compile(r"""(?<![\w])"[^"]*"|(?<![\w])'[^']*'(?![\w])""")
_ENV_WORD = re.compile(r"(?<![\w])(%s)(?![\w])" % "|".join(sorted(ENV_WORDS, key=len, reverse=True)), re.I)


def _env_in_question(question):
    """(environments named as whole words outside quotes, in order; the question without those words)."""
    found, parts, last = [], [], 0
    for quoted in list(_QUOTED.finditer(question)) + [None]:
        plain = question[last:quoted.start() if quoted else len(question)]
        for m in _ENV_WORD.finditer(plain):
            if ENV_WORDS[m.group(1).lower()] not in found:
                found.append(ENV_WORDS[m.group(1).lower()])
        parts.append(_ENV_WORD.sub(" ", plain))
        if quoted:
            parts.append(quoted.group(0))
            last = quoted.end()
    return found, re.sub(r"\s+", " ", "".join(parts)).strip()


def _stop_env(say):
    return answer.stop(NO_SOURCE, [say], code=3)


def _apply_env_word(ns, conn_arg):
    """(connection argument, stop outcome or None): a question that names an environment is answered from that one only.

    The environment word is removed from ns.question so it never becomes a member match."""
    if ns.verb not in ("value", "explain", "find", "trace") or not ns.question:
        return conn_arg, None
    envs, cleaned = _env_in_question(ns.question)
    if not envs:
        return conn_arg, None
    if len(envs) > 1:
        return conn_arg, _stop_env("The question names several environments (%s); ask about one."
                                   % ", ".join(e.upper() for e in envs))
    env = envs[0]
    try:
        store = hyperion_conn.load()
    except Exception as exc:
        return conn_arg, _error_outcome(NO_SOURCE, exc)
    conns = store.get("connections") or {}
    try:
        chosen = hyperion_conn.find(store, conn_arg)
    except hyperion_conn.ConnError:
        chosen = None
    have = (conns.get(chosen) or {}).get("env") if chosen else None
    if conn_arg:
        if have and have != env:
            return conn_arg, _stop_env("The question names %s but --conn %s is a %s connection. Use one environment: "
                                       "drop --conn or name a %s connection." % (env.upper(), conn_arg, have.upper(),
                                                                                env.upper()))
        ns.question = cleaned
        return conn_arg, None
    if have == env:
        ns.question = cleaned
        return None, None
    if not [n for n, c in conns.items() if c.get("env") == env]:
        other = "DEV" if env == "prod" else "Other environments'"
        return None, _stop_env("The question names %s, but there is no %s connection. Add one with the "
                               "hyperion-connections skill; %s data is not used for a %s question."
                               % (env.upper(), env, other, env.upper()))
    ns.question = cleaned
    return env, None


# ---------------------------------------------------------------- dispatcher

def main(argv=None):
    """Run one command; print the RESULT line (or the daily lines) and return the exit code."""
    args = list(sys.argv[1:] if argv is None else argv)
    conn_arg = hyperion_conn.take_conn_arg(args)
    started = time.monotonic()
    try:
        ns = _parse(args)
    except _UsageError as exc:
        return answer.emit(answer.stop(NO_SOURCE, ["Bad command line: %s. Verbs: %s." % (exc, ", ".join(VERBS))], code=2))
    if ns.verb == "daily":
        code = daily(conn_arg)
        klog.log({"verb": "daily", "q": "", "members": [], "status": "ok", "ms": _ms(started), "code": code})
        return code
    try:
        conn_arg, outcome = _apply_env_word(ns, conn_arg)
        if outcome is None:
            outcome = _run(ns, conn_arg)
    except Exception as exc:                                  # never a traceback
        outcome = _error_outcome(NO_SOURCE, exc)
    outcome = _with_conn(outcome, ns, conn_arg)
    code = answer.emit(outcome, ns.more)
    klog.log({"verb": ns.verb, "q": ns.question, "members": _flat_members(outcome), "status": outcome["status"],
              "ms": _ms(started), "code": code})
    return code


def _ms(started):
    return int((time.monotonic() - started) * 1000)


def _run(ns, conn_arg):
    """The outcome of one verb (usage checks first, then the connection)."""
    if ns.verb == "conventions":
        usage = _confirm_usage(ns)
        if usage is not None:
            return usage
    elif ns.verb in ("value", "explain", "find", "trace") and not ns.question:
        return answer.stop(NO_SOURCE, ["%s needs the question as one quoted argument." % ns.verb], code=2)
    try:
        name, public, label = hyperion_conn.use(conn_arg, need="data")
    except hyperion_conn.ConnError as exc:
        return _error_outcome(NO_SOURCE, exc)
    source = _source_text(label)
    try:
        return _with_connection(ns, name, public, source)
    except Exception as exc:
        return _error_outcome(source, exc)


def _with_connection(ns, name, public, source):
    """Pick the application, then run the verb."""
    app, early = _pick_app(ns, name, source)
    if early is not None:
        return early
    if ns.verb == "build":
        return _build(name, app, public, ns.restart)
    store, early = _open_snapshot(name, app, source)
    if early is not None:
        return early
    try:
        conv = conventions.load(app, env=public.get("env"))
        if ns.verb == "value":
            return value_query.run_value(ns.question, open_xmla(name, app), store, conv, source)
        if ns.verb == "explain":
            return _explain(ns, store, conv, source)
        if ns.verb == "find":
            return _find(ns, store, conv, source)
        if ns.verb == "trace":
            return _trace(ns, store, conv, source)
        if ns.verb == "status":
            return _status(name, app, store, source, conv)
        return _confirm(ns, app, source)
    finally:
        store.close()


# ---------------------------------------------------------------- conventions confirm

def _confirm_usage(ns):
    """A usage stop for 'conventions' without the confirm form, or without --section, --key or a non-empty --by."""
    if ns.words != ["confirm"]:
        return answer.stop(NO_SOURCE, ["Usage: conventions confirm --section S --key K --by NAME."], code=2)
    if not (ns.by or "").strip():
        return answer.stop(NO_SOURCE, ["Confirming needs the name of the person who confirms: add --by NAME. "
                                       "Nothing was confirmed."], code=2)
    if not ns.section or not ns.key:
        return answer.stop(NO_SOURCE, ["Usage: conventions confirm --section S --key K --by NAME."], code=2)
    if ns.section not in conventions.ENTRY_SECTIONS:
        return answer.stop(NO_SOURCE, ["Section '%s' cannot be confirmed; confirmable sections are %s. Nothing was confirmed."
                                       % (ns.section, ", ".join(conventions.ENTRY_SECTIONS))], code=2)
    return None


def _confirm(ns, app, source):
    """Confirm exactly one existing convention entry."""
    try:
        conventions.confirm(app, ns.section, ns.key, ns.by)
    except conventions.SectionNotConfirmable as exc:
        return answer.stop(source, [str(exc) + " Nothing was confirmed."], code=2)
    except KeyError:
        return answer.stop(source, ["There is no entry %s.%s in the conventions of %s, nothing was confirmed."
                                    % (ns.section, ns.key, app)])
    except ValueError as exc:
        return answer.stop(source, [str(exc)], code=2)
    return answer.ok(source, ["Confirmed %s.%s of %s by %s." % (ns.section, ns.key, app, ns.by.strip())])


# ---------------------------------------------------------------- build

def _open_for_build(name, app, restart):
    """The store to build into: a fresh file when the old one has another schema; an unfinished build is failed on restart."""
    store = kstore.Store.open(name, app)
    if not store.schema_ok():
        store.close()
        _remove_db(kstore.db_path(name, app))
        store = kstore.Store.open(name, app)
    if restart:
        running = store.resume()
        if running is not None:
            store.fail_build(running[0], "restarted by the user")
    return store


def _remove_db(path):
    """Delete a snapshot file with its WAL side files; a missing file is fine."""
    for suffix in ("", "-wal", "-shm"):
        try:
            os.remove(path + suffix)
        except OSError:
            pass


def _is_empty_snapshot(store):
    """True when no build finished and no running build ever committed a unit of work."""
    if store.active_build() is not None:
        return False
    initial = json.dumps({"stage": "dims", "cursor": {}})
    row = store.conn.execute("SELECT 1 FROM builds WHERE status='running' AND state IS NOT ? LIMIT 1",
                             (initial,)).fetchone()
    return row is None


BUILD_BUDGET_S = 60            # one build call, connecting included, stays well inside the 120 s tool limit


def _build(name, app, public, restart=False):
    """Build or continue the snapshot; the session is always logged out.

    The store is opened only after the connection works. Everything that changes the file (a schema reset, --restart,
    deleting a file left with no finished build and no progress) happens while this process holds the build lock; a
    second build gets a stop and touches nothing. Build requests are not retried: a failed unit is resumed next time."""
    started = time.monotonic()
    role = public.get("role") or "user"
    sv = open_smartview(name, app, timeout=sem_build.REQUEST_TIMEOUT_S, retries=0)
    try:
        path = kstore.db_path(name, app)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        lock = sem_build.BuildLock(path + ".lock")
        if not lock.acquire():
            return sem_build.busy_outcome("%s snapshot build (connection %s, role %s)" % (app, name, role), app)
        try:
            with sem_build.handed_lock(lock):
                return _build_locked(sv, name, app, role, restart, started)
        finally:
            lock.release()
    finally:
        _logout(sv)


def _build_locked(sv, name, app, role, restart, started):
    """Reset, restart, build, propose conventions and clean up, with the build lock held."""
    store = _open_for_build(name, app, restart)
    try:
        budget = max(BUILD_BUDGET_S - (time.monotonic() - started), 0)
        outcome = sem_build.build(sv, store, app, role, budget_s=budget)
        if outcome.get("status") == "ok":
            _propose_conventions(app, store, outcome)
        return outcome
    finally:
        empty = _is_empty_snapshot(store)
        store.close()
        if empty:
            _remove_db(kstore.db_path(name, app))


def _propose_conventions(app, store, outcome):
    """After a finished build: write proposed conventions when the application has no conventions file yet.

    Only `proposed` entries are written (conventions.propose never confirms); an existing file is never touched."""
    path = conventions._path(app)
    if os.path.exists(path):
        return
    try:
        conventions.save(app, conventions.propose(store, conventions.load(app)))
    except (OSError, ValueError) as exc:
        note = "No conventions file was written (%s)." % str(exc)[:120]
    else:
        note = "Proposed conventions written to %s; nothing is confirmed until the owner confirms it." % path
    outcome["say"] = list(outcome["say"])[:answer.MAX_SAY - 1] + [note]


# ---------------------------------------------------------------- live signals, status

def _last_refresh(jobs):
    """End time of the newest cube refresh job, or None."""
    ends = [j.get("endTime") or j.get("startTime") or "" for j in jobs if "refresh" in (j.get("jobType") or "").casefold()]
    return max(ends) if ends and max(ends) else None


def _mono():
    """The clock of the daily budget (tests replace it)."""
    return time.monotonic()


class _OutOfTime(Exception):
    """The daily budget is used up."""


def _arm(sv, deadline):
    """Before a request: refuse when the deadline passed, else limit its timeout to min(5, remaining) seconds."""
    if deadline is None:
        return
    remaining = deadline - _mono()
    if remaining <= 0:
        raise _OutOfTime()
    sv.timeout = min(DAILY_REQUEST_S, remaining)


def live_signals(sv, store, with_rules=False, deadline=None):
    """(signals, skipped): the current outline stamps, last refresh job and (optionally) rule hash read from the server.

    A signal that cannot be read is left None and named in `skipped`."""
    signals = {"outline_stamp": {}, "last_refresh_job": None, "rule_hash": None}
    skipped = []
    steps = [("outline", _read_outline), ("refresh jobs", _read_jobs)]
    if with_rules:
        steps.append(("rules", _read_rules))
    for label, step in steps:
        if deadline is not None and _mono() > deadline:
            skipped.append(label)
            continue
        try:
            step(sv, store, signals, deadline)
        except (SmartViewError, _OutOfTime):
            skipped.append(label)
    return signals, skipped


def _read_outline(sv, store, signals, deadline=None):
    for cube in store.cubes():
        _arm(sv, deadline)
        sv.open_cube(cube)
        _arm(sv, deadline)
        signals["outline_stamp"][cube] = sv.outline(cube)["timestamp"] or ""


def _read_jobs(sv, store, signals, deadline=None):
    _arm(sv, deadline)
    signals["last_refresh_job"] = _last_refresh(sv.jobs())


def _read_rules(sv, store, signals, deadline=None):
    _arm(sv, deadline)
    repo = sem_build.parse_hbr(sv.export_rule_repository())
    rows = sem_build.repository_rules(repo, set(c.casefold() for c in store.cubes()))
    signals["rule_hash"] = sem_build.rules_signature(rows)


def _unconfirmed_defaults(store, conv):
    """Number of Scenario/Version/Year dimensions (by type, over all cubes) without a confirmed default."""
    dims = sorted(set(d["dim"] for c in store.cubes() for d in store.dims(c) if d["type"] in conventions.DIM_TYPES))
    defaults = conv.get("defaults") or {}
    return len([d for d in dims if not conventions.is_confirmed(defaults.get(d))])


def _status(name, app, store, source, conv=None):
    """Is the snapshot there, how old, and is it stale (live signals when the server answers)."""
    build = store.active_build()
    counts = build.get("counts") or {}
    finished = datetime.datetime.strptime(build["finished"], kstore.ISO)
    days = (datetime.datetime.now() - finished).days
    say = ["Snapshot of %s: built %s (%d day%s ago), %d members, %d vocabulary entries, %d rules."
           % (app, finished.strftime("%Y-%m-%d %H:%M"), days, "" if days == 1 else "s", counts.get("members", 0),
              counts.get("vocab", 0), counts.get("rules", 0))]
    signals, skipped, sv = {}, [], None
    try:
        sv = open_smartview(name, app, timeout=30, retries=1)
        signals, skipped = live_signals(sv, store, with_rules=True)
        if skipped:
            say.append("These live checks were skipped: %s." % ", ".join(skipped))
    except _transport_errors() as exc:
        skipped = ["outline", "refresh jobs", "rules"]
        say.append("The live check was skipped because the server did not answer (%s); only the age was checked."
                   % str(exc)[:120])
    finally:
        if sv is not None:
            _logout(sv)
    reasons = kstore.staleness(build, signals)
    open_defaults = _unconfirmed_defaults(store, conv or {})
    if open_defaults:
        say.append("Conventions: %d of the Scenario/Version/Year defaults are not confirmed, so value questions must "
                   "name them until the owner confirms them." % open_defaults)
    out = answer.ok(source, say, data={"stale": reasons, "built": build["finished"], "skipped": skipped,
                                       "unconfirmed_defaults": open_defaults})
    if reasons:
        why = "; ".join(STALE_TEXT.get(r, r) for r in reasons)
        out["say"].append("It is stale: %s. Run: %s" % (why, _command(["build", "--conn", name, "--app", app])))
        out["next"] = "build --app %s" % _quote(app)
    elif len(skipped) >= 3 or {"outline", "refresh jobs", "rules"} <= set(skipped):
        out["say"].append("Only the age was checked: it is not older than 7 days.")
    else:
        out["say"].append("It is fresh.")
    return out


# ---------------------------------------------------------------- explain

def _quoted_pieces(text):
    return [a or b for a, b in re.findall(r"'([^']+)'|\"([^\"]+)\"", text)]


def _rule_in_text(text, store):
    """The rule or rule-set name the question is about: quoted, mentioned with 'rule', or the whole question."""
    norm = sem_text.normalize(text)
    names = sorted((r.get("name") or "" for r in store.rules()), key=len, reverse=True)
    mentions_rule = bool(re.search(r"\brule", norm))
    quoted = [sem_text.normalize(p) for p in _quoted_pieces(text)]
    bare = re.sub(r"[?.!]+$", "", norm).strip()
    for rule_name in names:
        low = sem_text.normalize(rule_name)
        if low and (low in quoted or bare == low or (mentions_rule and low in norm)):
            return rule_name
    return None


def _smart_list_in_text(text, store):
    """The Smart List the question names ('smart list' in the question, or the bare name)."""
    norm = sem_text.normalize(text)
    bare = re.sub(r"[?.!]+$", "", norm).strip()
    for lst in sorted(store.smart_lists(), key=lambda s: -len(s["name"])):
        low = sem_text.normalize(lst["name"])
        if low and (bare == low or ("smart list" in norm and re.search(r"(?<!\w)%s(?!\w)" % re.escape(low), norm))):
            return lst
    return None


FORM_FILLER = frozenset("what whats is are on in of the a an show shows shown form forms composite me tell about".split())


def _form_in_text(text, store):
    """The form the question names: quoted, the whole question, or mentioned with 'form'; a near spelling needs 'form' too."""
    forms = [f["form"] for f in store.forms()]
    if not forms:
        return None
    norm = sem_text.normalize(text)
    quoted = [sem_text.normalize(p) for p in _quoted_pieces(text)]
    bare = re.sub(r"[?.!]+$", "", norm).strip()
    form_word = bool(re.search(r"\b(form|forms|composite)\b", norm))
    for name in sorted(forms, key=len, reverse=True):
        low = sem_text.normalize(name)
        if low and (low in quoted or bare == low or (form_word and re.search(r"(?<!\w)%s(?!\w)" % re.escape(low), norm))):
            return name
    if not form_word:
        return None
    core = " ".join(w for w in re.findall(r"[\w&-]+", bare) if w not in FORM_FILLER)
    lows = dict((sem_text.normalize(n), n) for n in forms)
    near = difflib.get_close_matches(core, list(lows), n=1, cutoff=0.8) if core else []
    return lows[near[0]] if near else None


def _ask_rule_or_form(source, rule, form):
    """Ask which one is meant when a rule and a form carry the same name."""
    options = [{"label": "The rule %s" % rule, "rerun": "explain %s" % _quote("rule " + rule)},
               {"label": "The form %s" % form, "rerun": "explain %s" % _quote("form " + form)}]
    return answer.ask(source, "'%s' is both a rule and a form. Which one?" % rule, options)


def _explain_form_outcome(form, store, source):
    found = forms_text.describe_form(form, store)
    say = found["say"]
    if len(say) > answer.MAX_SAY:
        say = say[:answer.MAX_SAY - 1] + say[-1:]
    return answer.ok(source, say, data={"form": found["data"].get("name", form)})


def _explain(ns, store, conv, source):
    """Explain a rule or rule set, a form, a Smart List or a member."""
    rule = _rule_in_text(ns.question, store)
    form = _form_in_text(ns.question, store)
    if rule and form and rule.casefold() == form.casefold():
        norm = sem_text.normalize(ns.question)
        rule_word, form_word = bool(re.search(r"\brule", norm)), bool(re.search(r"\b(form|forms|composite)\b", norm))
        if rule_word == form_word:
            return _ask_rule_or_form(source, rule, form)
        if form_word:
            rule = None
    if rule:
        found = rule_text.describe_rule(rule, store)
        return answer.ok(source, found["say"][:6], data={"rule": rule})
    if form:
        return _explain_form_outcome(form, store, source)
    smart = _smart_list_in_text(ns.question, store)
    if smart:
        return _explain_smart_list(smart, source)
    return _explain_member(ns, store, conv, source)


def _explain_smart_list(lst, source):
    entries = lst["entries"]
    shown = ["%s (name %s, value %s)" % (e.get("label") or e.get("name"), e.get("name"), e.get("value"))
             for e in entries[:12]]
    say = ["Smart List %s has %d entr%s." % (lst["name"], len(entries), "y" if len(entries) == 1 else "ies")]
    if shown:
        say.append("Entries: %s%s." % ("; ".join(shown), " and more" if len(entries) > 12 else ""))
    say.append("Cells show the label; the stored value is the number.")
    return answer.ok(source, say, data={"smart_list": lst["name"]})


def _explain_member(ns, store, conv, source):
    found = sem_resolve.resolve_cubes(ns.question, store, conv)
    if found["split"]:
        return value_query.cube_ask(source, ns.question, "explain", found["split"], store)
    cube, resolved = found["cube"], found["resolved"]
    if resolved["ambiguous"]:
        return _ask_which(source, resolved, resolved["ambiguous"][0])
    picks = [(dim, m) for dim, names in resolved["members"].items() for m in names]
    if not picks:
        for phrase, cands in resolved["candidates"].items():
            if cands:
                return _ask_which(source, resolved, phrase)
        return answer.stop(source, ["Nothing in the snapshot matches '%s'. Try find with other words." % ns.question])
    say = []
    for dim, member in picks[:2]:
        say += _member_sentences(store, cube, dim, member)
    return answer.ok(source, say[:6], assumed=resolved["assumed"], data={"members": resolved["members"]})


def _ask_which(source, resolved, phrase):
    cands = resolved["candidates"].get(phrase, [])[:5]
    if not cands:
        return answer.stop(source, ["'%s' is ambiguous but no candidates were kept." % phrase])
    options = [{"label": "%s (%s: %s)" % (c["member"], c["dim"], c["label"]),
                "rerun": "explain %s" % _quote(c["member"])} for c in cands]
    return answer.ask(source, "'%s' could mean several things. Which one?" % phrase, options)


def _vocab_texts(store, cube, dim, member):
    """(label, aliases, descriptions) from the vocabulary of one member (descriptions from EnumMembersForDimForCube)."""
    label, aliases, desc = None, [], []
    for row in store.vocab(cube=cube, dim=dim):
        if row["member"] != member:
            continue
        kind, text = row["kind"], row["text"]
        if kind.startswith("label:") and label is None:
            label = text
        elif kind.startswith("alias:") and text not in aliases:
            aliases.append(text)
        elif kind == "description" and text not in desc:
            desc.append(text)
    return label, aliases, desc


def _member_sentences(store, cube, dim, member):
    """Plain sentences about one member from the snapshot: label, place in the outline, properties, aliases."""
    props = store.props(cube, dim, member) or {}
    label, aliases, desc = _vocab_texts(store, cube, dim, member)
    row = next((m for m in store.members(cube, dim) if m["name"] == member), {})
    head = "%s is a member of the %s dimension" % (member, dim)
    if label:
        head += " and means '%s'" % label
    if row.get("parent"):
        head += "; its parent is %s" % row["parent"]
    say = [head + "."]
    facts = []
    for key, text in (("PlanningAccountType", "account type"), ("TimeBalance", "time balance"),
                      ("ExchangeRate", "exchange rate type"), ("VarianceReporting", "variance reporting")):
        if props.get(key) not in (None, "", "None"):
            facts.append("%s %s" % (text, props[key]))
    if facts:
        say.append("Properties: %s." % ", ".join(facts))
    say += sem_rules.notes(props, [], [], label or member)["say"][:2]
    if aliases:
        say.append("Aliases: %s." % "; ".join(aliases[:4]))
    if desc:
        say.append("Description: %s." % desc[0])
    return say


# ---------------------------------------------------------------- find

def _find_words(question):
    """Search words: the normalized question without filler and generic nouns (all words when nothing else is left)."""
    words = re.findall(r"&?\w+", sem_text.normalize(question))
    useful = [w for w in words if w not in sem_text.STOPWORDS and w.lstrip("&") not in FIND_NOISE]
    return useful or [w for w in words if w not in sem_text.STOPWORDS] or words


def _stem(word):
    word = word.lstrip("&")
    return word[:-1] if len(word) > 4 and word.endswith("s") else word


def _score(norm, word):
    """3 exact, 2 word start, 1 substring, 0 none."""
    stem = _stem(word)
    if norm == word or norm == stem:
        return 3
    if re.search(r"(?<!\w)%s" % re.escape(stem), norm):
        return 2
    return 1 if stem in norm else 0


def _scorer(words):
    """A function norm -> [score per word] equal to `_score`, with the patterns compiled once."""
    items = [(w, _stem(w), re.compile(r"(?<!\w)%s" % re.escape(_stem(w)))) for w in words]

    def scores(norm):
        out = []
        for word, stem, start in items:
            if norm == word or norm == stem:
                out.append(3)
            elif start.search(norm):
                out.append(2)
            else:
                out.append(1 if stem in norm else 0)
        return out
    return scores


def _like_escape(text):
    """Text safe inside a LIKE pattern that uses ESCAPE backslash."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _like_any(column, stems):
    """(SQL, params): the column contains any of the stems (LIKE, escaped)."""
    sql = " OR ".join("%s LIKE ? ESCAPE '\\'" % column for _s in stems)
    return "(%s)" % sql, ["%" + _like_escape(s) + "%" for s in stems]


def _find_members(store, words):
    """Members whose vocabulary contains the words: [(score, dim, member, text, kind)] best first."""
    bid = store._active_id()
    stems = [_stem(w) for w in words]
    if bid is None or not stems:
        return []
    cond, params = _like_any("norm", stems)
    cur = store.conn.cursor()
    cur.row_factory = None
    rows = cur.execute("SELECT dim, member, kind, text, norm FROM vocab WHERE build=? AND " + cond +
                       " ORDER BY rowid", [bid] + params)
    best = {}
    score_of = _scorer(words)
    for dim, member, kind, text, norm in rows:
        scores = score_of(norm)
        if not any(scores):
            continue
        total = sum(scores) + (2 if all(scores) else 0)
        key = (dim, member)
        if key not in best or total > best[key][0]:
            best[key] = (total, dim, member, text, kind)
    return sorted(best.values(), key=lambda x: (-x[0], x[1], x[2]))


def _rule_rows(store, words):
    """Rules (name, script) that can match the words: filtered in SQL by name and by script text (all rules when a word is not ASCII)."""
    bid = store._active_id()
    if bid is None:
        return []
    sql = "SELECT name, json FROM rules WHERE build=?"
    params = [bid]
    if all(w.isascii() for w in words):
        by_name, p1 = _like_any("name", [_stem(w) for w in words])
        by_text = " AND ".join("json LIKE ? ESCAPE '\\'" for _w in words)
        sql += " AND (%s OR (%s))" % (by_name, by_text)
        params += p1 + ["%" + _like_escape(w.lstrip("&")) + "%" for w in words]
    out = []
    for r in store.conn.execute(sql + " ORDER BY rowid", params):
        try:
            extra = json.loads(r["json"]) if r["json"] else {}
        except ValueError:
            extra = {}
        out.append((r["name"], extra.get("script")))
    return out


def _find_rules(store, words, shown):
    """Rules whose name has a word, or whose script has every word (a sub-variable such as &CurYr): [(name, why)]."""
    out = []
    if not words:
        return out
    for rule_name, rule_script in _rule_rows(store, words):
        name = (rule_name or "").casefold()
        script = (rule_script or "").casefold()
        if any(_stem(w) in name for w in words):
            out.append((rule_name, "the name matches"))
        elif script and all(w.lstrip("&") in script for w in words):
            out.append((rule_name, "the script mentions %s" % ", ".join(shown)))
    return out


def _find_forms(store, words):
    """Forms used by the rules of the snapshot whose name has a word."""
    bid = store._active_id()
    if bid is None:
        return []
    rows = store.conn.execute("SELECT DISTINCT form FROM rule_forms WHERE build=? AND rule_name IN "
                              "(SELECT name FROM rules WHERE build=?)", (bid, bid))
    return sorted(f for f in set(r[0] for r in rows) if any(_stem(w) in f.casefold() for w in words))


def _chunks(items, size):
    return [items[i:i + size] for i in range(0, len(items), size)]


def _forms_for(store, words, members, rule_forms):
    """Forms to list: those of the rules, forms whose name has a word, and forms whose axes hold a matched member."""
    names = set(rule_forms)
    for row in store.forms():
        if any(_stem(w) in row["form"].casefold() for w in words):
            names.add(row["form"])
    for _score_, dim, member, _t, _k in members:
        for hit in store.forms_with_member(dim, member):
            names.add(hit["form"])
    return sorted(names)


def _find(ns, store, conv, source):
    """Candidate members, rules and forms for some words."""
    limit = FIND_LIMIT_MORE if ns.more else FIND_LIMIT
    words = _find_words(ns.question)
    if not words:
        return answer.stop(source, ["Nothing in the snapshot matches '%s'. Try other words, or English business terms."
                                    % ns.question])
    members = _find_members(store, words)
    resolved = sem_resolve.resolve(ns.question, store, conv)
    seen = set((m[1], m[2]) for m in members)
    for cands in resolved["candidates"].values():
        for c in cands:
            if (c["dim"], c["member"]) not in seen:
                members.append((0, c["dim"], c["member"], c.get("label") or c["member"], c.get("matched_on") or "similar"))
                seen.add((c["dim"], c["member"]))
    original = dict((w.casefold(), w) for w in re.findall(r"&?\w+", ns.question))
    rules = _find_rules(store, words, [original.get(w, w) for w in words])
    forms = _find_forms(store, words)
    forms = _forms_for(store, words, members[:limit], forms)
    if not (members or rules or forms):
        return answer.stop(source, ["Nothing in the snapshot matches '%s'. Try other words, or English business terms."
                                    % ns.question])
    members, rules, forms = members[:limit], rules[:limit], forms[:limit]
    say = ["Found %d member%s, %d rule%s and %d form%s for '%s'."
           % (len(members), "" if len(members) == 1 else "s", len(rules), "" if len(rules) == 1 else "s",
              len(forms), "" if len(forms) == 1 else "s", " ".join(words))]
    for chunk in _chunks(["%s %s (%s)" % (m[1], m[2], m[3]) for m in members], FIND_CHUNK)[:3]:
        say.append("Members: %s." % "; ".join(chunk))
    if rules:
        say.append("Rules: %s." % "; ".join("%s (%s)" % r for r in rules))
    if forms:
        say.append("Forms: %s." % "; ".join(forms))
    grouped = {}
    for _s, dim, member, _t, _k in members:
        grouped.setdefault(dim, []).append(member)
    return answer.ok(source, say[:6], data={"members": grouped, "rules": [r[0] for r in rules], "forms": forms})


# ---------------------------------------------------------------- trace

TRACE_EDGES, TRACE_EDGES_MORE = 20, 60
TRACE_MEMBERS = 3


def _trace_ask(source, question, store, cube, resolved):
    """The ask for a trace question that named nothing: unmatched words first, then ambiguous phrases."""
    sentences, options = [], []
    unmatched = resolved["unmatched"]
    if unmatched:
        sentences.append("I could not match %s." % value_query._join_words(["'%s'" % w for w in unmatched]))
        for word in unmatched:
            for label, member in value_query._suggest(store, cube, word):
                options.append((label, value_query._replace_phrase(question, word, value_query._as_word(member))))
            options.append(("Ignore '%s'" % word, value_query._replace_phrase(question, word, "")))
    elif resolved["ambiguous"]:
        phrase = resolved["ambiguous"][0]
        for c in resolved["candidates"].get(phrase, [])[:4]:
            new = value_query._replace_phrase(question, phrase, value_query._as_word(c["member"]))
            options.append(("%s (%s: %s)" % (c["member"], c["dim"], c["label"]), new))
        sentences.append("'%s' could mean several things." % phrase)
    options = [{"label": label, "rerun": "trace %s" % _quote(new)} for label, new in options if new.strip()][:5]
    if not options:                                       # an option whose question is empty would lead nowhere
        return answer.stop(source, ["Nothing in the snapshot matches '%s'. Try find with other words, then trace "
                                    "the member name it gives." % question])
    closing = " First pick a suggestion for the unmatched word or ignore it." if unmatched else " Which one do you mean?"
    return answer.ask(source, " ".join(sentences) + closing, options)


def _trace(ns, store, conv, source):
    """Where a member is shown, entered or written, or what saving a named form runs; text only, nothing is read or run."""
    found = sem_resolve.resolve_cubes(ns.question, store, conv)
    forms = forms_text.forms_in(ns.question, store)
    if found["split"] and not forms:
        return value_query.cube_ask(source, ns.question, "trace", found["split"], store)
    cube, resolved = found["cube"], found["resolved"]
    picks = [{"member": m, "dim": dim, "cube": cube} for dim, names in resolved["members"].items() for m in names
             if not forms_text.is_separator(m)][:TRACE_MEMBERS]
    if not picks and not forms:
        return _trace_ask(source, ns.question, store, cube, resolved)
    found = forms_text.trace(ns.question, store, picks)
    say = found["say"]
    if len(say) > answer.MAX_SAY:
        say = say[:answer.MAX_SAY - 1] + say[-1:]
    edges = found["data"]["edges"][:TRACE_EDGES_MORE if ns.more else TRACE_EDGES]
    limit = answer.MAX_BYTES_MORE if ns.more else answer.MAX_BYTES
    while True:                       # keep the edges that fit in the RESULT line instead of losing all of them
        data = {"edges": edges, "forms": forms, "members": resolved["members"]} if edges else None
        outcome = answer.ok(source, say, assumed=resolved["assumed"], data=data)
        if not edges or len(answer._render(outcome).encode("utf-8")) <= limit:
            return outcome
        edges = edges[:-1]


# ---------------------------------------------------------------- daily check (contracts section 10)

def _read_stamp(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _write_stamp(path, stamp):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(stamp, f, ensure_ascii=False)
    os.replace(tmp, path)


def _take_lock(lock):
    """Create the lock file, waiting up to DAILY_LOCK_WAIT_S; True when this process holds it."""
    end = time.monotonic() + DAILY_LOCK_WAIT_S
    while True:
        try:
            os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
            return True
        except FileExistsError:
            try:
                if time.time() - os.path.getmtime(lock) > DAILY_LOCK_STALE_S:
                    os.remove(lock)
                    continue
            except OSError:
                pass
        if time.monotonic() >= end:
            return False
        time.sleep(0.05)


def _daily_apps(only_conn):
    """[(connection, app)] that have a snapshot, at most DAILY_MAX_APPS."""
    base = kstore.base_dir()
    if not os.path.isdir(base):
        return []
    pairs = []
    for conn in sorted(os.listdir(base)):
        if only_conn and conn.lower() != only_conn.lower():
            continue
        folder = os.path.join(base, conn)
        if os.path.isdir(folder):
            pairs += [(conn, f[:-3]) for f in sorted(os.listdir(folder))
                      if f.endswith(".db") and _has_ok_build(os.path.join(folder, f))]
    return pairs[:DAILY_MAX_APPS]


class _Unreachable(Exception):
    """The server cannot be reached, or the connection has no password: one line is printed."""


def _check_app(conn, app, now, deadline):
    """The daily line of one application, or None when it cannot be judged (silent)."""
    store = kstore.Store.open(conn, app)
    sv = None
    try:
        build = store.active_build()
        if build is None or not store.schema_ok():
            return None
        try:
            name, _public, _label = hyperion_conn.use(conn, need="data")
        except hyperion_conn.ConnError as exc:
            if "password" in str(exc).lower():
                raise _Unreachable("connection %s has no stored password; set it with the hyperion-connections skill" % conn)
            return None
        remaining = deadline - _mono()
        if remaining <= 0:
            return None
        timeout = max(1, min(DAILY_REQUEST_S, int(remaining)))
        try:
            sv = open_smartview(name, app, timeout=timeout, retries=0)
        except (SmartViewError, OSError):
            raise _Unreachable("connection %s is unreachable, the snapshot of %s was not checked" % (name, app))
        signals, skipped = live_signals(sv, store, with_rules=False, deadline=deadline)
        if skipped or _mono() > deadline:
            return None
        return _daily_line(name, app, build, kstore.staleness(build, signals, now=now), now)
    finally:
        if sv is not None and _mono() < deadline:
            sv.timeout = min(DAILY_REQUEST_S, deadline - _mono())
            _logout(sv)
        store.close()


def _daily_line(conn, app, build, reasons, now):
    head = "Hyperion knowledge (checked %s): %s %s" % (now.strftime("%Y-%m-%d %H:%M"), conn, app)
    if not reasons:
        built = (build.get("finished") or "?").replace("T", " ")[:16]
        return "%s snapshot is fresh (built %s)." % (head, built)
    why = "; ".join(STALE_TEXT.get(r, r) for r in reasons)
    return "%s snapshot is stale (%s). Run: %s" % (head, why, _command(["build", "--conn", conn, "--app", app]))


def _daily_lines(only_conn, now, deadline):
    """(lines, unresolved, complete): one line per checked application."""
    lines, unresolved = [], False
    for conn, app in _daily_apps(only_conn):
        if _mono() > deadline:
            return lines, unresolved, False
        line = _check_app(conn, app, now, deadline)
        if line is not None:
            lines.append(line)
            unresolved = unresolved or "is stale" in line
    return lines, unresolved, True


def daily(conn_arg=None):
    """The once-a-day check for the session hook. Always returns 0; prints nothing unless there is a line to show."""
    try:
        _daily(conn_arg)
    except Exception:
        pass
    return 0


def _daily(conn_arg):
    deadline = _mono() + DAILY_BUDGET_S
    base = kstore.base_dir()
    os.makedirs(base, exist_ok=True)
    stamp_path, lock = os.path.join(base, "daily.json"), os.path.join(base, "daily.lock")
    today = datetime.date.today().isoformat()
    if _same_day_output(stamp_path, today):
        return
    if not _take_lock(lock):
        return
    try:
        if _same_day_output(stamp_path, today):
            return
        now = datetime.datetime.now()
        try:
            lines, unresolved, complete = _daily_lines(conn_arg, now, deadline)
        except _Unreachable as exc:
            print("Hyperion knowledge (checked %s): %s." % (now.strftime("%Y-%m-%d %H:%M"), exc))
            return
        if not lines or not complete:
            return
        lines = lines[:DAILY_MAX_LINES]
        _write_stamp(stamp_path, {"date": today, "lines": lines, "unresolved": unresolved})
        print("\n".join(lines))
    finally:
        try:
            os.remove(lock)
        except OSError:
            pass


def _same_day_output(stamp_path, today):
    """True when today's check was done; prints the stored lines when it left something unresolved."""
    stamp = _read_stamp(stamp_path)
    if not stamp or stamp.get("date") != today:
        return False
    if stamp.get("unresolved"):
        print("\n".join(str(x) for x in (stamp.get("lines") or [])[:DAILY_MAX_LINES]))
    return True


if __name__ == "__main__":
    sys.exit(main())

"""Outcome builder: ok / ask / stop and RESULT emission.

Contract: docs/contracts.md section 1. Builds outcome dicts, formats numbers and prints the
single RESULT line that the calling agent reads last.
"""
import decimal
import json
import math
import ntpath
import os
import shlex
import sys

MAX_BYTES = 2048
MAX_BYTES_MORE = 8192
MAX_SAY = 6
SAY_TRUNCATE = 200
KEYS = ("status", "source", "say", "assumed", "question", "options", "next", "csv", "data")
ALWAYS_KEYS = ("status", "source", "say")
PLACES = {"currency": 2, "percent": 1, "count": 0}
BAD_ARG_CHARS = ("\n", "\r", "\x00")
QUESTION_CUT = 300
MIN_OPTIONS = 2
LABEL_CUT = 60


def _check_say(say):
    """Return the say sentences as a list, refusing more than MAX_SAY."""
    sentences = list(say or [])
    if len(sentences) > MAX_SAY:
        raise ValueError("say takes at most %d sentences, got %d" % (MAX_SAY, len(sentences)))
    return sentences


def ok(source, say, assumed=(), data=None, csv=None):
    """Build a successful outcome (exit code 0)."""
    return {"status": "ok", "source": source, "say": _check_say(say), "assumed": list(assumed or []),
            "question": None, "options": None, "next": None, "csv": csv, "data": data, "code": 0}


def ask(source, question, options, say=()):
    """Build an outcome that asks the user to choose one of the options (exit code 0)."""
    if not isinstance(question, str) or not question.strip():
        raise ValueError("ask needs a non-empty question")
    if not isinstance(options, list) or not options:
        raise ValueError("ask needs a non-empty list of options")
    for option in options:
        if not isinstance(option, dict) or "label" not in option or "rerun" not in option:
            raise ValueError("each option needs 'label' and 'rerun'")
    return {"status": "ask", "source": source, "say": _check_say(say), "assumed": [],
            "question": question, "options": list(options), "next": None, "csv": None, "data": None, "code": 0}


def stop(source, say, next_cmd=None, code=3):
    """Build an outcome that stops with a message (default exit code 3)."""
    return {"status": "stop", "source": source, "say": _check_say(say), "assumed": [],
            "question": None, "options": None, "next": next_cmd, "csv": None, "data": None, "code": code}


def quote_arg(text, windows=None):
    """One command-line argument quoted for a POSIX shell (shlex.quote: single quotes, no expansion).

    Claude Code runs commands in bash on every OS (Git Bash on Windows), so the quoting is the same everywhere; `windows`
    is accepted for compatibility and changes nothing here. A newline, carriage return or NUL cannot be passed safely:
    ValueError (callers replace newlines in questions by spaces first)."""
    text = str(text)
    if any(c in text for c in BAD_ARG_CHARS):
        raise ValueError("a command argument cannot hold a newline or NUL")
    return shlex.quote(text)


def _slashed(path, windows):
    """A path for bash: on Windows with forward slashes (Git Bash strips backslashes), unchanged elsewhere."""
    return path.replace("\\", "/") if windows else path


def full_command(args, script, windows=None, python=None):
    """The complete runnable command: interpreter, absolute script path, then the arguments, each quoted with quote_arg.

    On Windows the interpreter and script paths use forward slashes."""
    if windows is None:
        windows = os.name == "nt"
    script_path = script if windows and ntpath.isabs(script) else os.path.abspath(script)
    parts = [_slashed(python or sys.executable, windows), _slashed(script_path, windows)] + [str(a) for a in args]
    return " ".join(quote_arg(p) for p in parts)


def _to_decimal(x):
    """Return x as a finite Decimal, or None when it is not a usable number."""
    if x is None or isinstance(x, bool):
        return None
    if isinstance(x, int):
        return decimal.Decimal(x)
    if isinstance(x, float):
        if math.isnan(x) or math.isinf(x):
            return None
        return decimal.Decimal(str(x))
    text = str(x).strip().replace(",", "")
    if not text:
        return None
    try:
        value = decimal.Decimal(text)
    except decimal.InvalidOperation:
        return None
    return value if value.is_finite() else None


def fmt_number(x, kind="currency"):
    """Format a number as text: thousands separator, fixed decimals per kind, half-up rounding.

    Returns "#Missing" for None, empty or non-numeric input. No % sign is added for percent.
    """
    if kind not in PLACES:
        raise ValueError("unknown number kind: %r" % (kind,))
    value = _to_decimal(x)
    if value is None:
        return "#Missing"
    places = PLACES[kind]
    with decimal.localcontext() as ctx:
        ctx.prec = 400
        quantum = decimal.Decimal(1).scaleb(-places)
        rounded = value.quantize(quantum, rounding=decimal.ROUND_HALF_UP)
    if rounded == 0:
        rounded = abs(rounded)
    return "{:,.{p}f}".format(rounded, p=places)


def _is_empty(value):
    """True for None and for empty lists, dicts and strings."""
    return value is None or (isinstance(value, (list, dict, str)) and len(value) == 0)


def _payload(outcome):
    """Return the RESULT dict in the contract key order, without empty optional keys."""
    payload = {}
    for key in KEYS:
        value = outcome.get(key)
        if key in ALWAYS_KEYS or not _is_empty(value):
            payload[key] = value
    return payload


def _render(outcome):
    """Return the JSON text of the RESULT line (without the RESULT prefix)."""
    return json.dumps(_payload(outcome), ensure_ascii=False, separators=(",", ":"))


def _size(text):
    """Size of a JSON text in UTF-8 bytes."""
    return len(text.encode("utf-8"))


def _shrink_steps(outcome):
    """Yield the outcome in successively smaller forms, in the contract's shrink order.

    After data, assumed and say: the question is cut to QUESTION_CUT characters, trailing options are dropped one by one
    (at least MIN_OPTIONS stay), then option labels are cut to LABEL_CUT characters. A rerun command is never changed."""
    yield outcome
    current = dict(outcome, data=None)
    yield current
    current = dict(current, assumed=list(current.get("assumed") or [])[:3])
    yield current
    current = dict(current, say=list(current.get("say") or [])[:4])
    yield current
    current = dict(current, say=[s[:SAY_TRUNCATE] for s in current.get("say") or []])
    yield current
    if current.get("question") and len(current["question"]) > QUESTION_CUT:
        current = dict(current, question=current["question"][:QUESTION_CUT - 3] + "...")
        yield current
    options = list(current.get("options") or [])
    while len(options) > MIN_OPTIONS:
        options = options[:-1]
        current = dict(current, options=options)
        yield current
    if options:
        current = dict(current, options=[dict(o, label=_cut(o.get("label"), LABEL_CUT)) for o in options])
        yield current


def _cut(text, limit):
    """Text cut to `limit` characters (ending in '...' when cut)."""
    text = str(text or "")
    return text if len(text) <= limit else text[:limit - 3] + "..."


def _fit(outcome, limit):
    """Return the JSON text, shrunk until it fits limit bytes (or the last try when it cannot)."""
    text = _render(outcome)
    for candidate in _shrink_steps(outcome):
        text = _render(candidate)
        if _size(text) <= limit:
            return text
    return text


def emit(outcome, more=False):
    """Print the outcome as the final RESULT line and return its exit code."""
    limit = MAX_BYTES_MORE if more else MAX_BYTES
    print("RESULT " + _fit(outcome, limit))
    return outcome.get("code", 0)

"""The value answer path: resolve -> MDX -> notes -> outcome.

Contract: docs/contracts.md section 7. A question is resolved against the snapshot, completed with the
default POV, and either answered from one MDX query or turned into an `ask` outcome that names exactly
what is missing. Numbers only pass through `answer.fmt_number`; nothing is added, averaged or rounded here.
"""
import csv
import datetime
import os
import re

import answer
import kstore
import sem_resolve
import sem_rules
import sem_text
import sem_time

MAX_CELLS = 20
MAX_OPTIONS = 6
MAX_ROW_SENTENCES = 3
MAX_SAY = 6
COLUMN_TYPES = ("Time", "Year", "Scenario")
ASK_ORDER = ("Scenario", "Version", "Year")
RANGE_WORDS = ("to", "through", "thru", "until", "-")
PERCENT_WORDS = ("percent", "percentage", "ratio")
TIME_SUBVARS = {
    "this year": ("CurYr", "ThisYear"), "current year": ("CurYr", "ThisYear"), "last year": ("LastYr",),
    "next year": ("NextYear",), "this month": ("ThisMonth",), "current month": ("ThisMonth",),
}
DIM_KEYWORDS = {"Scenario": ("scenario",), "Version": ("version",), "Year": ("yr", "year")}


# ---------------------------------------------------------------- MDX


def _mname(name):
    """A member as a bracketed unique name; a closing bracket is doubled."""
    return "[%s]" % str(name).replace("]", "]]")


def _mset(names):
    """A set of members."""
    return "{%s}" % ", ".join(_mname(n) for n in names)


def _axis(parts):
    """The set expression of one axis: the members of each dimension, cross-joined."""
    sets = [_mset(names) for _dim, names in parts]
    expr = sets[0]
    for other in sets[1:]:
        expr = "CrossJoin(%s, %s)" % (expr, other)
    return expr


def _slicer_name(value):
    """The single member of a slicer entry (a name or a list of names)."""
    return value[0] if isinstance(value, (list, tuple)) else value


def build_mdx(app, cube, axes_members, slicer_members, store):
    """Build the SELECT statement.

    axes_members: {"columns": [(dim, [member, ...]), ...], "rows": [(dim, [member, ...]), ...]}
    (several dimensions on one axis are cross-joined); slicer_members: {dim: member}.
    Members are written as [unique name], `]` doubled. `store` is accepted for the contract; names are used as given.
    """
    columns = list(axes_members.get("columns") or [])
    rows = list(axes_members.get("rows") or [])
    if not columns:
        raise ValueError("build_mdx needs at least one column dimension")
    stmt = "SELECT %s ON COLUMNS" % _axis(columns)
    if rows:
        stmt += ", %s ON ROWS" % _axis(rows)
    stmt += " FROM [%s].[%s]" % (str(app).replace("]", "]]"), str(cube).replace("]", "]]"))
    slicer = [_mname(_slicer_name(v)) for _d, v in sorted(slicer_members.items(), key=lambda kv: kv[0]) if v]
    if slicer:
        stmt += " WHERE (%s)" % ", ".join(slicer)
    return stmt


def _layout(dims, chosen):
    """Split the chosen members into columns, rows and slicer: (axes_members, slicer_members)."""
    type_of = dict((r["dim"], r["type"]) for r in dims)
    order = [r["dim"] for r in dims if r["dim"] in chosen]
    multi = [d for d in order if len(chosen[d]) > 1]
    cols = [d for d in multi if type_of[d] in COLUMN_TYPES]
    rows = [d for d in multi if d not in cols]
    if not cols:
        cols = _first_of(order, type_of, "Time", exclude=rows)
    if not rows:
        rows = _first_of(order, type_of, "Accounts", exclude=cols)
    used = set(cols) | set(rows)
    slicer = dict((d, chosen[d][0]) for d in order if d not in used)
    axes = {"columns": [(d, chosen[d]) for d in cols], "rows": [(d, chosen[d]) for d in rows]}
    return axes, slicer


def _first_of(order, type_of, wanted, exclude):
    """[the first dimension of the wanted type], else [the first other dimension], else []."""
    free = [d for d in order if d not in exclude]
    for d in free:
        if type_of[d] == wanted:
            return [d]
    return free[:1]


# ---------------------------------------------------------------- store helpers


def _dim_of(dims, dim_type):
    """The name of the first dimension of a type, or None."""
    for row in dims:
        if row["type"] == dim_type:
            return row["dim"]
    return None


def _label_map(store, cube, dim, cache):
    """{member: readable label} of a dimension (first alias or label that differs from the name)."""
    if dim not in cache:
        found = {}
        for row in store.vocab(cube=cube, dim=dim):
            kind = str(row.get("kind") or "")
            if kind.startswith(("label", "alias")) and row["member"] not in found and row["text"] != row["member"]:
                found[row["member"]] = row["text"]
        cache[dim] = found
    return cache[dim]


def _show(name, label):
    """A member as 'name (label)', or the label alone when it starts with the name."""
    if not label or label == name:
        return name
    if label.startswith(str(name)):
        return label
    return "%s (%s)" % (name, label)


def _plain(header):
    """A grid header without the MDX brackets."""
    text = str(header if header is not None else "")
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1].replace("]]", "]")
    return text


# ---------------------------------------------------------------- question rewriting (rerun commands)


def _rerun(question):
    """The exact arguments to run `value` again with another question (quoted with answer.quote_arg)."""
    return "value " + answer.quote_arg(question)


def _as_word(member):
    """A member name as it is written inside a question: quoted when it is not a plain word."""
    name = str(member)
    return name if re.match(r"^[A-Za-z0-9_.]+$", name) else '"%s"' % name


def _replace_phrase(question, phrase, text):
    """The question with the first occurrence of a phrase replaced; the text is appended when the phrase is not found."""
    parts = [re.escape(p) for p in str(phrase).split()]
    if parts:
        pattern = r"(?<!\w)" + r"\s+".join(parts) + r"(?!\w)"
        new, count = re.subn(pattern, lambda m: text, question, count=1, flags=re.IGNORECASE)
        if count:
            return re.sub(r"\s{2,}", " ", new).strip()
    return (question.rstrip() + " " + text).strip()


# ---------------------------------------------------------------- the ask outcome


def _unique(items):
    """The items without repeats, in order."""
    out = []
    for item in items:
        if item not in out:
            out.append(item)
    return out


def _plausible(store, cube, dim, dim_type, conv, subvars):
    """The members of a dimension to offer, most plausible first (proposed default, sub-var values, outline order)."""
    members = store.members(cube, dim)
    names = [m["name"] for m in members if m["generation"] != 0] or [m["name"] for m in members]
    first = []
    entry = ((conv.get("defaults") or {}).get(dim) or (conv.get("defaults") or {}).get(dim_type) or {})
    if isinstance(entry, dict) and entry.get("member") in names:
        first.append(entry["member"])
    keys = sorted(subvars, key=lambda k: (0 if k.lower().startswith(("cur", "this")) else 1, k))
    for key in keys:
        if any(w in key.lower() for w in DIM_KEYWORDS.get(dim_type, ())) and subvars[key] in names:
            first.append(subvars[key])
    rest = [n for n in names if not n.lower().startswith("no ")] + [n for n in names if n.lower().startswith("no ")]
    return _unique(first + rest)


def _time_choices(store, cube, phrase, conv, subvars):
    """Members to offer for an unresolved time phrase: months for a month phrase, else years; likeliest first."""
    model = store.time_model(cube) or {}
    pool = list(model.get("months") or []) if "month" in phrase else \
        [y for y in model.get("years") or [] if not y.lower().startswith("no ")]
    first = []
    entry = (conv.get("time_words") or {}).get(phrase) or {}
    for key in ([entry.get("subvar")] if entry.get("subvar") else []) + list(TIME_SUBVARS.get(phrase, ())):
        value = dict((k.lower(), v) for k, v in subvars.items()).get(str(key).lower())
        if value in pool:
            first.append(value)
    return _unique(first + pool)


def _options(question, items, replace=None):
    """Option dicts: each item is (label, member); the member is appended to the question or replaces `replace`."""
    out = []
    for label, member in items[:MAX_OPTIONS]:
        text = _as_word(member)
        new = _replace_phrase(question, replace, text) if replace else (question.rstrip() + " " + text).strip()
        if new.strip():
            out.append({"label": label, "rerun": _rerun(new)})
    return out


def _missing_sentences(missing, dims, scenario_names):
    """The sentences that name the missing default dimensions (a missing Version also names the chosen Scenario)."""
    version = _dim_of(dims, "Version")
    out = []
    others = list(missing)
    if version in missing and scenario_names:
        others.remove(version)
        out.append("%s is missing for Scenario %s." % (version, " and ".join(scenario_names)))
    if others:
        verb = "is not named and has" if len(others) == 1 else "are not named and have"
        names = ", ".join(others[:-1]) + " and " + others[-1] if len(others) > 1 else others[0]
        out.append("%s %s no confirmed default." % (names, verb))
    return out


def _ask_outcome(question, source, store, cube, conv, resolved, pov, dims, scenario_names):
    """The ask outcome for ambiguous phrases, unmatched words, unresolved time phrases or missing defaults; None if none."""
    time_open = list(resolved["time"].get("unresolved") or [])
    type_of = dict((r["dim"], r["type"]) for r in dims)
    missing = [d for d in pov["missing"] if not (time_open and type_of.get(d) == "Year")]
    missing.sort(key=lambda d: ASK_ORDER.index(type_of[d]) if type_of.get(d) in ASK_ORDER else 9)
    ambiguous, unmatched = resolved["ambiguous"], resolved["unmatched"]
    if not (ambiguous or unmatched or time_open or missing):
        return None
    sentences = []
    if unmatched:
        sentences.append("I could not match %s." % _join_words(["'%s'" % w for w in unmatched]))
    for phrase in ambiguous:
        cands = resolved["candidates"].get(phrase, [])[:4]
        sentences.append("'%s' could mean %s." % (phrase, " or ".join("%s (%s)" % (c["member"], c["dim"]) for c in cands)))
    for phrase in time_open:
        sentences.append("I do not know what '%s' means here (no confirmed time word for it)." % phrase)
    sentences.extend(_missing_sentences(missing, dims, scenario_names))
    options = _first_options(question, store, cube, conv, resolved, missing, time_open, type_of)
    if not options:
        return answer.stop(source, _pack(sentences + ["Nothing in the snapshot can be offered instead; "
                                                      "use find with other words, or name the member."], 1))
    closing = " First pick a suggestion for the unmatched word or ignore it." if unmatched else " Which one do you mean?"
    return answer.ask(source, " ".join(sentences) + closing, options)


def _join_words(items):
    """'a', 'a and b', 'a, b and c'."""
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def _stem(word):
    return word[:-1] if len(word) > 4 and word.endswith("s") else word


def _suggest(store, cube, word, limit=2):
    """Members whose vocabulary contains the word (find-like): [(label, member)], best first; none for short words."""
    stem = _stem(sem_text.normalize(word))
    if len(stem) < 4:
        return []
    best = {}
    for row in store.vocab(cube=cube):
        norm = row["norm"]
        score = 3 if norm in (stem, word) else 2 if re.search(r"(?<!\w)" + re.escape(stem), norm) else 1 if stem in norm else 0
        key = (row["dim"], row["member"])
        if score and (key not in best or score > best[key][0]):
            best[key] = (score, row["dim"], row["member"], row["text"])
    ordered = sorted(best.values(), key=lambda b: (-b[0], b[1], b[2]))
    return [("%s (%s: %s)" % (m, d, t), m) for _s, d, m, t in ordered[:limit]]


def _unmatched_options(question, store, cube, unmatched):
    """Options while a word is unmatched: find-like suggestions for that word, then 'Ignore word'; never another dimension."""
    out = []
    for word in unmatched:
        out += _options(question, _suggest(store, cube, word), replace=word)
        rest = _replace_phrase(question, word, "")
        if rest.strip():                                  # ignoring the only word would leave nothing to ask
            out.append({"label": "Ignore '%s'" % word, "rerun": _rerun(rest)})
    return out[:MAX_OPTIONS]


def _first_options(question, store, cube, conv, resolved, missing, time_open, type_of):
    """Options for the most important open problem: ambiguity, time phrase, missing dimension, unmatched word."""
    subvars = store.subvars(cube) or {}
    labels = {}
    if resolved["unmatched"]:
        return _unmatched_options(question, store, cube, resolved["unmatched"])
    if resolved["ambiguous"]:
        phrase = resolved["ambiguous"][0]
        items = [("%s (%s: %s)" % (c["member"], c["dim"], c["label"]), c["member"])
                 for c in resolved["candidates"].get(phrase, [])]
        return _options(question, items, replace=phrase)
    if time_open:
        phrase = time_open[0]
        items = [(m, m) for m in _time_choices(store, cube, phrase, conv, subvars)]
        return _options(question, items, replace=phrase)
    if missing:
        dim = missing[0]
        names = _plausible(store, cube, dim, type_of.get(dim), conv, subvars)
        labels = _label_map(store, cube, dim, {})
        return _options(question, [(_show(n, labels.get(n)) + " (%s)" % dim, n) for n in names])
    return []


# ---------------------------------------------------------------- time handling


def _expand_range(question, resolved, model):
    """For 'Jul to Sep' (two months joined by to/through/-) the months in between; None when it is not a range."""
    periods = list(resolved["time"].get("periods") or [])
    months = list((model or {}).get("months") or [])
    if len(periods) != 2 or not all(p in months for p in periods):
        return None
    words = sem_resolve._scan(question)[0]
    consumed = set(resolved["time"].get("consumed") or [])
    joined = any(w in RANGE_WORDS and (k - 1) in consumed and (k + 1) in consumed for k, w in enumerate(words))
    first, last = months.index(periods[0]), months.index(periods[1])
    if not joined or first >= last:
        return None
    return months[first:last + 1]


def _is_percent(props):
    """True for percentage-like accounts."""
    return any(w in str(props.get(k) or "").lower() for k in ("DataType", "PlanningAccountType") for w in PERCENT_WORDS)


def _end_of_periods(question, model, subvars, conv):
    """The periods named by 'end of <quarter or month>' phrases of the question (empty when there is none)."""
    words = sem_resolve._scan(question)[0]
    found = []
    for i in range(len(words) - 2):
        if words[i:i + 2] == ["end", "of"]:
            part = sem_time.parse_time(words[i:i + 3], model, subvars, conv)
            found += [p for p in part["periods"] if p not in found]
    return found


def _balance_periods(periods, point, notes_by, end_periods=None):
    """The periods to show for a balance point (last or first) when every account follows that rule.

    Only the periods that came from the 'end of' phrase (`end_periods`) collapse to one; other periods stay.
    Returns None when the phrase's periods cannot be told apart (the caller asks)."""
    if point not in ("last", "first") or len(periods) < 2 or not notes_by:
        return periods
    if not all(n["aggregation"] == point for n in notes_by.values()):
        return periods
    if not end_periods or not all(p in periods for p in end_periods):
        return None
    keep = end_periods[-1] if point == "last" else end_periods[0]
    return [p for p in periods if p == keep or p not in end_periods]


def _notes_for(accounts, props_by, periods, years, labels):
    """sem_rules.notes for every account: {account: notes}."""
    return dict((a, sem_rules.notes(props_by[a], periods, years, labels.get(a, a))) for a in accounts if props_by.get(a))


def _clean_note(sentence, periods):
    """Reword the opening-balance note (it must not name YearTotal) and drop 'closing balance' for BegBalance."""
    beg = any(str(p).lower() == "begbalance" for p in periods)
    if sentence.startswith("BegBalance is the opening balance"):
        return "BegBalance is the opening balance of the year, not a period total."
    if beg and "closing balance" in sentence:
        return None
    return sentence


# ---------------------------------------------------------------- the answer


def _is_number(value):
    """True when a grid value reads as a number."""
    try:
        float(str(value).replace(",", ""))
        return True
    except ValueError:
        return False


def _blank(value):
    """True for a missing cell."""
    return value is None or str(value).strip() == "" or str(value).strip().lower() == "#missing"


def _cell(value, kind):
    """A grid value as text: numbers through fmt_number, other text as it is."""
    if _blank(value):
        return "#Missing"
    return answer.fmt_number(value, kind) if _is_number(value) else str(value)


def _write_csv(rows):
    """Save the grid as CSV in the snapshot folder; returns the absolute path."""
    base = kstore.base_dir()
    if not os.path.isdir(base):
        os.makedirs(base)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    path, n = os.path.join(base, "value-%s.csv" % stamp), 1
    while os.path.exists(path):
        n += 1
        path = os.path.join(base, "value-%s-%d.csv" % (stamp, n))
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", newline="", encoding="utf-8") as handle:
        csv.writer(handle).writerows(rows)
    return os.path.abspath(path)


def _row_sentences(source_label, header, body, kind_for, shown):
    """One sentence per grid row (or one for all rows when there are many)."""
    heads = [shown(h) for h in header[1:]]
    lines = []
    for row in body:
        kind = kind_for(_plain(row[0]))
        cells = ["%s = %s" % (h, _cell(v, kind)) for h, v in zip(heads, row[1:])]
        lines.append("%s: %s" % (shown(row[0]), "; ".join(cells)))
    if len(lines) <= MAX_ROW_SENTENCES:
        return lines
    return [" | ".join(lines)]


def _scope(chosen):
    """The members of the question in one text."""
    return ", ".join(n for names in chosen.values() for n in names)


def run_value(question, xmla, store, conv, source):
    """Answer a value question: ask when something is open, else query, add the number notes and say the result."""
    conv = conv or {}
    cubes = store.cubes()
    if not cubes:
        return answer.stop(source, ["%s: there is no snapshot yet, build it first." % source], next_cmd="build")
    found = sem_resolve.resolve_cubes(question, store, conv)
    if found["split"]:
        return cube_ask(source, question, "value", found["split"], store)
    cube, resolved = found["cube"], found["resolved"]
    pov = sem_resolve.default_pov(cube, resolved, conv, store)
    dims = store.dims(cube)
    time_dim, year_dim = _dim_of(dims, "Time"), _dim_of(dims, "Year")
    chosen = _chosen(dims, resolved, pov)
    scenario_dim = _dim_of(dims, "Scenario")
    asked = _ask_outcome(question, source, store, cube, conv, resolved, pov, dims, chosen.get(scenario_dim, []))
    open_words = resolved["ambiguous"] or resolved["unmatched"] or resolved["time"].get("unresolved")
    if asked is not None and open_words:
        return asked
    no_account = _ask_account(question, source, store, cube, dims, resolved)
    if no_account is not None:
        return no_account
    if asked is not None:
        return asked
    assumed = list(resolved["assumed"]) + list(pov["assumed"])
    assumed += ["Ignored the word '%s' (not a member)." % w for w in resolved["ignored"]]
    model = store.time_model(cube) or {}
    expanded = _expand_range(question, resolved, model)
    if expanded and time_dim:
        chosen[time_dim] = expanded
        assumed.append("Read the range as the months %s through %s." % (expanded[0], expanded[-1]))
    return _answer(question, xmla, store, cube, dims, chosen, resolved, source, assumed, (time_dim, year_dim), conv,
                   guessed=pov.get("guessed"))


def cube_ask(source, question, verb, split, store):
    """Ask which plan type is meant when the question picks different members in different cubes.

    Each option repeats the question with the members that only that cube has (so the rerun resolves in that cube)."""
    options = []
    for cube, pairs in sem_resolve.cube_choices(split):
        names = [m for _d, m in pairs]
        missing = [n for n in names if not re.search(r"(?<!\w)%s(?!\w)" % re.escape(str(n)), question, re.I)]
        new = (question.rstrip() + " " + " ".join(_as_word(n) for n in missing)).strip()
        if verb != "value":
            new = " ".join(_as_word(n) for n in names)
        label = "%s (plan type %s)" % (", ".join("%s: %s" % (d, m) for d, m in pairs[:3]), cube)
        if new.strip():
            options.append({"label": label, "rerun": "%s %s" % (verb, answer.quote_arg(new))})
    if len(options) < 2:
        return answer.stop(source, ["The question means different members in different plan types. "
                                    "Name the member exactly, or use find with other words."])
    return answer.ask(source, "The question means different members in different plan types. Which one?", options[:MAX_OPTIONS])


def _ask_account(question, source, store, cube, dims, resolved):
    """An ask outcome with real accounts when the question names no account (an account is never defaulted); else None."""
    acc_dim = _dim_of(dims, "Accounts")
    if acc_dim is None or resolved["members"].get(acc_dim):
        return None
    members = store.members(cube, acc_dim)
    names = [m["name"] for m in members if m["generation"] != 0] or [m["name"] for m in members]
    labels = _label_map(store, cube, acc_dim, {})
    items = [("%s (%s)" % (_show(n, labels.get(n)), acc_dim), n) for n in names]
    say = ["The question names no %s, and a number is never given without one. "
           "Use find with a few words to look an account up." % acc_dim]
    if not items:
        return answer.stop(source, say, code=3)
    return answer.ask(source, "Which %s do you mean?" % acc_dim, _options(question, items), say)


def _chosen(dims, resolved, pov):
    """{dim: [members]} for every dimension of the cube: resolved members and time, else the default."""
    time = resolved["time"]
    out = {}
    for row in dims:
        dim = row["dim"]
        names = list(resolved["members"].get(dim, []))
        extra = time.get("periods") if row["type"] == "Time" else time.get("years") if row["type"] == "Year" else []
        names += [m for m in extra or [] if m not in names]
        if not names and dim in pov["members"]:
            names = [pov["members"][dim]]
        if names:
            out[dim] = names
    return out


def _answer(question, xmla, store, cube, dims, chosen, resolved, source, assumed, time_dims, conv=None, guessed=None):
    """Query the grid and build the ok outcome (data, 'no data', or a CSV summary).

    `guessed` = dimensions whose default had no convention and no form behind it; an empty result then says so."""
    time_dim, year_dim = time_dims
    acc_dim = _dim_of(dims, "Accounts")
    cache = {}
    acc_labels = _label_map(store, cube, acc_dim, cache) if acc_dim else {}
    accounts = chosen.get(acc_dim, []) if acc_dim else []
    props_by = dict((a, store.props(cube, acc_dim, a) or {}) for a in accounts)
    periods, years = chosen.get(time_dim, []), chosen.get(year_dim, [])
    notes_by = _notes_for(accounts, props_by, periods, years, acc_labels)
    model = store.time_model(cube) or {}
    end_periods = _end_of_periods(question, model, store.subvars(cube) or {}, conv)
    shown_periods = _balance_periods(periods, resolved["time"].get("balance_point"), notes_by, end_periods)
    if shown_periods is None:
        return answer.stop(source, ["I cannot tell which of the months %s the 'end of' phrase covers. "
                                    "Name the months you want, or ask for the end of one quarter only."
                                    % ", ".join(periods)], code=3)
    if shown_periods != periods and time_dim:
        chosen[time_dim] = shown_periods
        notes_by = _notes_for(accounts, props_by, shown_periods, years, acc_labels)
    axes, slicer = _layout(dims, chosen)
    stmt = build_mdx(store_app(store), cube, axes, slicer, store)
    grid = xmla.mdx(stmt, store_app(store)).get("rows") or []
    body = [r for r in grid[1:] if r]
    cells = [v for r in body for v in r[1:]]
    if not body or all(_blank(v) for v in cells):
        say = ["%s: no data for %s." % (source, _scope(chosen))]
        say += _guess_sentence(source, chosen, guessed)
        return answer.ok(source, say, assumed, {"members": chosen, "cells": 0})
    return _data_outcome(grid, body, cells, chosen, dims, cube, store, cache, accounts, props_by, notes_by,
                         source, assumed, stmt, (shown_periods, years))


def _guess_sentence(source, chosen, guessed):
    """One sentence that names the defaults taken without a convention or form evidence (empty when there are none)."""
    named = ["%s = %s" % (d, chosen[d][0]) for d in (guessed or []) if chosen.get(d)]
    if not named:
        return []
    return ["That may only mean the default slice is wrong: %s %s my guess, not a confirmed choice. "
            "Name the member you want (for example the entity or product) and ask again." % (
                ", ".join(named), "is" if len(named) == 1 else "are")]


def store_app(store):
    """The application name of the snapshot (meta.app), as the MDX catalog."""
    row = store.conn.execute("SELECT value FROM meta WHERE key='app'").fetchone()
    return row[0] if row else ""


def _data_outcome(grid, body, cells, chosen, dims, cube, store, cache, accounts, props_by, notes_by,
                  source, assumed, stmt, time_lists):
    """The ok outcome for a grid with data."""
    periods, years = time_lists
    labels = {}
    for row in dims:
        labels.update(_label_map(store, cube, row["dim"], cache) if row["dim"] in chosen else {})

    def shown(header):
        name = _plain(header)
        return _show(name, labels.get(name))

    def kind_for(row_label):
        names = [row_label] if row_label in props_by else accounts
        percent = [_is_percent(props_by[a]) for a in names if a in props_by]
        return "percent" if percent and all(percent) else "currency"

    scope = "%s: %s." % (source, _scope(chosen))
    notes = _note_sentences(notes_by, periods, years, grid, body)
    data = {"members": chosen, "rows": len(body), "cols": len(grid[0]) - 1}
    if len(cells) > MAX_CELLS:
        path = _write_csv(grid)
        rows = ["%d rows x %d columns (%d cells) saved to %s." % (len(body), data["cols"], len(cells), path)]
        data["path"] = path
        return answer.ok(source, _fit_say(scope, rows, notes), assumed, data, csv=path)
    rows = _row_sentences(source, grid[0], body, kind_for, shown)
    return answer.ok(source, _fit_say(scope, rows, notes), assumed, data)


def _pack(lines, room):
    """At most `room` sentences: the first ones as they are, the rest joined into the last."""
    lines = list(lines)
    if room < 1 or len(lines) <= room:
        return lines
    return lines[:room - 1] + [" | ".join(lines[room - 1:])]


def _fit_say(scope, rows, notes):
    """The scope, the row sentences and the notes in at most MAX_SAY sentences; notes are never dropped, rows are shortened."""
    room = MAX_SAY - 1
    notes = _pack(notes, max(room - 1, 1))
    return [scope] + _pack(rows, max(room - len(notes), 1)) + notes


def _note_sentences(notes_by, periods, years, grid, body):
    """The notes of the accounts plus the never-add sentence when several periods or years are shown."""
    out = []
    for note in notes_by.values():
        out.extend(s for s in (_clean_note(x, periods) for x in note["say"]) if s)
    several = len(periods) > 1 or len(years) > 1
    if several and any(n["never_sum"] for n in notes_by.values()):
        out.append("Values are shown per %s, not summed." % ("period" if len(periods) > 1 else "year"))
    elif several and notes_by:
        out.append("Values are shown per %s; they are not added here." % ("period" if len(periods) > 1 else "year"))
    return _unique(out)

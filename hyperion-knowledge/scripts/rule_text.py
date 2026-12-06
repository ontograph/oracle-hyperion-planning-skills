"""Rule description as text.

Contract: docs/contracts.md section 8. Reads only the snapshot (store) and the optional last run from the job console;
never runs or launches anything."""
import difflib

MAX_LIST = 5
MAX_SUBVARS = 8
MAX_STEPS = 8
NO_RUN = "no run seen in the job console"


def describe_rule(name, store, last_run=None):
    """Plain-English facts about one rule or rule set of the snapshot.

    Returns {"say": [sentence, ...] (at most 6), "data": {...}, "found": bool}. Unknown names give found False and
    near names from difflib."""
    rules = store.rules()
    row = _find(rules, name)
    if row is None:
        near = difflib.get_close_matches(str(name), [r.get("name") or "" for r in rules], n=3, cutoff=0.5)
        say = ["No rule or rule set named %s in the snapshot." % name]
        if near:
            say.append("Did you mean: %s?" % ", ".join(near))
        return {"say": say, "data": {}, "found": False}
    if row.get("kind") == "ruleset":
        return _describe_ruleset(row, store, last_run)
    return _describe_rule(row, store, last_run)


def _find(rules, name):
    """Rule row with this name: exact match first, then case-insensitive; None when absent."""
    for row in rules:
        if row.get("name") == name:
            return row
    for row in rules:
        if str(row.get("name") or "").casefold() == str(name).casefold():
            return row
    return None


def _describe_rule(row, store, last_run):
    """Sentences and data of a calc rule."""
    name = row["name"]
    script = _strip_comments(row.get("script") or "")
    fix = _fix_scopes(script)
    targets = _assignments(script)
    prompts = _prompts(row, script)
    sets = _containing_sets(row)
    subs = _subvar_values(store, row.get("plan_type") or "", _subvar_refs(script))
    forms = store.rule_forms(name)
    run = _run_text(last_run)

    head = "%s is a rule for plan type %s" % (name, row.get("plan_type") or "(none stored)")
    if sets:
        head += ", in rule set(s) %s" % _cap(sets, MAX_LIST)
    say = [head + "."]
    say.append("FIX scopes: %s." % _cap(fix, MAX_LIST, "; ") if fix else "It has no FIX blocks.")
    say.append("It assigns to %s." % _cap(targets, MAX_LIST) if targets else "No assignment lines were found.")
    say.append("Runtime prompts: %s." % _cap(prompts, MAX_LIST) if prompts else "It has no runtime prompts.")
    say.append("Sub-variables: %s." % _cap(["&%s = %s" % (n, v) if v is not None else "&%s (value not stored)" % n
                                           for n, v in subs], MAX_SUBVARS) if subs else "Sub-variables: none.")
    say.append("Attached to form(s): %s; last run: %s." % (_cap(forms, MAX_LIST) or "none", run))
    data = _base_data(name, "rule", row)
    data.update({"rule_sets": sets, "fix_scopes": fix, "targets": targets, "prompts": prompts,
                 "subvars": [{"name": n, "value": v} for n, v in subs]})
    data.update({"forms": forms, "last_run": last_run or None})
    return {"say": say, "data": data, "found": True}


def _describe_ruleset(row, store, last_run):
    """Sentences and data of a rule set: its steps in seq order."""
    name = row["name"]
    steps = sorted(row.get("steps") or [], key=lambda s: _seq(s.get("seq")))
    forms = store.rule_forms(name)
    run = _run_text(last_run)

    say = ["%s is a rule set for plan type %s with %d steps." % (name, row.get("plan_type") or "(none stored)",
                                                                  len(steps))]
    if steps:
        items = ["%s. %s" % (s.get("seq"), s.get("name")) for s in steps]
        say.append("Steps in order: %s." % _cap(items, MAX_STEPS))
    else:
        say.append("It has no steps.")
    say.append("Attached to form(s): %s; last run: %s." % (_cap(forms, MAX_LIST) or "none", run))
    data = _base_data(name, "rule set", row)
    data.update({"steps": [{"seq": s.get("seq"), "name": s.get("name"), "id": s.get("id")} for s in steps],
                 "forms": forms, "last_run": last_run or None})
    return {"say": say, "data": data, "found": True}


def _base_data(name, kind, row):
    """Data keys shared by rules and rule sets."""
    return {"name": name, "kind": kind, "plan_type": row.get("plan_type") or ""}


def _cap(items, limit, sep=", "):
    """Items joined by sep, at most `limit` of them, then 'and N more'; empty text for no items."""
    items = list(items)
    if len(items) <= limit:
        return sep.join(str(i) for i in items)
    return "%s and %d more" % (sep.join(str(i) for i in items[:limit]), len(items) - limit)


def _seq(value):
    """Sort key of a step sequence number (0 when not a number)."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _run_text(last_run):
    """Last run as text, or the 'no run seen' wording."""
    if not last_run:
        return NO_RUN
    return "by %s, %s to %s, status %s" % (last_run.get("user", "?"), last_run.get("start", "?"),
                                          last_run.get("end", "?"), last_run.get("status", "?"))


def _containing_sets(row):
    """Distinct rule set names that run this rule (the 'ruleset' of each json step)."""
    out = []
    for step in row.get("steps") or []:
        ruleset = step.get("ruleset") if isinstance(step, dict) else None
        if ruleset and ruleset not in out:
            out.append(ruleset)
    return out


def _prompts(row, script):
    """Prompt names from the json 'prompts' (may be absent) plus {Name} placeholders in the script."""
    out = []
    for item in row.get("prompts") or []:
        label = item.get("name") or item.get("prompt") if isinstance(item, dict) else item
        label = str(label or item)
        if label not in out:
            out.append(label)
    for name in _placeholders(script):
        if name not in out:
            out.append(name)
    return out


def _subvar_values(store, plan_type, refs):
    """[(name, value or None)] for the &Names of a rule, valued from the cube matching its plan type."""
    cube = next((c for c in store.cubes() if c.casefold() == str(plan_type).casefold()), None)
    table = dict((k.casefold(), v) for k, v in store.subvars(cube).items()) if cube else {}
    return [(n, table.get(n.casefold())) for n in refs]


# ---------------------------------------------------------------- script parsing (no backtracking regex)

def _strip_comments(text):
    """Script without /* ... */ comments."""
    while True:
        start = text.find("/*")
        if start < 0:
            return text
        end = text.find("*/", start + 2)
        if end < 0:
            return text[:start]
        text = text[:start] + " " + text[end + 2:]


def _mask(text):
    """Same-length text with the inside of every "quoted" member name replaced by '_' (quotes kept)."""
    out = []
    inside = False
    for ch in text:
        if ch == '"':
            inside = not inside
            out.append(ch)
        else:
            out.append("_" if inside else ch)
    return "".join(out)


def _close(text, open_idx):
    """Index of the ')' matching the '(' at open_idx (quote aware); None when unclosed."""
    depth = 0
    inside = False
    for i in range(open_idx, len(text)):
        ch = text[i]
        if ch == '"':
            inside = not inside
        elif inside:
            continue
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i
    return None


def _split_args(text):
    """Top-level comma separated parts of text (quote and parenthesis aware), stripped."""
    parts = []
    depth = 0
    inside = False
    start = 0
    for i, ch in enumerate(text):
        if ch == '"':
            inside = not inside
        elif inside:
            continue
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif ch == "," and depth == 0:
            parts.append(text[start:i])
            start = i + 1
    parts.append(text[start:])
    return [p.strip() for p in parts]


def _word_char(ch):
    """True for characters that can continue a keyword such as FIX or ENDFIX."""
    return ch.isalnum() or ch in "_@"


def _fix_scopes(script):
    """Distinct FIX scope texts, one per FIX(...) statement, in script order."""
    masked = _mask(script)
    out = []
    i = 0
    n = len(masked)
    while i < n - 2:
        keyword = masked[i:i + 3].upper() == "FIX" and (i == 0 or not _word_char(masked[i - 1]))
        j = i + 3
        while j < n and masked[j] == " ":
            j += 1
        if keyword and j < n and masked[j] == "(":
            close = _close(masked, j)
            end = close if close is not None else n - 1
            scope = ", ".join(_render(a) for a in _split_args(script[j + 1:end]))
            if scope and scope not in out:
                out.append(scope)
            i = end + 1
            continue
        i += 1
    return out


def _render(text):
    """Scope argument as words: "X" -> X, @DESCENDANTS("X") -> descendants of X, &Var and {Var} kept."""
    out = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == '"':
            end = text.find('"', i + 1)
            end = n if end < 0 else end
            out.append(text[i + 1:end])
            i = end + 1
        elif ch == "@":
            j = i + 1
            while j < n and _word_char(text[j]) and text[j] != "@":
                j += 1
            name = text[i + 1:j].upper()
            k = j
            while k < n and text[k] == " ":
                k += 1
            if k < n and text[k] == "(":
                close = _close(text, k)
                end = close if close is not None else n - 1
                args = [_render(a) for a in _split_args(text[k + 1:end])]
                out.append(_function_text(name, args))
                i = end + 1
            else:
                out.append(text[i + 1:j])
                i = j
        elif ch == "{":
            end = text.find("}", i)
            end = n - 1 if end < 0 else end
            out.append(text[i:end + 1])
            i = end + 1
        elif ch == "&":
            j = i + 1
            while j < n and (text[j].isalnum() or text[j] == "_"):
                j += 1
            out.append(text[i:j])
            i = j
        else:
            out.append(ch)
            i += 1
    return " ".join("".join(out).split())


def _function_text(name, args):
    """Words for one calc function call used in a FIX scope."""
    first = args[0] if args else ""
    second = args[1] if len(args) > 1 else ""
    if name in ("DESCENDANTS", "IDESCENDANTS"):
        return "descendants of %s" % first
    if name in ("CHILDREN", "ICHILDREN"):
        return "children of %s" % first
    if name == "LEVMBRS":
        return "level %s members of %s" % (second, first) if second else "members of %s" % first
    return "%s(%s)" % (name.lower(), ", ".join(args))


def _assignments(script):
    """Distinct target member names ('A->B' for chained members) of the assignment statements."""
    masked = _mask(script)
    out = []
    start = 0
    for end in [i for i, ch in enumerate(masked) if ch == ";"] + [len(masked)]:
        eq = _first_assign(masked, start, end)
        if eq is not None:
            target = _target_name(_strip_lead(script[start:eq]))
            if target and target not in out:
                out.append(target)
        start = end + 1
    return out


def _first_assign(masked, start, end):
    """Index of the first single '=' in masked[start:end] (not part of <=, >=, !=, <> or ==); None when absent."""
    for i in range(start, end):
        if masked[i] != "=":
            continue
        prev = masked[i - 1] if i > start else " "
        nxt = masked[i + 1] if i + 1 < end else " "
        if prev in "<>!=" or nxt == "=":
            continue
        return i
    return None


def _strip_lead(text):
    """Statement text without the block keywords, IF/FIX conditions and block openers in front of its target."""
    while True:
        text = text.lstrip()
        if not text:
            return ""
        first = text[0]
        if first == ")":
            text = text[1:]
            continue
        if first == "(":
            close = _close(text, 0)
            text = text[close + 1:] if close is not None else text[1:]
            continue
        if first == '"':
            end = text.find('"', 1)
            rest = text[end + 1:].lstrip() if end > 0 else ""
            if rest.startswith("("):
                text = rest[1:]
                continue
            return text.strip()
        size = 0
        while size < len(text) and text[size].isalpha():
            size += 1
        word = text[:size]
        upper = word.upper()
        if upper in ("IF", "ELSEIF", "FIX") and text[size:].lstrip().startswith("("):
            rest = text[size:].lstrip()
            close = _close(rest, 0)
            text = rest[close + 1:] if close is not None else ""
            continue
        if upper in ("ELSE", "ENDIF", "ENDFIX"):
            text = text[size:]
            continue
        return text.strip()


def _target_name(text):
    """'"A"->"B"' -> 'A->B'; None when the text is not a member reference (e.g. a SET command)."""
    pieces = [p.strip() for p in text.split("->")]
    if not text.strip() or any(not p for p in pieces):
        return None
    names = []
    for piece in pieces:
        if len(piece) >= 2 and piece[0] == '"' and piece[-1] == '"':
            names.append(piece[1:-1])
        elif piece[0] in "{&" and len(piece) > 1:
            names.append(piece)
        else:
            return None
    return "->".join(names)


def _placeholders(script):
    """Distinct {Name} runtime placeholders of the script, in order."""
    masked = _mask(script)
    out = []
    i = 0
    while i < len(masked):
        if masked[i] == "{":
            end = masked.find("}", i + 1)
            if end < 0:
                break
            name = script[i + 1:end].strip()
            if name and "\n" not in name and name not in out:
                out.append(name)
            i = end + 1
        else:
            i += 1
    return out


def _subvar_refs(script):
    """Distinct &Name substitution variable references of the script, in order."""
    masked = _mask(script)
    out = []
    i = 0
    while i < len(masked):
        if masked[i] == "&":
            j = i + 1
            while j < len(masked) and (masked[j].isalnum() or masked[j] == "_"):
                j += 1
            name = script[i + 1:j]
            if name and name not in out:
                out.append(name)
            i = max(j, i + 1)
        else:
            i += 1
    return out

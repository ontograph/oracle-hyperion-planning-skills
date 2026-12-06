"""Forms as text, and text-level lineage v0 (where a member is shown or entered, what saving a form runs).

Reads only the snapshot (store). Facts come from form definitions (GetFormMembers/GetFormProperties/EnumBusinessRulesForForm)
and from rule text; no cell data is read and no rule is ever run. Edges carry their evidence and a confidence:
exact (the member itself) or approx (an ancestor of the member, or a flag the server did not send)."""
import difflib
import re

import rule_text

MAX_SAY = 8
MAX_LIST = 5
MAX_EDGES = 60
MAX_DEPTH = 20
AXIS_WORD = {"pov": "pov", "page": "page", "row": "rows", "column": "columns"}
BASIS = "This is based on form definitions and rule text, not on cell data; no rule was run."


def _cap(items, limit=MAX_LIST, sep=", "):
    """Items joined, at most `limit`, then 'and N more'."""
    items = [str(i) for i in items]
    if len(items) <= limit:
        return sep.join(items)
    return "%s and %d more" % (sep.join(items[:limit]), len(items) - limit)


def _find_form(store, name):
    """Form row by exact name, else case-insensitively; None when absent."""
    row = store.form(name)
    if row is not None:
        return row
    for item in store.forms():
        if item["form"].casefold() == str(name).casefold():
            return item
    return None


def is_separator(name):
    """True for a layout member made only of punctuation, such as 'x---------x' or '-----' (not a real member)."""
    text = str(name or "").strip()
    return bool(text) and re.match(r"^x?[^\w\s]{2,}x?$|^x?[-_=*~.]{2,}x?$", text, re.I) is not None


def _yes_no(flag):
    return "unknown" if flag is None else ("yes" if flag else "no")


# ---------------------------------------------------------------- describe_form

def describe_form(name, store):
    """What a form shows and which rules are attached, from the snapshot.

    Returns {"say": [sentence, ...] (at most 8), "data": {...}, "found": bool}. An unknown name gives found False and near
    names (difflib). Never says that a rule was run."""
    row = _find_form(store, name)
    if row is None:
        names = [f["form"] for f in store.forms()]
        near = difflib.get_close_matches(str(name), names, n=3, cutoff=0.5)
        say = ["No form named %s in the snapshot." % name]
        if near:
            say.append("Did you mean: %s?" % ", ".join(near))
        return {"say": say, "data": {}, "found": False}
    form = row["form"]
    axes = store.form_axes(form)
    parts = store.form_parts(form)
    attached = store.rule_forms_full(form=form)
    data = {"name": form, "folder": row["folder"], "plan_type": row["cube"], "composite": bool(row["composite"]),
            "read_only": None if row["read_only"] is None else bool(row["read_only"]),
            "description": row["description"], "axes": _axes_data(axes), "parts": parts,
            "rules": [_attached_data(r) for r in attached]}
    return {"say": _form_say(row, axes, parts, attached)[:MAX_SAY], "data": data, "found": True}


def _axes_data(axes):
    """{axis: [{dim, members: [text]}]} with the raw member text of each dimension in outline order."""
    out = {}
    for a in axes:
        if is_separator(a["member"]) or is_separator(a["selection"]):
            continue
        groups = out.setdefault(a["axis"], [])
        if not groups or groups[-1]["dim"] != a["dim"]:
            groups.append({"dim": a["dim"], "members": []})
        text = a["selection"] if a["selection"] else a["member"]
        if is_separator(text) or is_separator(a["member"]):
            continue
        if text not in groups[-1]["members"]:
            groups[-1]["members"].append(text)
    return out


def _attached_data(r):
    return {"rule": r["rule_name"], "type": r["rule_type"], "run_on_save": r["run_on_save"], "run_on_load": r["run_on_load"],
            "hide_prompt": r["hide_prompt"], "use_mru": r["use_mru"], "order": r["ord"]}


def _axis_sentence(label, groups):
    """'Rows: Account 1110: Cash, ... (54 members); ...' for one axis; None when the axis is empty."""
    if not groups:
        return None
    pieces = []
    for g in groups:
        n = len(g["members"])
        pieces.append("%s %s%s" % (g["dim"], _cap(g["members"], 4), " (%d members)" % n if n > 4 else ""))
    return "%s: %s." % (label, "; ".join(pieces))


def _when_text(r):
    """When an attached rule runs, as a phrase (flags the server did not send are not guessed)."""
    when = []
    if r["run_on_save"]:
        when.append("on save")
    if r["run_on_load"]:
        when.append("on load")
    if when:
        text = "runs " + " and ".join(when)
    elif r["run_on_save"] is None or r["run_on_load"] is None:
        text = "is attached (when it runs is not known: the server did not send the run flags)"
    else:
        text = "is attached, not run on save or load"
    extras = []
    if r["hide_prompt"]:
        extras.append("prompts hidden")
    if r["use_mru"]:
        extras.append("may use members on form, unconfirmed")
    return "'%s' %s%s" % (r["rule_name"], text, " (%s)" % ", ".join(extras) if extras else "")


def _form_say(row, axes, parts, attached):
    kind = "composite form" if row["composite"] else "form"
    head = "%s '%s'" % (kind.capitalize(), row["form"])
    if row["cube"]:
        head += " (plan type %s)" % row["cube"]
    if not row["composite"]:
        head += ", read-only: %s" % _yes_no(row["read_only"])
    say = [head + "."]
    if row["description"] and row["description"].strip() not in ("", "x"):
        say.append("Description: %s." % row["description"].strip())
    data = _axes_data(axes)
    for axis, label in (("pov", "Point of view"), ("page", "Page"), ("row", "Rows"), ("column", "Columns")):
        text = _axis_sentence(label, data.get(axis))
        if text:
            say.append(text)
    if parts:
        say.append("Parts: %s." % _cap(parts))
    elif row["composite"]:
        say.append("Composite parts not read: the only request that lists them also returns cell data, so it is never sent.")
    if attached:
        say.append("Attached rules: %s." % "; ".join(_when_text(r) for r in attached[:MAX_LIST]))
    else:
        say.append("No collected rule is attached to it.")
    say.append("Based on the form definition; no data was read and no rule was run.")
    return say[:MAX_SAY - 1] + say[-1:] if len(say) > MAX_SAY else say


# ---------------------------------------------------------------- trace

def trace(text, store, resolved_members):
    """Text-level lineage v0 for a question: where members are shown or entered, which rules write them, what saving a form runs.

    `resolved_members` = [{"member": name, "dim": dim or None, "cube": cube or None}] (plain names are accepted too).
    A form named in `text` adds what happens when it is saved. Returns {"say": [at most 8], "data": {"edges": [...]}} where an
    edge is {"from", "to", "kind" (SHOWS|INPUTS|ATTACHED|WRITES), "evidence", "confidence" (exact|approx)}."""
    edges, say = [], []
    index = _RuleIndex(store)
    for item in _members(resolved_members):
        say += _member_trace(store, index, item, edges)
    for form in _forms_in(text, store):
        say += _form_trace(store, index, form, edges)
    edges = _dedupe(edges)[:MAX_EDGES]
    if not say:
        say.append("No form or rule in the snapshot is known to show, enter or write this.")
    say = say[:MAX_SAY - 1] + [BASIS]
    return {"say": say, "data": {"edges": edges}}


def _members(resolved):
    """Normalized [{member, dim, cube}] from dicts or plain names."""
    out = []
    for item in resolved or []:
        if isinstance(item, dict):
            name = item.get("member") or item.get("name")
            if name and not is_separator(name):
                out.append({"member": str(name), "dim": item.get("dim"), "cube": item.get("cube")})
        elif item and not is_separator(item):
            out.append({"member": str(item), "dim": None, "cube": None})
    return out


def forms_in(text, store):
    """Names of forms that the text mentions as whole words (case-insensitive, longest names first)."""
    low = (text or "").casefold()
    names = sorted((f["form"] for f in store.forms()), key=len, reverse=True)
    out = []
    for n in names:
        found = re.search(r"(?<!\w)%s(?!\w)" % re.escape(n.casefold()), low)
        if found and not any(n.casefold() in o.casefold() for o in out):
            out.append(n)
    return out


_forms_in = forms_in


def _dedupe(edges):
    seen, out = set(), []
    for e in edges:
        key = (e["from"], e["to"], e["kind"], e["evidence"])
        if key not in seen:
            seen.add(key)
            out.append(e)
    return out


def _location_rows(store, item):
    """[(cube, dim)] where the member exists in the snapshot (restricted by the dim/cube of the item when given)."""
    out = []
    for cube in store.cubes():
        if item["cube"] and item["cube"] != cube:
            continue
        for d in store.dims(cube):
            if item["dim"] and item["dim"] != d["dim"]:
                continue
            if any(m["name"] == item["member"] for m in store.members(cube, d["dim"])):
                out.append((cube, d["dim"]))
    return out


def _distinct_dims(where):
    """[(cube, dim)] with one entry per dimension name (forms do not depend on the cube), at most two."""
    out = []
    for cube, dim in where:
        if dim not in [d for _c, d in out]:
            out.append((cube, dim))
    return out[:2]


def _ancestors(members, name):
    """Names above `name` up to the top (all parents of shared positions, breadth first, bounded)."""
    parents = {}
    for m in members:
        parents.setdefault(m["name"], []).append(m["parent"])
    out, todo = [], [name]
    while todo and len(out) < MAX_DEPTH:
        cur = todo.pop(0)
        for p in parents.get(cur, []):
            if p and p not in out and p != name:
                out.append(p)
                todo.append(p)
    return out


def _spellings(store, cube, dim, member):
    """The member name and its alias/label/code texts: forms may show the alias (POV) or 'code: label'."""
    names = [member]
    for v in store.vocab(cube=cube, dim=dim):
        if v["member"] == member and v["text"] not in names and v["kind"] != "description":
            names.append(v["text"])
    return names


def _member_trace(store, index, item, edges):
    """Edges and sentences for one member: forms that show it (exact), forms showing an ancestor (approx), writer rules."""
    where = _location_rows(store, item) or [(item["cube"], item["dim"])]
    say = []
    for cube, dim in _distinct_dims(where):
        members = store.members(cube, dim) if cube and dim else []
        chain = [(item["member"], "exact")] + [(a, "approx") for a in _ancestors(members, item["member"])]
        label = "%s:%s" % (dim, item["member"]) if dim else item["member"]
        kind = _entry_kind(store, cube, dim, item["member"], members)
        shown, direct = [], set()
        for name, conf in chain:
            spell = _spellings(store, cube, dim, name) if cube and dim else [name]
            for hit in _form_hits(store, dim, spell):
                if conf != "exact" and hit["form"] in direct:
                    continue                      # shown itself on this form: the ancestor adds nothing
                if conf == "exact":
                    direct.add(hit["form"])
                shown.append(_add_form_edges(store, edges, label, name, conf, hit, kind))
        say += _form_sentences(item["member"], shown, kind)
        say += _writer_sentences(store, index, edges, label, chain, [_spellings(store, cube, dim, n) if cube and dim else [n]
                                                                        for n, _c in chain])
    return say


def _form_hits(store, dim, spellings):
    """forms_with_member rows over every spelling, one per (form, axis, dim)."""
    seen, out = set(), []
    for s in spellings:
        for h in store.forms_with_member(dim, s):
            key = (h["form"], h["axis"], h["dim"])
            if key not in seen:
                seen.add(key)
                out.append(h)
    return out


NOT_ENTERED_STORAGE = ("dynamic", "label", "shared")     # storage words of members that hold no entered data


def _storage(store, cube, dim, member):
    """'stored', 'not stored' (dynamic calc, label only, shared) or None when the snapshot has no storage property.

    The properties are those of GetMemberInformation; the captured answers carry no storage key, so this is usually None."""
    props = (store.props(cube, dim, member) if cube and dim else None) or {}
    values = [str(v).casefold() for k, v in props.items() if "storage" in str(k).casefold() and v not in (None, "")]
    if not values:
        return None
    if any(w in v for v in values for w in NOT_ENTERED_STORAGE):
        return "not stored"
    return "stored"


def _entry_kind(store, cube, dim, member, members):
    """How a member relates to data entry: 'parent', 'not stored', 'stored' (level 0, stored) or 'unknown'
    (level 0 with no storage property, or the outline position is not known)."""
    if not members:
        return "unknown"
    if any(m["parent"] == member for m in members):
        return "parent"
    return _storage(store, cube, dim, member) or "unknown"


def _add_form_edges(store, edges, label, name, conf, hit, kind="unknown"):
    """SHOWS edges, and INPUTS edges for a level-0 member itself on a row/column of a form that is not read-only.

    INPUTS is exact only when the form is known not to be read-only and the member is known to be stored; a parent,
    a dynamic calc, label-only or shared member gets no INPUTS. Returns (form, axis, entry, confidence, via) where entry
    is 'can', 'may' or None."""
    form = store.form(hit["form"]) or {}
    where = "form %s, %s axis, %s" % (hit["form"], hit["axis"], hit["dim"])
    via = "" if conf == "exact" else " (ancestor %s)" % name
    edges.append({"from": hit["form"], "to": label, "kind": "SHOWS", "evidence": where + via, "confidence": conf})
    entry = None
    open_form = hit["axis"] in ("row", "column") and form.get("read_only") != 1
    if conf == "exact" and open_form and kind in ("stored", "unknown"):
        sure = form.get("read_only") == 0 and kind == "stored"
        entry = "can" if sure else "may"
        notes = ["form is not read-only" if form.get("read_only") == 0 else "read-only flag not known",
                 "level-0 member" + ("" if kind == "stored" else ", storage type not in the snapshot")]
        edges.append({"from": hit["form"], "to": label, "kind": "INPUTS", "evidence": where + "; " + "; ".join(notes),
                      "confidence": "exact" if sure else "approx"})
    return (hit["form"], hit["axis"], entry, conf, name)


def _form_sentences(member, shown, kind="unknown"):
    """Sentences for the forms that show a member itself (exact) or only an ancestor (approx), and where it is entered."""
    direct = [s for s in shown if s[3] == "exact"]
    upper = [s for s in shown if s[3] != "exact"]
    say = []
    if direct:
        how = " (it is a parent, so it is calculated, not entered)" if kind == "parent" else ""
        say.append("%s is shown%s on form%s: %s." % (member, how, "" if len(direct) == 1 else "s", _cap(
            ["%s (%s)" % (f, AXIS_WORD[ax]) for f, ax, _e, _c, _n in direct])))
        can = sorted({f for f, _ax, e, _c, _n in direct if e == "can"})
        may = sorted({f for f, _ax, e, _c, _n in direct if e == "may"} - set(can))
        if can:
            say.append("It can be entered on %s (stored level-0 member, form not read-only)." % _cap(can))
        if may:
            say.append("It may be entered on %s (level-0 member on a row or column; its storage type%s is not in the "
                       "snapshot)." % (_cap(may), " or the read-only flag" if kind != "stored" else ""))
        if kind == "not stored":
            say.append("It is not entered: its storage is dynamic calc, label only or shared.")
    if upper:
        by_ancestor = {}
        for f, ax, _e, _c, n in upper:
            by_ancestor.setdefault(n, set()).add("%s (%s)" % (f, AXIS_WORD[ax]))
        parts = ["its ancestor %s is on: %s" % (n, _cap(sorted(forms))) for n, forms in by_ancestor.items()]
        say.append("%s is not shown itself, but %s (approximate)." % (member, "; ".join(parts[:2])))
    return say


def _writer_sentences(store, index, edges, label, chain, spell_lists):
    """WRITES edges (and ATTACHED edges of the writers) for rules whose assignment targets name the member or an ancestor."""
    writers, triggers = [], []
    for (name, conf), spells in zip(chain, spell_lists):
        for rule, line, target in index.writers(spells):
            via = "" if conf == "exact" else " (ancestor %s)" % name
            edges.append({"from": rule["name"], "to": label, "kind": "WRITES",
                          "evidence": "rule %s, %starget %s%s" % (rule["name"], _line_text(line), target, via),
                          "confidence": conf})
            writers.append((rule["name"], conf))
            triggers += _attach_edges(store, edges, rule)
    if not writers:
        return []
    exact = sorted({r for r, c in writers if c == "exact"})
    approx = sorted({r for r, c in writers if c != "exact"} - set(exact))
    say = []
    if exact:
        say.append("Written by rule%s: %s (assignment targets in the rule text)." % ("" if len(exact) == 1 else "s", _cap(exact)))
    if approx:
        say.append("Rules writing an ancestor: %s (approximate)." % _cap(approx))
    saves = sorted(set(triggers))
    if saves:
        say.append("They run when these forms are saved: %s." % _cap(["%s (%s)" % (f, n) for f, n in saves]))
    return say


def _attach_edges(store, edges, rule):
    """ATTACHED edges (form -> rule) for a rule and the rule sets that contain it; returns [(form, rule)] that run on save."""
    saves = []
    for name in [rule["name"]] + rule_text._containing_sets(rule):
        for r in store.rule_forms_full(rule_name=name):
            edges.append({"from": r["form"], "to": name, "kind": "ATTACHED",
                          "evidence": "EnumBusinessRulesForForm: %s" % _when_text(r),
                          "confidence": "exact" if r["run_on_save"] is not None else "approx"})
            if r["run_on_save"]:
                saves.append((r["form"], name))
    return saves


def _form_trace(store, index, form, edges):
    """What happens when a form is saved: the attached rules that run on save and the members they write."""
    attached = store.rule_forms_full(form=form)
    running = [r for r in attached if r["run_on_save"]]
    for r in attached:
        edges.append({"from": form, "to": r["rule_name"], "kind": "ATTACHED", "evidence": "EnumBusinessRulesForForm: %s"
                      % _when_text(r), "confidence": "exact" if r["run_on_save"] is not None else "approx"})
    if not attached:
        return ["No collected rule is attached to form %s, so saving it runs no known rule." % form]
    if not running:
        if any(r["run_on_save"] is None for r in attached):
            return ["Form %s has attached rules (%s); whether they run on save is not known (the server did not send "
                    "the flag)." % (form, _cap(r["rule_name"] for r in attached))]
        return ["Form %s has attached rules (%s) but none is set to run on save." % (form, _cap(r["rule_name"] for r in attached))]
    say = ["When %s is saved, these rules run: %s." % (form, _cap(r["rule_name"] for r in running))]
    written = []
    for r in running:
        for rule in index.rules_of(r["rule_name"]):
            for target, line in index.targets(rule):
                written.append(target)
                edges.append({"from": rule["name"], "to": target, "kind": "WRITES",
                              "evidence": "rule %s, %s(runs on save of %s)" % (rule["name"], _line_text(line), form),
                              "confidence": "exact"})
    if written:
        say.append("They write: %s (assignment targets in the rule text)." % _cap(sorted(set(written)), 6))
    else:
        say.append("No assignment targets were found in their rule text.")
    return say


class _RuleIndex(object):
    """Assignment targets of the stored rules (with script lines), computed once per call of trace()."""

    def __init__(self, store):
        self.rows = store.rules()
        self.by_name = dict((r["name"], r) for r in self.rows)
        self.by_id = dict((str(r.get("rule_id")), r) for r in self.rows)
        self._targets = {}

    def rules_of(self, name):
        """The calc rules behind a name: the rule itself, or the rules of a rule set's steps (by step id, else step name)."""
        row = self.by_name.get(name)
        if row is None:
            return []
        if row.get("kind") != "ruleset":
            return [row]
        out = []
        for step in sorted(row.get("steps") or [], key=lambda s: rule_text._seq(s.get("seq"))):
            sub = self.by_id.get(str(step.get("id"))) or self.by_name.get(step.get("name"))
            if sub is not None and sub.get("kind") != "ruleset" and sub not in out:
                out.append(sub)
        return out

    def targets(self, rule):
        """[(target text, script line)] of a calc rule's assignment statements (comments removed, lines kept)."""
        key = rule["name"]
        if key not in self._targets:
            script = rule.get("script") or ""
            found = []
            for target in rule_text._assignments(rule_text._strip_comments(script)):
                found.append((target, _line_of(script, target)))
            self._targets[key] = found
        return self._targets[key]

    def writers(self, spellings):
        """[(rule, line, target)] of calc rules with a target chain that contains one of the spellings."""
        wanted = set(s.casefold() for s in spellings)
        out = []
        for rule in self.rows:
            if rule.get("kind") == "ruleset":
                continue
            for target, line in self.targets(rule):
                if wanted & set(p.casefold() for p in target.split("->")):
                    out.append((rule, line, target))
                    break
        return out


def _line_of(script, target):
    """1-based line of the first line of the script that holds the first quoted member of the target; None when not found."""
    first = target.split("->")[0].strip('"')
    for no, line in enumerate(script.splitlines(), 1):
        if '"%s"' % first in line:
            return no
    return None


def _line_text(line):
    """'script line N, ' or '' when the line is not known (never a guessed line number)."""
    return "script line %d, " % line if line else ""

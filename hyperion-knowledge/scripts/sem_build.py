"""Collectors and chunked build orchestration (read-only, allow-listed).

Contract: docs/contracts.md section 3. STUB (R1-00): fill in per your card, keep the signatures."""
import datetime
import hashlib
import contextlib
import json
import os
import re
import time
import uuid
from xml.sax.saxutils import escape

import _paths                                      # noqa: F401  puts hyperion_conn and the API clients on sys.path
import conventions
import kstore
import sem_text
from answer import ok, stop
from hbr_parse import parse_hbr
from hyperion_sv import WRITE_OR_EXECUTE, SmartView, SmartViewError, SmartViewTransportError, _text, split_list

# Smart View requests the builder may send. Everything else is refused before anything goes on the wire.
ALLOWED = frozenset({
    "ConnectToProvider", "ListServers", "ListApplications", "OpenApplication", "ListCubes", "OpenCube", "EnumDims",
    "EnumAliasTables", "EnumAliases", "EnumMembersForDimForCube", "GetMemberInformation", "GetEnumerations", "GetOutline",
    "ExportBusinessRuleXML", "EnumBusinessRules", "EnumBusinessRulesForForm", "ListDocuments", "EnumJobs", "GetJobDetails",
    "Logout", "GetApplicationInfo", "GetFormMembers", "GetFormProperties",
})
REFUSED = frozenset(WRITE_OR_EXECUTE | {"GetFormSlice", "GetCompositeForm", "GetFormGridNoData"})  # these return cell data
assert not (ALLOWED & REFUSED), "allow-list and refusal list must be disjoint"
STAGES = ("dims", "members", "aliases", "props", "smartlists", "outline", "rules", "forms", "done")


class GuardedSmartView(SmartView):
    """SmartView that sends only the requests in ALLOWED."""

    def request(self, name, inner="", raw=False, ecid=None):
        if name not in ALLOWED:
            raise SmartViewError("not-allowed", f"request {name!r} is not on the knowledge skill's read-only allow-list", name)
        return super().request(name, inner, raw=raw, ecid=ecid)


DEFAULT_TABLE = "Default"
SESSION_ERROR_CODES = frozenset({"20001"})        # no valid credentials: the session is gone (hyperion_sv.ERROR_MEANINGS)


def is_dead_connection(err):
    """True for a transport error or an expired/invalid session: not a fault of one request, so no failure strike."""
    return isinstance(err, SmartViewTransportError) or (
        isinstance(err, SmartViewError) and str(getattr(err, "code", "")) in SESSION_ERROR_CODES)


def _vocab_row(cube, dim, member, kind, text):
    """One vocab row; norm is the normalized text used for matching."""
    return {"cube": cube, "dim": dim, "member": member, "kind": kind, "text": text, "norm": sem_text.normalize(text)}


def _split_code_label(alias):
    """Split 'code: label' at the first ': ' into (code, label); None when the alias has no code."""
    code, sep, label = (alias or "").partition(": ")
    if not sep or not code or not label:
        return None
    return code, label


def _alias_rows(cube, dim, member, table, alias):
    """alias:<table> row, plus label:<table> when the alias is 'code: label'. Empty alias -> no rows."""
    if not alias:
        return []
    rows = [_vocab_row(cube, dim, member, "alias:" + table, alias)]
    split = _split_code_label(alias)
    if split:
        rows.append(_vocab_row(cube, dim, member, "label:" + table, split[1]))
    return rows


def _member_vocab(cube, dim, member):
    """Vocab rows of one member from the default alias table: name, code, label and alias."""
    rows = [_vocab_row(cube, dim, member["name"], "name", member["name"])]
    alias = member.get("alias") or ""
    rows += _alias_rows(cube, dim, member["name"], DEFAULT_TABLE, alias)
    split = _split_code_label(alias)
    if split:
        rows.insert(1, _vocab_row(cube, dim, member["name"], "code", split[0]))
    return rows


def _member_rows(cube, dim, flat):
    """Member rows in outline order. The parent is the last member one generation up (generation stack)."""
    rows, stack = [], []
    for ord_no, member in enumerate(flat):
        gen = member["generation"]
        if not isinstance(gen, int):
            raise ValueError("generation of member %r is not a number: %r" % (member["name"], gen))
        del stack[gen:]
        parent = stack[gen - 1] if 0 < gen <= len(stack) else None
        stack.append(member["name"])
        rows.append({"cube": cube, "dim": dim, "name": member["name"], "generation": gen, "parent": parent, "ord": ord_no})
    return rows


def _enum_dims(sv, cube):
    """EnumDims as the real client sends it (with <alsTbl>Default</alsTbl>), read with the client's own request/parse.

    A stand-in without request() falls back to its dimensions()."""
    if not hasattr(sv, "request"):
        return sv.dimensions(cube)
    root = sv.request("EnumDims", "<cube>%s</cube><alsTbl>%s</alsTbl>" % (escape(cube), escape(DEFAULT_TABLE)))
    return [dict(d.attrib) for d in root.findall(".//dim")]


def collect_dims(sv, cube):
    """Dimensions of a cube: {dims: [{cube, dim, type}]}."""
    return {"dims": [{"cube": cube, "dim": d["name"], "type": d["type"]} for d in _enum_dims(sv, cube)]}


def _members_flat(sv, cube, dim):
    """EnumMembersForDimForCube read once: [{name, generation, alias, description}] in outline order.

    Same request and parse as hyperion_sv.members_flat, plus the <descriptions> list the real answer carries (empty
    entries in the captured Vision answer). A stand-in without request() falls back to members_flat()."""
    if not hasattr(sv, "request"):
        return [dict(m, description=m.get("description", "")) for m in sv.members_flat(dim, cube)]
    root = sv.request("EnumMembersForDimForCube", "<cube>%s</cube><dim>%s</dim>" % (escape(cube), escape(dim)))
    names, gens, alss, descs = (split_list(_text(root, t)) for t in ("mbrs", "gens", "alss", "descriptions"))
    n = len(names)
    gens, alss, descs = (lst + [""] * (n - len(lst)) for lst in (gens, alss, descs))
    return [{"name": a, "generation": int(g) if g.isdigit() else g, "alias": s, "description": d}
            for a, g, s, d in zip(names, gens, alss, descs)]


def collect_members(sv, cube, dim, exclude_dims=()):
    """Members of one dimension with their vocab rows: {members: [...], vocab: [...]}.

    Vocab kinds: name, code, alias/label of the default table, and `description` when the server sent a non-empty member
    description. A dimension listed in exclude_dims is not requested and gives no rows."""
    if dim in exclude_dims:
        return {"members": [], "vocab": []}
    flat = _members_flat(sv, cube, dim)
    vocab = []
    for member in flat:
        vocab += _member_vocab(cube, dim, member)
        desc = (member.get("description") or "").strip()
        if desc and desc != member["name"]:
            vocab.append(_vocab_row(cube, dim, member["name"], "description", desc))
    return {"members": _member_rows(cube, dim, flat), "vocab": vocab}


def collect_aliases(sv, cube, dim, members, tables, stop=None, pace=None):
    """label:<table> and alias:<table> vocab rows for each alias table given: {vocab: [...], tables_done: int}.

    One request per table for all `members`. `stop()` is asked before every table after the first: when it is true the
    remaining tables are left out (tables_done tells how many were done); `pace()` is called before each request."""
    vocab, done = [], 0
    for table in tables:
        if done and stop is not None and stop():
            break
        if pace is not None:
            pace()
        for member, alias in sv.aliases(list(members), alias=table).items():
            vocab += _alias_rows(cube, dim, member, table, alias)
        done += 1
    return {"vocab": vocab, "tables_done": done}


def collect_member_info(sv, cube, dim, members, stop=None, pace=None):
    """Member properties as json text (member_info plus "_dim"): {props: [...], warnings: [str], done: int}.

    A SmartViewError of one member skips that member and adds "member M: <code>" to warnings.
    A transport error or an expired session propagates (the caller's build stays resumable).
    `stop()` is asked before every member after the first: when true the loop ends and `done` is the number of members
    handled (the caller continues from there); `pace()` is called before each request."""
    props, warnings, done = [], [], 0
    for member in members:
        if done and stop is not None and stop():
            break
        if pace is not None:
            pace()
        done += 1
        try:
            info = dict(sv.member_info(dim, member))
        except SmartViewError as err:
            if is_dead_connection(err):
                raise
            warnings.append("member %s: %s" % (member, err.code))
            continue
        info["_dim"] = dim
        props.append({"cube": cube, "dim": dim, "member": member, "json": json.dumps(info, ensure_ascii=False, sort_keys=True)})
    return {"props": props, "warnings": warnings, "done": done}


def collect_smart_lists(sv, pace=None):
    """Smart lists and their entries, asking for enumeration ids 1, 2, ... until one is missing.

    Returns {smart_lists: [{list_id, name}], smart_list_entries: [{list_name, value, name, label, ord}]}."""
    lists, entries = [], []
    enum_id = 1
    while True:
        if pace is not None:
            pace()
        own = [e for e in sv.smart_lists(enum_id) if e["id"] == str(enum_id)]
        if not own:
            break
        for enum in own:
            lists.append({"list_id": int(enum["id"]), "name": enum["name"]})
            for ord_no, entry in enumerate(enum["entries"]):
                entries.append({"list_name": enum["name"], "value": entry["value"], "name": entry["name"],
                                "label": entry["label"], "ord": ord_no})
        enum_id += 1
    return {"smart_lists": lists, "smart_list_entries": entries}


def collect_outline(sv, cube):
    """Substitution variables and the outline timestamp of a cube.

    Returns {subvars: [{cube, name, value}], outline_stamp: str}. Location aliases of GetOutline are not returned."""
    outline = sv.outline(cube)
    subvars = outline["substitution_variables"]
    return {"subvars": [{"cube": cube, "name": name, "value": value} for name, value in subvars.items()],
            "outline_stamp": outline["timestamp"] or ""}


def _step_entry(step, ruleset_name):
    """One ruleset step as stored in a rule's json; the step id is the id of the rule it runs."""
    return {"id": step["id"], "name": step["name"], "seq": step["seq"], "type": step["type"], "ruleset": ruleset_name}


def _rule_json(script, variables, steps):
    """json text of a rule or ruleset: script, variable names and linked steps."""
    body = {"script": script, "variables": variables, "steps": steps}
    return json.dumps(body, ensure_ascii=False, sort_keys=True)


def _rule_hash(script, steps):
    """sha256 of the script, or of the steps for a ruleset (which has no script)."""
    basis = script or json.dumps(steps, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(basis.encode("utf-8")).hexdigest()


def repository_rules(repo, wanted):
    """Rules and rule sets of the repository whose plan type is in `wanted` (casefolded): [rule row]."""
    linked = {}
    for ruleset in repo["rulesets"]:
        for step in ruleset["steps"]:
            linked.setdefault(step["id"], []).append(_step_entry(step, ruleset["name"]))
    out = []
    for ruleset in repo["rulesets"]:
        steps = [_step_entry(s, ruleset["name"]) for s in ruleset["steps"]]
        plan = ruleset["steps"][0]["properties"].get("plantype", "") if ruleset["steps"] else ""
        if plan.casefold() in wanted:
            out.append(_rule_row(ruleset, "ruleset", plan, steps, "", []))
    for rule in repo["rules"]:
        plan = rule["properties"].get("plantype", "")
        if plan.casefold() in wanted:
            steps = linked.get(rule["id"], [])
            out.append(_rule_row(rule, "rule", plan, steps, rule["script"], rule["variable_references"]))
    return out


def _rule_row(item, kind, plan, steps, script, variable_refs):
    """rules table row: rule_id, name, kind, plan_type, script_hash, json (json text)."""
    variables = [v["name"] for v in variable_refs]
    return {"rule_id": item["id"], "name": item["name"], "kind": kind, "plan_type": plan,
            "script_hash": _rule_hash(script, steps), "json": _rule_json(script, variables, steps)}


def _form_rule_rows(sv, rule_names):
    """rule_forms rows for every form of the application: the rules attached to it that were collected."""
    rows = []
    for _folder, form in sv.walk_forms():
        attached = {rule["name"] for rule in sv.form_rules(form["name"])}
        for name in sorted(attached & rule_names):
            rows.append({"rule_name": name, "form": form["name"]})
    return rows


def collect_rule_repository(sv, plan_types):
    """Rules and rule sets of the given plan types from the Calc Manager repository: {rules: [...]}."""
    repo = parse_hbr(sv.export_rule_repository())
    return {"rules": repository_rules(repo, {p.casefold() for p in plan_types})}


UNREADABLE_CODES = ("1000", "60000")     # the server refuses a form it cannot read (composites answer 1000)


def _form_warning(name, err):
    """The build warning of one form that the server refused: a plain sentence for 1000/60000, else 'form NAME: code'."""
    if str(err.code) in UNREADABLE_CODES:
        return "form %s: could not be read (code %s)" % (name, err.code)
    return "form %s: %s" % (name, err.code)


def collect_form_rules(sv, forms, rule_names, stop=None, pace=None, composites=()):
    """rule_forms rows for the given form names: {rule_forms: [...], warnings: [str], done: int}.

    A form named in `composites` is skipped without a request and without a warning (the server answers 1000 for it).

    Only rules in `rule_names` are kept. `stop()` is asked before every form after the first (done = forms handled);
    a SmartViewError of one form is a warning, a transport error or expired session propagates."""
    rows, warnings, done = [], [], 0
    for form in forms:
        if done and stop is not None and stop():
            break
        if pace is not None:
            pace()
        done += 1
        if form in composites:
            continue
        try:
            attached = sv.form_rules(form)
        except SmartViewError as err:
            if is_dead_connection(err):
                raise
            warnings.append(_form_warning(form, err))
            continue
        rows += _attached_rows(form, attached, set(rule_names))
    return {"rule_forms": rows, "warnings": warnings, "done": done}


def _flag(attrs, key):
    """1/0 of a '0'/'1' attribute of an attached rule; None when the server did not send it."""
    value = attrs.get(key)
    return None if value is None else (1 if str(value).strip() == "1" else 0)


def _attached_rows(form, attached, rule_names):
    """rule_forms rows (with run flags and list position) for the attached rules of one form that were collected."""
    rows, seen = [], set()
    for pos, rule in enumerate(attached):
        name = rule["name"]
        if name not in rule_names or name in seen:
            continue
        seen.add(name)
        raw = {k: v for k, v in rule.items() if k != "name"}
        rows.append({"rule_name": name, "form": form, "rule_type": rule.get("type"), "run_on_save": _flag(rule, "runOnSave"),
                     "run_on_load": _flag(rule, "runOnLoad"), "hide_prompt": _flag(rule, "hidePrompt"),
                     "use_mru": _flag(rule, "useMRU"), "rtp": _flag(rule, "rtp"), "ord": pos,
                     "flags": json.dumps(raw, ensure_ascii=False, sort_keys=True)})
    return sorted(rows, key=lambda r: r["rule_name"])


def collect_rules(sv, plan_types):
    """Rules and rule sets of the given plan types from the Calc Manager repository, and the forms that attach them.

    Returns {rules: [...], rule_forms: [{rule_name, form}]}. Prompts are not in the repository export and are not stored."""
    repo = parse_hbr(sv.export_rule_repository())
    rules = repository_rules(repo, {p.casefold() for p in plan_types})
    names = {row["name"] for row in rules}
    return {"rules": rules, "rule_forms": _form_rule_rows(sv, names)}


# ---------------------------------------------------------------- forms

MAX_AXIS_MEMBERS = 2000            # members kept per form axis and dimension (the server sends the expanded list)
AXIS_ATTRS = (("pov", "pov"), ("page", "page"), ("row", "row"), ("col", "column"))


def _flag_of(props, key):
    """1/0 of a '0'/'1' form property; None when the properties do not carry it."""
    value = props.get(key)
    return None if value is None else (1 if str(value).strip() == "1" else 0)


def _member_cell(label):
    """(member, selection) of one member string as returned: the plain member name when it is a plain member (the part before
    ': ' of a 'name: alias' label), else None for a function such as IDescendants(...); selection keeps the raw text."""
    text = (label or "").strip()
    if re.match(r"^@?[A-Za-z]+\(.*\)$", text):
        return None, text
    code, sep, _alias = text.partition(": ")
    return (code.strip() if sep and code.strip() else text), text


def _axis_rows(form, dim):
    """form_axes rows of one dimension of GetFormMembers: [row] (the axis is the pov/page/row/col attribute)."""
    axis = next((name for attr, name in AXIS_ATTRS if attr in dim), None)
    if axis is None:
        return []
    labels = [dim["pov"]] if axis == "pov" else list(dim.get("members") or [])
    if axis == "page" and not labels and dim.get("selectedMbr"):
        labels = [dim["selectedMbr"]]
    rows = []
    for ord_no, label in enumerate(labels[:MAX_AXIS_MEMBERS]):
        member, selection = _member_cell(label)
        rows.append({"form": form, "axis": axis, "dim": dim.get("name", ""), "member": member, "selection": selection, "ord": ord_no})
    return rows


def collect_form(sv, info):
    """Rows of one form: {forms: [...], form_axes: [...], form_parts: [...]}.

    info = {"name", "folder", "type", "plan_type", "description"} as listed. A simple form is read with GetFormProperties
    and GetFormMembers. A composite form (type 16) is stored from its listing only (composite=1, no parts): the only
    request that names its parts, GetCompositeForm, returns the cell data of every part and is refused; neither
    ListDocuments nor GetFormProperties lists the parts. Nothing here reads data."""
    name = info["name"]
    composite = str(info.get("type")) == "16"
    props, axes, parts, cube = {}, [], [], info.get("plan_type") or ""
    if not composite:
        props = sv.form_properties(name)
        layout = sv.form_layout(name)
        cube = layout.get("cube") or cube
        for dim in layout["dims"]:
            axes += _axis_rows(name, dim)
    row = {"form": name, "folder": info.get("folder") or "", "cube": cube, "read_only": _flag_of(props, "ReadOnly"),
           "hidden": _flag_of(props, "Hidden"), "composite": 1 if composite else 0, "description": info.get("description") or "",
           "props": json.dumps(props, ensure_ascii=False, sort_keys=True)}
    return {"forms": [row], "form_axes": axes, "form_parts": parts}


def collect_forms(sv, infos, stop=None, pace=None):
    """Form rows for the given form infos: {forms, form_axes, form_parts, warnings: [str], done: int}.

    A SmartViewError of one form is a warning and the form is still stored from its listing (name, folder, plan type);
    a transport error or expired session propagates. `stop()` is asked before every form after the first;
    `pace()` is called before each form."""
    out = {"forms": [], "form_axes": [], "form_parts": [], "warnings": [], "done": 0}
    for info in infos:
        if out["done"] and stop is not None and stop():
            break
        if pace is not None:
            pace()
        out["done"] += 1
        try:
            rows = collect_form(sv, info)
        except SmartViewError as err:
            if is_dead_connection(err):
                raise
            out["warnings"].append(_form_warning(info["name"], err))
            rows = {"forms": [{"form": info["name"], "folder": info.get("folder") or "", "cube": info.get("plan_type") or "",
                               "composite": 1 if str(info.get("type")) == "16" else 0,
                               "description": info.get("description") or ""}]}
        for key in ("forms", "form_axes", "form_parts"):
            out[key] += rows.get(key, [])
    return out


# ---------------------------------------------------------------- time model

QUARTER_NAME = re.compile(r"^Q[1-4]$")
SPECIAL_PERIOD = "BegBalance"
PROPS_DIM_TYPES = ("Accounts", "Scenario", "Version")      # member properties are read for these dimension types only
BATCH = 25


def _dims_of_type(dims_rows, kind):
    return [d["dim"] for d in dims_rows if d["type"] == kind]


def _children_of(members, parent):
    return [m["name"] for m in members if m["parent"] == parent]


def _period_model(members):
    """months, quarters, special and dts of the members of one Time dimension (outline order)."""
    ordered = sorted(members, key=lambda m: m["ord"])
    names = [m["name"] for m in ordered]
    quarters = {m["name"]: _children_of(ordered, m["name"]) for m in ordered if QUARTER_NAME.match(m["name"])}
    if quarters:
        months = [n for q in sorted(quarters) for n in quarters[q]]
        months = [n for n in names if n in set(months)]
    else:
        parents = {m["parent"] for m in ordered}
        months = [n for n in names if n not in parents and n != SPECIAL_PERIOD and n.upper() != "YTD"]
    dts = {"YTD": n for n in names if n.upper() == "YTD"}
    return {"months": months, "quarters": quarters, "special": [n for n in names if n == SPECIAL_PERIOD], "dts": dts}


def derive_time_model(dims_rows, members_rows):
    """Time model dict for sem_time from the Time and Year dimensions of one cube.

    {"months": [...outline order], "quarters": {"Q1": [...]}, "years": [...], "dts": {"YTD": name}, "special": ["BegBalance"]}.
    Quarters are the members named Q1..Q4; their children are the months. Years are the non-root members of Year dimensions."""
    model = {"months": [], "quarters": {}, "years": [], "dts": {}, "special": []}
    for dim in _dims_of_type(dims_rows, "Time"):
        part = _period_model([m for m in members_rows if m["dim"] == dim])
        for key in ("months", "special"):
            model[key] += [n for n in part[key] if n not in model[key]]
        model["quarters"].update(part["quarters"])
        model["dts"].update(part["dts"])
    for dim in _dims_of_type(dims_rows, "Year"):
        rows = sorted((m for m in members_rows if m["dim"] == dim and m["generation"] >= 1), key=lambda m: m["ord"])
        model["years"] += [m["name"] for m in rows if m["name"] not in model["years"]]
    return model


# ---------------------------------------------------------------- orchestration

ALIAS_BATCH = 200            # members per EnumAliases request
FORM_BATCH = 20              # forms per unit of the rules stage
LOCK_STALE_S = 600           # a build lock not touched for this long is taken over
MAX_UNIT_FAILURES = 3
MAX_RUNNING_HOURS = 12
REQUEST_TIMEOUT_S = 30       # timeout of one build request: no request starts later than budget_s - this


def rules_signature(rule_rows):
    """Hash of all rule names and script hashes: the `rule_hash` signal (None when there are no rules)."""
    if not rule_rows:
        return None
    lines = sorted("%s\x00%s" % (r["name"], r["script_hash"]) for r in rule_rows)
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def _query(store, build_id, sql, params=()):
    """Rows (dicts) of one SELECT on the running build; the first parameter of the statement is the build id."""
    return [dict(r) for r in store.conn.execute(sql, (build_id,) + tuple(params)).fetchall()]


class BuildLock(object):
    """Lock file next to the database holding "<pid> <token>": created with O_EXCL; a lock not touched for stale_s seconds
    is taken over by an atomic os.replace of a fresh lock file after a second staleness check, and is ours only when the
    file then holds our token. release() removes the file only while it still holds our token."""

    def __init__(self, path, stale_s=LOCK_STALE_S, now=time.time):
        self.path, self.stale_s, self.now = path, stale_s, now
        self.held = False
        self.token = uuid.uuid4().hex
        self.content = "%d %s" % (os.getpid(), self.token)

    def acquire(self):
        """True when this caller now holds the lock, False when another build holds it."""
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            return self._take_over()
        with os.fdopen(fd, "w") as handle:
            handle.write(self.content)
        self.held = True
        return True

    def _take_over(self):
        """Replace a stale lock atomically; True when the file holds our token afterwards."""
        if not self._stale():
            return False
        tmp = "%s.%s.tmp" % (self.path, self.token)
        try:
            fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "w") as handle:
                handle.write(self.content)
            if not self._stale():                 # someone touched or replaced it meanwhile
                return False
            os.replace(tmp, self.path)
        except OSError:
            return False
        finally:
            self._remove(tmp)
        self.held = self._read() == self.content
        return self.held

    def touch(self):
        """Show that the build is alive (moves the stale time)."""
        if self.held:
            try:
                os.utime(self.path, None)
            except OSError:
                pass

    def release(self):
        """Remove the lock file, but only while it still holds our token (a build that took it over keeps it)."""
        if self.held:
            self.held = False
            if self._read() == self.content:
                self._remove(self.path)

    def _read(self):
        try:
            with open(self.path, "r") as handle:
                return handle.read()
        except OSError:
            return None

    def _stale(self):
        try:
            return self.now() - os.path.getmtime(self.path) > self.stale_s
        except OSError:
            return True

    @staticmethod
    def _remove(path):
        try:
            os.remove(path)
        except OSError:
            pass


_HANDED = {}        # lock path -> BuildLock that the caller (knowledge.py) already holds for this build


@contextlib.contextmanager
def handed_lock(lock):
    """While active, build() on the database of `lock` uses this held lock instead of taking its own."""
    key = os.path.abspath(lock.path)
    _HANDED[key] = lock
    try:
        yield lock
    finally:
        _HANDED.pop(key, None)


def busy_outcome(source, app):
    """The stop outcome for a build that finds another build of the same snapshot running (nothing touched)."""
    return stop(source, ["A build of %s is already running. Wait until it has finished, then ask again." % app], code=0)


class _Run(object):
    """One call of build(): clock, throttle, deadline, the cube currently open and the state being advanced."""

    def __init__(self, sv, store, app, build_id, state, clock, sleep, throttle_per_s, deadline=None, lock=None):
        self.sv, self.store, self.app, self.build_id, self.state = sv, store, app, build_id, state
        self.clock, self.sleep, self.throttle_per_s = clock, sleep, throttle_per_s
        self.deadline, self.lock = deadline, lock
        self.last_request = None
        self.opened = None
        self.exclude = tuple(conventions.load(app).get("exclude_dims") or ())

    def open_cube(self, cube):
        """OpenCube once per cube per run (needed before dimension, member and outline requests)."""
        if self.opened != cube:
            self.pace()
            self.sv.open_cube(cube)
            self.opened = cube

    def warn(self, text):
        if text not in self.state["warnings"]:
            self.state["warnings"].append(text)

    def out_of_time(self):
        """True once the clock is past this call's budget."""
        return self.deadline is not None and self.clock() > self.deadline

    def pace(self):
        """Call before each request: sleep so that requests start at most throttle_per_s times a second.

        The time the previous request took counts as waiting already."""
        now = self.clock()
        if self.throttle_per_s and self.last_request is not None:
            wait = 1.0 / self.throttle_per_s - (now - self.last_request)
            if wait > 0:
                self.sleep(wait)
                now = self.clock()
        self.last_request = now

    def pairs(self, types=None):
        """[(cube, dim)] of the collected dimensions, optionally only dimensions of the given types."""
        return [(c, d) for c in self.state["cubes"] for d, t in self.state["dims"][c] if types is None or t in types]

    def members_batch(self, cube, dim, offset, size=BATCH):
        """Names of up to `size` stored members of a dimension from offset (outline order)."""
        rows = _query(self.store, self.build_id, "SELECT name FROM members WHERE build=? AND cube=? AND dim=? "
                      "ORDER BY ord LIMIT ? OFFSET ?", (cube, dim, size, offset))
        return [r["name"] for r in rows]

    def member_names(self, cube, dim):
        rows = _query(self.store, self.build_id, "SELECT name FROM members WHERE build=? AND cube=? AND dim=? ORDER BY ord",
                      (cube, dim))
        return [r["name"] for r in rows]

    def find_twin(self, cube, dim, names):
        """An earlier cube of this build whose dimension of the same name and type has exactly these member names."""
        kind = dict(self.state["dims"][cube]).get(dim)
        for other in self.state["cubes"]:
            if other == cube:
                break
            other_dims = dict(self.state["dims"].get(other, []))
            if dim in other_dims and other_dims[dim] == kind and self.member_names(other, dim) == names:
                return other
        return None

    def reuse_source(self, cube, dim):
        """The cube whose rows are copied for this dimension, or None."""
        return (self.state.get("reuse") or {}).get(cube, {}).get(dim)

    def copied(self, table, columns, source, cube, dim, keep=None):
        """Rows of `table` of (source, dim) as rows of (cube, dim); `keep` filters the source rows."""
        sql = "SELECT %s FROM %s WHERE build=? AND cube=? AND dim=? ORDER BY rowid" % (", ".join(columns), table)
        out = []
        for row in _query(self.store, self.build_id, sql, (source, dim)):
            if keep is None or keep(row):
                row.update({"cube": cube, "dim": dim})
                out.append(row)
        return out


def _unit_dims(run, cursor):
    cube = run.state["cubes"][cursor.get("i", 0)]
    run.open_cube(cube)
    run.pace()
    rows = collect_dims(run.sv, cube)
    run.state["dims"][cube] = [[d["dim"], d["type"]] for d in rows["dims"]]
    _read_start_stamp(run, cube)
    return rows, _next_index(cursor, len(run.state["cubes"]))


def _read_start_stamp(run, cube):
    """Outline timestamp of a cube before anything of it is collected (compared again at the outline stage)."""
    run.pace()
    try:
        stamp = run.sv.outline(cube)["timestamp"] or ""
    except SmartViewError as err:
        if is_dead_connection(err):
            raise
        run.warn("outline stamp of %s not readable at the start: %s" % (cube, err.code))
        return
    run.state.setdefault("stamps0", {})[cube] = stamp


def _next_index(cursor, total):
    """Cursor after one more item, or None when the stage is complete."""
    i = cursor.get("i", 0) + 1
    return {"i": i} if i < total else None


def _unit_members(run, cursor):
    pairs = run.pairs()
    cube, dim = pairs[cursor.get("i", 0)]
    if dim in run.exclude:
        run.warn("dimension %s excluded (not collected)" % dim)
        return {}, _next_index(cursor, len(pairs))
    run.open_cube(cube)
    run.pace()
    rows = collect_members(run.sv, cube, dim, run.exclude)
    names = [m["name"] for m in rows["members"]]
    twin = run.find_twin(cube, dim, names) if names else None
    if twin:
        run.state.setdefault("reuse", {}).setdefault(cube, {})[dim] = twin
    return rows, _next_index(cursor, len(pairs))


def _batch_cursor(run, cursor, pairs, cube, dim, done):
    """Cursor after `done` more members of a (cube, dim) walk: the next offset, the next pair, or None at the end."""
    i, off = cursor.get("i", 0), cursor.get("off", 0) + done
    count = _query(run.store, run.build_id, "SELECT COUNT(*) AS n FROM members WHERE build=? AND cube=? AND dim=?", (cube, dim))[0]["n"]
    if off < count:
        return {"i": i, "off": off}
    return _next_index({"i": i}, len(pairs))


def _alias_tables(run):
    """Alias tables other than the default one (read once per build, kept in the state)."""
    if "alias_tables" not in run.state:
        run.pace()
        tables = run.sv.alias_tables().get("tables", [])
        run.state["alias_tables"] = [t for t in tables if t != DEFAULT_TABLE]
    return run.state["alias_tables"]


def _unit_aliases(run, cursor):
    pairs = run.pairs()
    tables = _alias_tables(run)
    if not tables:
        return {}, None
    cube, dim = pairs[cursor.get("i", 0)]
    source = run.reuse_source(cube, dim)
    if source:
        wanted = {p + t for t in tables for p in ("alias:", "label:")}
        rows = run.copied("vocab", ("dim", "member", "kind", "text", "norm"), source, cube, dim, lambda r: r["kind"] in wanted)
        return {"vocab": rows}, _next_index(cursor, len(pairs))
    names = run.members_batch(cube, dim, cursor.get("off", 0), ALIAS_BATCH)
    if not names:
        return {}, _batch_cursor(run, cursor, pairs, cube, dim, 0)
    first = cursor.get("t", 0)
    run.open_cube(cube)
    rows = collect_aliases(run.sv, cube, dim, names, tables[first:], stop=run.out_of_time, pace=run.pace)
    tables_done = rows.pop("tables_done")
    if first + tables_done < len(tables):
        return rows, dict(cursor, i=cursor.get("i", 0), t=first + tables_done)
    return rows, _batch_cursor(run, {"i": cursor.get("i", 0), "off": cursor.get("off", 0)}, pairs, cube, dim, len(names))


def _unit_props(run, cursor):
    pairs = run.pairs(PROPS_DIM_TYPES)
    cube, dim = pairs[cursor.get("i", 0)]
    source = run.reuse_source(cube, dim)
    if source:
        rows = run.copied("props", ("dim", "member", "json"), source, cube, dim)
        return {"props": rows}, _next_index(cursor, len(pairs))
    names = run.members_batch(cube, dim, cursor.get("off", 0))
    rows, done = {}, 0
    if names:
        run.open_cube(cube)
        rows = collect_member_info(run.sv, cube, dim, names, stop=run.out_of_time, pace=run.pace)
        done = rows.pop("done")
        for text in rows.pop("warnings"):
            run.warn(text)
    return rows, _batch_cursor(run, cursor, pairs, cube, dim, done)


def _unit_smartlists(run, cursor):
    return collect_smart_lists(run.sv, pace=run.pace), None


def _unit_outline(run, cursor):
    cube = run.state["cubes"][cursor.get("i", 0)]
    run.open_cube(cube)
    run.pace()
    rows = collect_outline(run.sv, cube)
    end_stamp = rows.pop("outline_stamp")
    start_stamp = run.state.get("stamps0", {}).get(cube)
    if start_stamp is not None and start_stamp != end_stamp:
        run.warn("outline of %s changed during the build" % cube)
    # the stamp from before the collection is kept: a changed outline then shows up as stale at the next check
    run.state["stamps"][cube] = start_stamp if start_stamp is not None else end_stamp
    dims = [{"dim": d, "type": t} for d, t in run.state["dims"][cube]]
    members = _query(run.store, run.build_id, "SELECT dim, name, generation, parent, ord FROM members WHERE build=? AND cube=?", (cube,))
    model = derive_time_model(dims, members)
    rows["time_model"] = [{"cube": cube, "json": json.dumps(model, ensure_ascii=False, sort_keys=True)}]
    return rows, _next_index(cursor, len(run.state["cubes"]))


def _walk_forms(run):
    """The form list of the application, walked (ListDocuments) once per build and kept in the state for both stages."""
    if "form_infos" not in run.state:
        run.pace()
        infos, seen = [], set()
        for folder, form in run.sv.walk_forms():
            if form["name"] not in seen:
                seen.add(form["name"])
                infos.append({"name": form["name"], "folder": folder, "type": form["type"], "plan_type": form["plan_type"],
                              "description": form["description"]})
        run.state["form_infos"] = infos
        run.state["form_names"] = [i["name"] for i in infos]
    return run.state


def _unit_rules(run, cursor):
    """Rules stage in three phases: the repository export, the form walk, then forms in batches of FORM_BATCH."""
    phase = cursor.get("p", "repo")
    if phase == "repo":
        run.pace()
        rows = collect_rule_repository(run.sv, run.state["cubes"])
        run.state["rule_names"] = sorted({r["name"] for r in rows["rules"]})
        return rows, ({"p": "walk"} if run.state["rule_names"] else None)
    if phase == "walk":
        names = _walk_forms(run)["form_names"]
        return {}, ({"p": "forms", "off": 0} if names else None)
    off = cursor.get("off", 0)
    forms = run.state.get("form_names", [])[off:off + FORM_BATCH]
    composites = set(i["name"] for i in run.state.get("form_infos", []) if str(i.get("type")) == "16")
    rows = collect_form_rules(run.sv, forms, set(run.state.get("rule_names", [])), stop=run.out_of_time, pace=run.pace,
                              composites=composites)
    off += rows.pop("done")
    for text in rows.pop("warnings"):
        run.warn(text)
    return rows, ({"p": "forms", "off": off} if off < len(run.state.get("form_names", [])) else None)


def _unit_forms(run, cursor):
    """Forms stage: the form walk (one ListDocuments sweep), then forms in batches of FORM_BATCH with the in-loop budget check."""
    if cursor.get("p", "walk") == "walk":
        infos = _walk_forms(run)["form_infos"]
        return {}, ({"p": "forms", "off": 0} if infos else None)
    infos = run.state.get("form_infos", [])
    off = cursor.get("off", 0)
    rows = collect_forms(run.sv, infos[off:off + FORM_BATCH], stop=run.out_of_time, pace=run.pace)
    off += rows.pop("done")
    for text in rows.pop("warnings"):
        run.warn(text)
    return rows, ({"p": "forms", "off": off} if off < len(infos) else None)


UNITS = {"dims": _unit_dims, "members": _unit_members, "aliases": _unit_aliases, "props": _unit_props,
         "smartlists": _unit_smartlists, "outline": _unit_outline, "rules": _unit_rules, "forms": _unit_forms}


def _stage_total(run, stage):
    """Number of items of a stage (cubes, dimensions, or 1) for the progress figure."""
    if stage in ("dims", "outline"):
        return len(run.state["cubes"])
    if stage in ("members", "aliases"):
        return len(run.pairs())
    if stage == "props":
        return len(run.pairs(PROPS_DIM_TYPES))
    return 1


def _progress(run, stage, cursor):
    if stage in ("rules", "forms"):
        total = max(len(run.state.get("form_names" if stage == "rules" else "form_infos", [])), 1)
        return {"done": min(cursor.get("off", 0), total), "total": total}
    total = max(_stage_total(run, stage), 1) if stage != "done" else 1
    return {"done": min(cursor.get("i", 0), total), "total": total}


def _percent(stage, progress):
    index = STAGES.index(stage)
    frac = float(progress["done"]) / progress["total"] if progress["total"] else 0.0
    return min(100, int(100 * (index + frac) / (len(STAGES) - 1)))


def _advance(run, stage, nxt):
    """(stage, cursor) after a unit: the same stage with the next cursor, or the first non-empty later stage."""
    if nxt is not None:
        return stage, nxt
    stage = STAGES[STAGES.index(stage) + 1]
    while stage != "done" and stage in ("members", "aliases", "props") and _stage_total(run, stage) == 0:
        stage = STAGES[STAGES.index(stage) + 1]
    return stage, {}


def _fresh_state(state):
    """Fill the keys that build() keeps in the state (a state from begin_build has only stage and cursor)."""
    state = dict(state or {})
    state.setdefault("stage", "dims")
    state.setdefault("cursor", {})
    state.setdefault("dims", {})
    state.setdefault("stamps", {})
    state.setdefault("warnings", [])
    return state


def _count(store, build_id, table):
    return store.conn.execute("SELECT COUNT(*) FROM %s WHERE build=?" % table, (build_id,)).fetchone()[0]


def _counts(run):
    counts = {"cubes": len(run.state["cubes"]), "dims": _count(run.store, run.build_id, "dims")}
    for table in ("members", "vocab", "props", "smart_lists", "subvars", "rules", "rule_forms", "forms", "form_axes",
                  "form_parts"):
        counts[table] = _count(run.store, run.build_id, table)
    counts["excluded_dims"] = len([w for w in run.state["warnings"] if w.endswith("excluded (not collected)")])
    counts["reused_dims"] = sum(len(v) for v in (run.state.get("reuse") or {}).values())
    return counts


def _last_refresh_job(run):
    """End time (YYYYMMDDHHMMSS) of the newest cube refresh job, or None when jobs cannot be read."""
    run.pace()
    try:
        jobs = run.sv.jobs()
    except SmartViewError as err:
        if is_dead_connection(err):
            raise
        run.warn("refresh jobs not readable: %s" % err.code)
        return None
    ends = [j.get("endTime") or j.get("startTime") or "" for j in jobs if "refresh" in (j.get("jobType") or "").casefold()]
    return max(ends) if ends and max(ends) else None


def _signals(run):
    rules = _query(run.store, run.build_id, "SELECT name, script_hash FROM rules WHERE build=?")
    return {"outline_stamp": dict(run.state["stamps"]), "last_refresh_job": _last_refresh_job(run),
            "rule_hash": rules_signature(rules)}


def _finish(run, source):
    signals = _signals(run)
    counts = _counts(run)
    warnings = list(run.state["warnings"])
    run.store.finish_build(run.build_id, signals, counts, warnings)
    say = ["Snapshot of %s built: %d cubes, %d dimensions, %d members, %d vocabulary entries, %d rules."
           % (run.app, counts["cubes"], counts["dims"], counts["members"], counts["vocab"], counts["rules"])]
    if warnings:
        say.append("%d warnings, first: %s" % (len(warnings), warnings[0]))
    return ok(source, say, data={"counts": counts, "warnings": warnings[:10]})


def _source(store, app, role):
    row = store.conn.execute("SELECT value FROM meta WHERE key='connection'").fetchone()
    return "%s snapshot build (connection %s, role %s)" % (app, row[0] if row else "?", role)


def _running_too_long(store, build_id):
    """True when the running build was started more than MAX_RUNNING_HOURS hours ago."""
    row = store.conn.execute("SELECT started FROM builds WHERE id=?", (build_id,)).fetchone()
    try:
        started = datetime.datetime.strptime(row[0], kstore.ISO)
    except (TypeError, ValueError):
        return False
    return datetime.datetime.now() - started > datetime.timedelta(hours=MAX_RUNNING_HOURS)


def _record_failure(run, stage, cursor):
    """Count a failed unit per cursor in the build state; the third failure on one cursor fails the build."""
    key = "%s:%s" % (stage, json.dumps(cursor, sort_keys=True))
    failures = run.state.setdefault("failures", {})
    failures[key] = failures.get(key, 0) + 1
    if failures[key] >= MAX_UNIT_FAILURES:
        run.store.fail_build(run.build_id, "the unit %s failed %d times" % (key, failures[key]))
    else:
        run.store.commit_chunk(run.build_id, run.state, {})


def build(sv, store, app, role, budget_s=60, clock=time.monotonic, throttle_per_s=5, sleep=time.sleep):
    """Build or resume the snapshot of one application, a unit of work at a time.

    Every unit (one dimension, 25 members, one cube outline, 20 forms, ...) is committed with the new state, so a stopped
    build continues at its cursor without duplicate rows. Over budget (also inside a unit) -> a stop outcome with the
    command to run again. A second build of the same file at the same time gets a stop outcome and touches nothing.
    Transport errors and expired sessions propagate and leave the build running (resumable); fail_build is not called for them."""
    start = clock()
    handed = _HANDED.get(os.path.abspath(store.path + ".lock"))
    if handed is not None and handed.held:
        return _build_locked(sv, store, app, role, budget_s, clock, throttle_per_s, sleep, start, handed)
    lock = BuildLock(store.path + ".lock")
    if not lock.acquire():
        return busy_outcome(_source(store, app, role), app)
    try:
        return _build_locked(sv, store, app, role, budget_s, clock, throttle_per_s, sleep, start, lock)
    finally:
        lock.release()


def _build_locked(sv, store, app, role, budget_s, clock, throttle_per_s, sleep, start, lock):
    found = store.resume()
    restarted = None
    if found and _running_too_long(store, found[0]):
        store.fail_build(found[0], "running for more than %d hours" % MAX_RUNNING_HOURS)
        found, restarted = None, "The earlier unfinished build was older than %d hours and was restarted." % MAX_RUNNING_HOURS
    build_id, state = found if found else (store.begin_build(role), {})
    last_start = start + max(budget_s - REQUEST_TIMEOUT_S, 0)    # a request started then still ends within the budget
    run = _Run(sv, store, app, build_id, _fresh_state(state), clock, sleep, throttle_per_s, last_start, lock)
    source = _source(store, app, role)
    if "cubes" not in run.state:
        run.pace()
        run.state["cubes"] = sv.cubes()
    if not run.state["cubes"]:
        return stop(source, ["The application has no cubes, nothing to build."], code=3)
    stage, cursor = run.state["stage"], run.state["cursor"]
    while stage != "done":
        try:
            rows, nxt = UNITS[stage](run, cursor)
        except SmartViewTransportError:
            raise
        except Exception as err:
            if not is_dead_connection(err):
                _record_failure(run, stage, cursor)
            raise
        stage, cursor = _advance(run, stage, nxt)
        run.state["stage"], run.state["cursor"] = stage, cursor
        run.state["progress"] = _progress(run, stage, cursor)
        store.commit_chunk(build_id, run.state, rows)
        lock.touch()
        if stage != "done" and run.out_of_time():
            pct = _percent(stage, run.state["progress"])
            return _noted(stop(source, ["Build %d%% done (stage %s)." % (pct, stage)], next_cmd="build --app %s" % app,
                               code=0), restarted)
    return _noted(_finish(run, source), restarted)


def _noted(outcome, note):
    """The outcome with a leading sentence (the restart of an old build) when there is one."""
    if note:
        outcome["say"] = [note] + list(outcome["say"])[:5]
    return outcome

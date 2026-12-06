"""Conventions file: load, validate, propose, confirm.

Contract: docs/contracts.md section 4. One JSON file per application holds the glossary, the default
Scenario/Version/Year members, the time words, the excluded dimensions and the number format.
Nothing here is confirmed by the code: proposals carry status "proposed" and only `confirm` sets "confirmed".
"""
import copy
import datetime
import json
import os
import re
import tempfile

import kstore

_HERE = os.path.dirname(os.path.realpath(__file__))

DICT_SECTIONS = ("glossary", "defaults", "time_words", "number_format")
ENTRY_SECTIONS = ("glossary", "defaults", "time_words")
DIM_TYPES = ("Scenario", "Version", "Year")
SCENARIO_PICKS = (("Forecast", "most forecast forms use it"), ("Plan", "there is no Forecast member here"))
VERSION_PICKS = (("Working", "most forecast forms use it"),)
TIME_WORD_SUBVARS = (("CurYr", "this year"), ("CurMonth", "this month"),
                     ("LastYr", "last year"), ("PriorYr", "last year"))


def conventions_dir():
    """Folder of the conventions files: env override, else the skill's knowledge folder, else under the snapshot folder."""
    env = os.environ.get("HYPERION_CONVENTIONS_DIR")
    if env:
        return os.path.expanduser(env)
    wrk = os.path.dirname(os.path.dirname(os.path.dirname(_HERE)))
    if os.path.isdir(os.path.join(wrk, "api")):
        return os.path.join(wrk, "knowledge", "conventions")
    return os.path.join(kstore.base_dir(), "conventions")


def _safe_app(app):
    """File-name form of an application name."""
    return re.sub(r"[^A-Za-z0-9._-]", "_", str(app))


def _path(app):
    """Path of the conventions file of an application."""
    return os.path.join(conventions_dir(), _safe_app(app) + ".json")


def _skeleton(app):
    """Empty conventions with every section present."""
    return {"app": app, "glossary": {}, "defaults": {}, "time_words": {}, "exclude_dims": [], "number_format": {}}


def _read_raw(app):
    """The file as stored, env block included; missing file -> empty skeleton."""
    conv = _skeleton(app)
    if not os.path.exists(_path(app)):
        return conv
    with open(_path(app), encoding="utf-8") as f:
        conv.update(json.load(f))
    return conv


def _merge_env(conv, block):
    """Apply one environment block over the top level: dict sections per key, other sections replaced."""
    for section, value in block.items():
        if section in DICT_SECTIONS and isinstance(value, dict):
            merged = dict(conv.get(section) or {})
            merged.update(value)
            conv[section] = merged
        else:
            conv[section] = value


def load(app, env=None):
    """Conventions of an application, with the environment override merged in when env is given."""
    conv = _read_raw(app)
    overrides = conv.pop("env", None) or {}
    block = overrides.get(env) if env else None
    if isinstance(block, dict):
        _merge_env(conv, block)
    return conv


def _filled(value):
    """True when a value holds some text."""
    return value is not None and bool(str(value).strip())


def is_confirmed(entry):
    """True when the entry is confirmed and names who confirmed it and when."""
    if not isinstance(entry, dict) or entry.get("status") != "confirmed":
        return False
    return _filled(entry.get("confirmed_by")) and _filled(entry.get("confirmed_on"))


def _items(conv, section):
    """(key, entry) pairs of a section whose entries are dicts."""
    body = conv.get(section) or {}
    return [(key, entry) for key, entry in body.items() if isinstance(entry, dict)]


def _members_by_dim(store, cubes):
    """Lower-case member names per dimension, over every cube that has the dimension."""
    out = {}
    for cube in cubes:
        for d in store.dims(cube):
            names = out.setdefault(d["dim"], set())
            names.update(str(m["name"]).lower() for m in store.members(cube, d["dim"]))
    return out


def _subvar_names(store, cubes):
    """Sub-var names over every cube."""
    names = set()
    for cube in cubes:
        names.update(store.subvars(cube).keys())
    return names


def _member_missing(members, dim, member):
    """True when the member is not in the dimension (case-insensitive)."""
    return member is None or str(member).lower() not in members.get(dim, set())


def _check_members(conv, members):
    """Problems for glossary and default members that the snapshot does not have."""
    problems = []
    for key, entry in _items(conv, "glossary"):
        for ref in entry.get("members") or []:
            if _member_missing(members, ref.get("dim"), ref.get("member")):
                problems.append("glossary.%s: member %s not found in dimension %s"
                                % (key, ref.get("member"), ref.get("dim")))
    for dim, entry in _items(conv, "defaults"):
        if _member_missing(members, dim, entry.get("member")):
            problems.append("defaults.%s: member %s not found in dimension %s" % (dim, entry.get("member"), dim))
    return problems


def _check_confirmed(conv):
    """Problems for entries marked confirmed without confirmed_by or confirmed_on."""
    problems = []
    for section in ENTRY_SECTIONS:
        for key, entry in _items(conv, section):
            if entry.get("status") != "confirmed":
                continue
            for field in ("confirmed_by", "confirmed_on"):
                if not _filled(entry.get(field)):
                    problems.append("%s.%s: confirmed but no %s" % (section, key, field))
    return problems


def _check_time_words(conv, subvar_names):
    """Problems for time words whose sub-var is not in the snapshot."""
    return ["time_words.%s: sub-var %s not in the snapshot" % (key, entry.get("subvar"))
            for key, entry in _items(conv, "time_words")
            if entry.get("subvar") not in subvar_names]


def validate(conv, store):
    """Problems of the conventions against the active snapshot; ["no snapshot"] when there is none."""
    cubes = store.cubes()
    if not cubes:
        return ["no snapshot"]
    members = _members_by_dim(store, cubes)
    problems = _check_members(conv, members)
    problems += _check_confirmed(conv)
    problems += _check_time_words(conv, _subvar_names(store, cubes))
    return problems


def _pick(names, wanted):
    """The member name equal to wanted (case-insensitive), or None."""
    if wanted is None:
        return None
    lookup = dict((str(n).lower(), n) for n in names)
    return lookup.get(str(wanted).lower())


def _proposal(member, evidence):
    """A proposed default entry."""
    return {"member": member, "status": "proposed", "evidence": evidence}


def _default_for(store, cube, dim, kind):
    """A proposed default for a Scenario, Version or Year dimension of one cube, or None."""
    names = [m["name"] for m in store.members(cube, dim)]
    if kind == "Scenario":
        return _first_pick(names, SCENARIO_PICKS, dim)
    if kind == "Version":
        return _first_pick(names, VERSION_PICKS, dim)
    value = store.subvars(cube).get("CurYr")
    found = _pick(names, value)
    if found is None:
        return None
    return _proposal(found, "sub-var CurYr is %s, a member of %s" % (found, dim))


def _first_pick(names, picks, dim):
    """The first wanted member that exists, as a proposed entry with its evidence."""
    for wanted, reason in picks:
        found = _pick(names, wanted)
        if found is not None:
            return _proposal(found, "member %s exists in %s; %s" % (found, dim, reason))
    return None


def _propose_defaults(store, cubes, defaults):
    """Add proposed defaults for Scenario, Version and Year dimensions that have none."""
    for cube in cubes:
        for d in store.dims(cube):
            if d["type"] not in DIM_TYPES or d["dim"] in defaults:
                continue
            entry = _default_for(store, cube, d["dim"], d["type"])
            if entry is not None:
                defaults[d["dim"]] = entry


def _propose_time_words(store, cubes, time_words):
    """Add proposed time words for the known sub-vars that exist and have no entry yet."""
    seen = {}
    for cube in cubes:
        for name, value in store.subvars(cube).items():
            seen.setdefault(name, (cube, value))
    for name, phrase in TIME_WORD_SUBVARS:
        if name in seen and phrase not in time_words:
            cube, value = seen[name]
            time_words[phrase] = {"subvar": name, "status": "proposed",
                                  "evidence": "sub-var %s is %s in %s" % (name, value, cube)}


def propose(store, conv):
    """A copy of the conventions with proposed defaults and time words added; existing keys are never changed."""
    out = copy.deepcopy(conv)
    cubes = store.cubes()
    _propose_defaults(store, cubes, out.setdefault("defaults", {}))
    _propose_time_words(store, cubes, out.setdefault("time_words", {}))
    return out


def save(app, conv):
    """Write the conventions of an application to its file, atomically; an existing env block is kept unless conv has one."""
    if "env" not in conv:
        old_env = _read_raw(conv.get("app") or app).get("env")
        if old_env:
            conv = dict(conv, env=old_env)
    folder = conventions_dir()
    os.makedirs(folder, exist_ok=True)
    path = _path(app)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(conv, f, ensure_ascii=False, indent=2, sort_keys=False)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


class SectionNotConfirmable(KeyError):
    """The section holds no confirmable entries (a KeyError, as an unknown section always was)."""

    def __str__(self):
        return str(self.args[0]) if self.args else ""


def confirm(app, section, key, by, today=None):
    """Mark one existing entry confirmed by a named person on a date (default today) and save the file."""
    if by is None or not str(by).strip():
        raise ValueError("confirm needs the name of the person who confirms")
    if section not in ENTRY_SECTIONS:
        raise SectionNotConfirmable("Section '%s' cannot be confirmed; confirmable sections are %s."
                                    % (section, ", ".join(ENTRY_SECTIONS)))
    conv = _read_raw(app)
    entry = (conv.get(section) or {}).get(key)
    if not isinstance(entry, dict):
        raise KeyError("%s.%s not found in %s" % (section, key, app))
    entry["status"] = "confirmed"
    entry["confirmed_by"] = str(by).strip()
    entry["confirmed_on"] = today or datetime.date.today().isoformat()
    save(app, conv)
    return conv

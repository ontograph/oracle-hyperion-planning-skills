"""Phrase resolution, ask rules, default members.

Contract: docs/contracts.md section 5.
Order of matching: time phrases, confirmed glossary entries, exact name/code/label/alias, prefix,
description and fuzzy (difflib, cutoff 0.8; candidates only, never picked). Nothing is guessed:
an unclear phrase goes to `ambiguous` (with `candidates`) or `unmatched`. Scenario, Version and Year
get a default only from a CONFIRMED convention; otherwise they are reported in `missing`.
"""
import difflib

import conventions
import sem_text
import sem_time

FUZZY_CUTOFF = 0.8
MAX_WINDOW = 6
MIN_PREFIX = 3
MIN_FUZZY = 4
MAX_CANDIDATES = 5
SPECIAL_TYPES = ("Scenario", "Version", "Year")
EXACT_KINDS = ("name", "code", "label", "alias")
# Question words that are never members (stopwords are dropped silently; these are reported in `ignored`).
FILLER = frozenset([
    "value", "values", "number", "numbers", "figure", "figures", "amount", "amounts", "data",
    "find", "match", "matches", "word", "words", "explain", "describe", "total", "totals", "sum",
    "no", "not", "yes", "per",
])


# ---------------------------------------------------------------- tokens


def _quoted_parts(text):
    """The inner texts of the quoted spans of a question."""
    parts = sem_text.normalize(text).split('"')[1::2]
    return set(p for p in parts if p.strip())


def _clean(token):
    """An unquoted token without apostrophes at its edges."""
    return token.strip("'")


def _scan(text):
    """(tokens, quoted flags) of a question; a quoted span is one token and is never split."""
    quoted = _quoted_parts(text)
    words, flags = [], []
    for token in sem_text.tokens(text):
        is_quoted = token in quoted
        word = token if is_quoted else _clean(token)
        if word:
            words.append(word)
            flags.append(is_quoted)
    return words, flags


# ---------------------------------------------------------------- the snapshot index


def _kind_group(kind):
    """name, code, label or alias for the vocab kinds `name`, `code`, `label:X`, `alias:X`; else the kind."""
    return str(kind).split(":", 1)[0]


def _rank(group):
    """Exact-match rank: names and codes beat labels and aliases."""
    return 0 if group in ("name", "code") else 1


_EXACT_SQL = "(" + " OR ".join("kind = '%s' OR kind LIKE '%s:%%'" % (g, g) for g in EXACT_KINDS) + ")"
_LABEL_SQL = "(kind = 'label' OR kind LIKE 'label:%' OR kind = 'alias' OR kind LIKE 'alias:%')"
_DESC_SQL = "(kind = 'description' OR kind LIKE 'description:%')"
_COLS = "rowid AS rid, dim, member, kind, text, norm"
_MAX_CHAR = u"\U0010ffff"


class _Index(object):
    """Lazy lookups over the vocabulary of one cube: every question reads only the rows it needs (SQL on the norm index)."""

    def __init__(self, store, cube):
        self.store = store
        self.cube = cube
        self.build = store._active_id() if cube else None
        self.dim_names = {}
        for d in (store.dims(cube) if cube else []):
            self.dim_names[sem_text.normalize(d["dim"])] = d["dim"]
        self._exact, self._labels, self._tops = {}, {}, {}
        self._everything = None

    def _rows(self, where, params):
        """Vocabulary rows of the cube for a condition, in storage order."""
        if self.build is None:
            return []
        sql = "SELECT %s FROM vocab WHERE build=? AND cube=? AND %s ORDER BY rowid" % (_COLS, where)
        return self.store.conn.execute(sql, [self.build, self.cube] + list(params)).fetchall()

    def exact(self, phrase):
        """[(row, group)] of the name/code/label/alias rows whose norm is the phrase."""
        if phrase not in self._exact:
            rows = self._rows("norm = ? AND " + _EXACT_SQL, [phrase])
            self._exact[phrase] = [(r, _kind_group(r["kind"])) for r in rows]
        return self._exact[phrase]

    def prefix(self, phrase):
        """[(row, group)] of exact-kind rows whose norm starts with the phrase (not equal), ordered like the vocabulary."""
        rows = self._rows("norm >= ? AND norm < ? AND norm <> ? AND " + _EXACT_SQL,
                          [phrase, phrase + _MAX_CHAR, phrase])
        first = {}
        for r in rows:
            first.setdefault(r["norm"], r["rid"])
        rows = sorted(rows, key=lambda r: (first[r["norm"]], r["rid"]))
        return [(r, _kind_group(r["kind"])) for r in rows]

    def label(self, dim, member):
        """The readable label of a member: its first label/alias text, else its name."""
        key = (dim, member)
        if key not in self._labels:
            rows = self._rows("dim = ? AND member = ? AND " + _LABEL_SQL, [dim, member])
            self._labels[key] = rows[0]["text"] if rows else member
        return self._labels[key]

    def is_top(self, dim, member):
        """True when the member is a generation-0 member of the dimension."""
        if dim not in self._tops:
            rows = self.store._select("SELECT name FROM members WHERE build=? AND cube=? AND dim=? AND generation=0",
                                      (self.cube, dim)) if self.build is not None else []
            self._tops[dim] = set(r["name"] for r in rows)
        return member in self._tops[dim]

    def has_member(self, dim, member):
        """True when the cube has the member in the dimension."""
        rows = self.store._select("SELECT 1 AS one FROM members WHERE build=? AND cube=? AND dim=? AND name=? LIMIT 1",
                                  (self.cube, dim, member)) if self.build is not None else []
        return bool(rows)

    def has_dims(self):
        """True when the cube has dimensions at all (a glossary reference is not checked otherwise)."""
        return bool(self.dim_names)

    def _fetch(self):
        """(set of exact-kind norms, set of description words)."""
        cur = self.store.conn.cursor()
        cur.row_factory = None
        if self.build is None:
            return set(), set()
        base = "SELECT norm FROM vocab WHERE build=? AND cube=? AND "
        norms = set(r[0] for r in cur.execute(base + _EXACT_SQL, (self.build, self.cube)))
        texts = [r[0] for r in cur.execute(base + _DESC_SQL + " AND length(norm) >= ?",
                                           (self.build, self.cube, MIN_FUZZY))]
        words = set(w for w in " ".join(texts).split() if len(w) >= MIN_FUZZY)
        return norms, words

    def _vocabulary(self, low, high):
        """(exact-kind norms, description words) with a length between low and high; the vocabulary is read once."""
        if self._everything is None:
            self._everything = self._fetch()
        return tuple([t for t in part if low <= len(t) <= high] for part in self._everything)

    def pool(self, phrase):
        """Distinct norms (and description words) that can be close to the phrase (difflib ratio >= cutoff)."""
        la = len(phrase)
        low, high = int(la * 2 / 3.0), int(la * 1.5) + 1
        norms, words = self._vocabulary(low, high)
        drop = dict((ord(c), None) for c in set(phrase))
        pool = {}
        for text in norms + words:
            lb = len(text)
            if lb - len(text.translate(drop)) >= 0.4 * (la + lb):
                pool[text] = True
        return pool

    def entries(self, norm):
        """[(row, group)] behind a close norm: exact-kind rows first, then the first members (by dim, name) with the
        norm as a description word. Only MAX_CANDIDATES members matter to the result, so no more are read."""
        out = list(self.exact(norm))
        sql = ("SELECT dim, member FROM vocab WHERE build=? AND cube=? AND " + _DESC_SQL +
               " AND (' ' || norm || ' ') LIKE ? ESCAPE '\\' GROUP BY dim, member ORDER BY dim, member LIMIT ?")
        if self.build is not None:
            for r in self.store.conn.execute(sql, (self.build, self.cube, "% " + _like_escape(norm) + " %",
                                                   MAX_CANDIDATES)):
                out.append((r, "description"))
        return out


def _like_escape(text):
    """Text safe inside a LIKE pattern (with ESCAPE backslash)."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _build_index(store, cube):
    """The lazy lookup object of one cube."""
    return _Index(store, cube)


def _label(index, dim, member):
    """The readable label of a member: its alias/label text, else its name."""
    return index.label(dim, member)


def _candidate(index, row, matched_on, score):
    """One candidate dict."""
    return {"dim": row["dim"], "member": row["member"], "label": _label(index, row["dim"], row["member"]),
            "matched_on": matched_on, "score": round(score, 2)}


# ---------------------------------------------------------------- the lookups


def _exact_hits(index, phrase):
    """Exact matches of a phrase: ({(dim, member): (rank, group, row)}, True when only a dimension's own name matched)."""
    found, dim_only = {}, False
    is_dim_name = phrase in index.dim_names
    for row, group in index.exact(phrase):
        if is_dim_name and index.is_top(row["dim"], row["member"]) and phrase == sem_text.normalize(row["dim"]):
            dim_only = True
            continue
        key = (row["dim"], row["member"])
        rank = _rank(group)
        if key not in found or rank < found[key][0]:
            found[key] = (rank, group, row)
    return found, dim_only and not found


def _prefix_hits(index, phrase, skip):
    """Members whose name, code, label or alias starts with the phrase (not the members in `skip`): {(dim, member): row}."""
    found = {}
    if len(phrase) < MIN_PREFIX:
        return found
    for row, _group in index.prefix(phrase):
        key = (row["dim"], row["member"])
        if key not in skip and key not in found:
            found[key] = row
    return found


def _fuzzy_hits(index, phrase):
    """Candidates by description word or by close spelling (difflib, cutoff 0.8)."""
    if len(phrase) < MIN_FUZZY:
        return []
    pool = index.pool(phrase)
    best = {}
    for norm in difflib.get_close_matches(phrase, list(pool), n=MAX_CANDIDATES, cutoff=FUZZY_CUTOFF):
        score = difflib.SequenceMatcher(None, phrase, norm).ratio()
        for row, group in index.entries(norm):
            on = "description" if group == "description" else "fuzzy"
            key = (row["dim"], row["member"])
            if key not in best or score > best[key][0]:
                best[key] = (score, on, row)
    ordered = sorted(best.values(), key=lambda b: (-b[0], b[2]["dim"], b[2]["member"]))
    return [_candidate(index, row, on, score) for score, on, row in ordered[:MAX_CANDIDATES]]


def _is_dim_word(index, phrase):
    """True for a dimension's name or its simple plural (account, accounts)."""
    names = index.dim_names
    return phrase in names or (phrase.endswith("s") and phrase[:-1] in names)


# ---------------------------------------------------------------- the resolution state


class _State(object):
    """Collects the result while the phrases are matched."""

    def __init__(self, index, words, flags):
        self.index = index
        self.words = words
        self.flags = flags
        self.done = set()
        self.members = {}
        self.candidates = {}
        self.ambiguous = []
        self.ignored = []
        self.assumed = []
        self.unmatched = []

    def pick(self, dim, member):
        """Add an unambiguous member."""
        names = self.members.setdefault(dim, [])
        if member not in names:
            names.append(member)

    def mark(self, start, span):
        """Mark tokens as handled."""
        self.done.update(range(start, start + span))

    def free(self, start, span):
        """True when none of the tokens is handled yet."""
        return not any(i in self.done for i in range(start, start + span))

    def ask(self, phrase, candidates):
        """Record an ambiguous phrase with its candidates."""
        self.candidates[phrase] = candidates
        if phrase not in self.ambiguous:
            self.ambiguous.append(phrase)


def _add_once(target, value):
    """Append a value when it is not there yet."""
    if value not in target:
        target.append(value)


# ---------------------------------------------------------------- steps


def _time_step(state, text, store, conv, cube):
    """Resolve time phrases; returns the TimeResult. Unresolved time phrases keep their tokens out of the member search."""
    model = store.time_model(cube) if cube else {}
    subvars = store.subvars(cube) if cube else {}
    result = sem_time.parse_time(state.words, model, subvars, conv)
    state.done.update(result["consumed"])
    for phrase in result["unresolved"]:
        _mark_phrase(state, phrase.split())
    for sentence in result["assumed"]:
        _add_once(state.assumed, sentence)
    return result


def _mark_phrase(state, parts):
    """Mark the first free occurrence of the token sequence `parts` as handled."""
    n = len(parts)
    for i in range(len(state.words) - n + 1):
        if state.words[i:i + n] == parts and state.free(i, n):
            state.mark(i, n)
            return True
    return False


def _missing_refs(index, entry):
    """[(dim, member)] of a glossary entry that do not exist in the cube (nothing is checked without a snapshot)."""
    if not index.has_dims():
        return []
    return [(r.get("dim"), r.get("member")) for r in entry.get("members") or []
            if not index.has_member(r.get("dim"), r.get("member"))]


def _glossary_step(state, conv):
    """Confirmed glossary entries: their phrases pick the stored members."""
    entries = []
    for key, entry in (conv.get("glossary") or {}).items():
        if conventions.is_confirmed(entry):
            parts = sem_text.tokens(key)
            gone = _missing_refs(state.index, entry)
            if parts and gone:
                _add_once(state.assumed, "Ignored the confirmed glossary entry '%s': %s not in the cube." % (
                    key, ", ".join("%s/%s" % g for g in gone) + (" is" if len(gone) == 1 else " are")))
            elif parts:
                entries.append((parts, entry))
    entries.sort(key=lambda e: -len(e[0]))
    for parts, entry in entries:
        while _mark_phrase(state, parts):
            for ref in entry.get("members") or []:
                state.pick(ref.get("dim"), ref.get("member"))


def _use_exact(state, phrase, found):
    """Pick the best exact match, or mark the phrase ambiguous when several of the best rank exist."""
    best = min(rank for rank, _g, _r in found.values())
    top = [(key, v) for key, v in found.items() if v[0] == best]
    if len(top) == 1:
        state.pick(*top[0][0])
        return top[0][0]
    cands = [_candidate(state.index, v[2], v[1], 1.0) for _k, v in sorted(top, key=lambda t: t[0])]
    state.ask(phrase, cands)
    return None


def _window_step(state):
    """Multi-word phrases that match a name, label or alias exactly, longest first."""
    n = len(state.words)
    for size in range(min(MAX_WINDOW, n), 1, -1):
        for i in range(n - size + 1):
            _try_window(state, i, size)


def _try_window(state, i, size):
    """Match words i..i+size-1 as one phrase."""
    span = range(i, i + size)
    if not state.free(i, size) or any(state.flags[k] for k in span):
        return
    if state.words[i] in sem_text.STOPWORDS or state.words[i + size - 1] in sem_text.STOPWORDS:
        return
    phrase = " ".join(state.words[i:i + size])
    found, _dim_only = _exact_hits(state.index, phrase)
    if found:
        _use_exact(state, phrase, found)
        state.mark(i, size)


def _single_step(state):
    """Each remaining word or quoted phrase: exact, prefix, then description/fuzzy."""
    for i, word in enumerate(state.words):
        if i in state.done:
            continue
        state.done.add(i)
        if not state.flags[i] and word in sem_text.STOPWORDS:
            continue
        _match_word(state, word)


def _match_word(state, word):
    """Match one phrase against the snapshot and record the outcome."""
    found, dim_only = _exact_hits(state.index, word)
    if found:
        picked = _use_exact(state, word, found)
        if picked is not None:
            _also_prefix(state, word, set(found), picked[0])
        return
    if dim_only or _is_dim_word(state.index, word) or word in FILLER:
        _add_once(state.ignored, word)
        return
    prefix = _prefix_hits(state.index, word, set())
    if prefix:
        _use_prefix(state, word, prefix)
        return
    fuzzy = _fuzzy_hits(state.index, word)
    if fuzzy:
        state.ask(word, fuzzy)
        return
    _add_once(state.unmatched, word)


def _also_prefix(state, word, skip, picked_dim):
    """After an exact pick, note at most one other member of the picked member's dimension that the word is a prefix of.

    The other prefix matches are not listed here; `find` still shows them."""
    for dim, member in sorted(_prefix_hits(state.index, word, skip)):
        if dim == picked_dim:
            _add_once(state.assumed, "also matched %s by prefix" % member)
            return


def _use_prefix(state, word, prefix):
    """A prefix-only match: one member is picked and said so; several members need an ask."""
    keys = sorted(prefix)
    if len(keys) == 1:
        state.pick(*keys[0])
        _add_once(state.assumed, "%s matched %s by prefix" % (word, keys[0][1]))
        return
    state.ask(word, [_candidate(state.index, prefix[k], "prefix", len(word) / float(max(len(prefix[k]["norm"]), 1)))
                     for k in keys])


# ---------------------------------------------------------------- public API


def resolve(text, store, conv, cube=None):
    """Resolve a question to members, time, candidates, ambiguous phrases, ignored words, assumptions and unmatched words."""
    conv = conv or {}
    if cube is None:
        cubes = store.cubes()
        cube = cubes[0] if cubes else None
    words, flags = _scan(text)
    index = _build_index(store, cube)
    state = _State(index, words, flags)
    time_result = _time_step(state, text, store, conv, cube)
    _glossary_step(state, conv)
    _window_step(state)
    _single_step(state)
    return {"members": state.members, "time": time_result, "candidates": state.candidates,
            "ambiguous": state.ambiguous, "ignored": state.ignored, "assumed": state.assumed,
            "unmatched": state.unmatched}


def _picked(resolved):
    """Sorted (dim, member) pairs that a resolution picked."""
    return sorted((dim, m) for dim, names in resolved["members"].items() for m in names)


def resolve_cubes(text, store, conv):
    """Resolve a question against every cube: {"cube", "resolved", "split"}.

    The first cube (outline order) where every phrase matches exactly (no unmatched or ambiguous phrase) wins. When
    several cubes match exactly but pick different members, `split` lists [(cube, resolved)] per distinct resolution and
    the caller asks; else `split` is []. When no cube matches exactly, the cube with the fewest unmatched and ambiguous
    phrases and the most members is used (the first cube on a tie)."""
    cubes = store.cubes()
    if len(cubes) <= 1:
        cube = cubes[0] if cubes else None
        return {"cube": cube, "resolved": resolve(text, store, conv, cube), "split": []}
    results = [(c, resolve(text, store, conv, c)) for c in cubes]
    clean = [(c, r) for c, r in results if r["members"] and not r["unmatched"] and not r["ambiguous"]]
    if clean:
        distinct = []
        for cube, res in clean:
            if _picked(res) not in [_picked(r) for _c, r in distinct]:
                distinct.append((cube, res))
        return {"cube": clean[0][0], "resolved": clean[0][1], "split": distinct if len(distinct) > 1 else []}
    best = min(results, key=lambda cr: (len(cr[1]["unmatched"]), len(cr[1]["ambiguous"]), -len(_picked(cr[1])),
                                         cubes.index(cr[0])))
    return {"cube": best[0], "resolved": best[1], "split": []}


def cube_choices(split):
    """[(cube, [(dim, member)])]: per cube of a split, the members that only its resolution picked (all when none)."""
    out = []
    for cube, res in split:
        others = set(p for c, r in split if c != cube for p in _picked(r))
        own = [p for p in _picked(res) if p not in others] or _picked(res)
        out.append((cube, own))
    return out


# ---------------------------------------------------------------- default POV


def _covered(dim_row, resolved):
    """True when the resolved members or time already name this dimension."""
    if resolved.get("members", {}).get(dim_row["dim"]):
        return True
    time_result = resolved.get("time") or {}
    if dim_row["type"] == "Time":
        return bool(time_result.get("periods"))
    if dim_row["type"] == "Year":
        return bool(time_result.get("years"))
    return False


def _canon(names, wanted):
    """The member name equal to wanted (case-insensitive), or None."""
    target = str(wanted).lower()
    for name in names:
        if name.lower() == target:
            return name
    return None


def _entry_for(conv, dim, dim_type):
    """The defaults entry of a dimension (by name, then by dimension type), or None."""
    defaults = conv.get("defaults") or {}
    entry = defaults.get(dim)
    if not isinstance(entry, dict):
        entry = defaults.get(dim_type)
    return entry if isinstance(entry, dict) else None


def _confirmed_sentence(dim, member, entry):
    """The assumed sentence of a confirmed default."""
    return "%s defaults to %s (confirmed convention, confirmed by %s on %s)." % (
        dim, member, entry.get("confirmed_by"), entry.get("confirmed_on"))


def _proposed_sentence(dim, member, entry):
    """The assumed sentence of a proposed default."""
    evidence = str(entry.get("evidence") or "no evidence recorded").rstrip(".")
    return "%s defaults to %s (proposed convention, not yet confirmed; evidence: %s)." % (dim, member, evidence)


def _convention_default(dim, dim_type, names, conv):
    """(member, sentence, confirmed) from a confirmed or proposed convention whose member exists, else None."""
    entry = _entry_for(conv, dim, dim_type)
    if entry is None:
        return None
    member = _canon(names, entry.get("member"))
    if member is None:
        return None
    if conventions.is_confirmed(entry):
        return member, _confirmed_sentence(dim, member, entry), True
    if entry.get("status") == "proposed":
        return member, _proposed_sentence(dim, member, entry), False
    return None


def _named_default(dim, names):
    """(member, sentence) for a member named No/Unspecified/Total <dim>, else None."""
    for prefix in ("No ", "Unspecified ", "Total "):
        member = _canon(names, prefix + dim)
        if member is not None:
            return member, "%s defaults to %s (a member with that name exists in the dimension)." % (dim, member)
    return None


def _top_default(dim, members):
    """(member, sentence) for the dimension top (generation 0), else None."""
    for m in members:
        if m["generation"] == 0:
            return m["name"], "%s defaults to the dimension top %s (no convention and no No/Unspecified/Total member)." % (
                dim, m["name"])
    return None


def _form_member(store, cube, dim, names, form):
    """The plain member the point of view (else the page) of a form holds for a dimension, with its label text, or None."""
    for axis in ("pov", "page"):
        for row in store.form_axes(form):
            if row["axis"] != axis or row["dim"] != dim or not row["member"]:
                continue
            member = _form_canon(store, cube, dim, names, row["member"])
            if member is not None:
                return member, _form_label(member, row)
    return None


def _form_canon(store, cube, dim, names, text):
    """The member name that a form cell text (a name, a code or an alias) stands for in the dimension, or None."""
    member = _canon(names, text)
    if member is not None:
        return member
    for row in store.vocab(norm=sem_text.normalize(text), cube=cube, dim=dim):
        if row["kind"].split(":")[0] in EXACT_KINDS and row["member"] in names:
            return row["member"]
    return None


def _form_label(member, row):
    """The alias text shown beside a member in a form cell ('TD: Total Department' or 'Total Department'), or ''."""
    text = (row.get("selection") or row["member"] or "").strip()
    code, sep, alias = text.partition(": ")
    label = alias.strip() if sep else text
    return label if label and label.lower() != member.lower() else ""


def _form_shows(store, cube, acc_dim, accounts):
    """Names of the simple forms of the cube that show one of the accounts on a row or column (listing order)."""
    forms = []
    for account in accounts:
        for hit in store.forms_with_member(acc_dim, account):
            if hit["axis"] in ("row", "column") and hit["form"] not in forms:
                info = store.form(hit["form"])
                if info is not None and not info.get("composite") and info.get("cube") in (cube, "", None):
                    forms.append(hit["form"])
    return forms


def _member_text(member, label):
    return "%s (%s)" % (member, label) if label else member


def _form_default(dim, names, ctx):
    """(member, sentence) from the point of view of the forms that show the resolved account, else None.

    ctx = (store, cube, forms, accounts). When the forms disagree the most common member wins and the others are named."""
    store, cube, forms, accounts = ctx
    votes = {}
    for form in forms:
        found = _form_member(store, cube, dim, names, form)
        if found is not None:
            votes.setdefault(found[0], {"label": found[1], "forms": []})["forms"].append(form)
    if not votes:
        return None
    best = sorted(votes, key=lambda m: (-len(votes[m]["forms"]), votes[m]["forms"][0]))[0]
    shows = ", ".join(accounts)
    win = votes[best]
    one = len(win["forms"]) == 1
    sentence = "%s defaults to %s, the point of view of %s %s, which %s %s" % (
        dim, _member_text(best, win["label"]), "form" if one else "forms", ", ".join(win["forms"]),
        "shows" if one else "show", shows)
    others = ["%s (form%s %s)" % (_member_text(m, votes[m]["label"]), "" if len(votes[m]["forms"]) == 1 else "s",
                                  ", ".join(votes[m]["forms"])) for m in sorted(votes) if m != best]
    if others:
        sentence += "; other forms that show it use " + "; ".join(others)
    return best, sentence + "."


def default_pov(cube, resolved, conv, store):
    """Default member for every dimension the question left open; Scenario, Version and Year only from a confirmed convention.

    Order for the other dimensions: confirmed convention, proposed convention, the point of view of the forms that show
    the resolved account, a No/Unspecified/Total member, the dimension top. `guessed` lists the dimensions whose default
    has no confirmed convention and no form behind it."""
    conv = conv or {}
    out = {"members": {}, "assumed": [], "missing": [], "guessed": []}
    dims = store.dims(cube)
    ctx = _form_context(store, cube, dims, resolved)
    for dim_row in dims:
        dim = dim_row["dim"]
        if _covered(dim_row, resolved):
            continue
        members = store.members(cube, dim)
        names = [m["name"] for m in members]
        choice = _choose(dim_row, names, members, conv, ctx)
        if choice is None:
            if dim_row["type"] in SPECIAL_TYPES:
                out["missing"].append(dim)
            continue
        out["members"][dim] = choice[0]
        out["assumed"].append(choice[1])
        if not choice[2]:
            out["guessed"].append(dim)
    return out


def _form_context(store, cube, dims, resolved):
    """(store, cube, forms, accounts): the forms that show the resolved account, or None when there is none."""
    acc = next((d["dim"] for d in dims if d["type"] == "Accounts"), None)
    accounts = list((resolved.get("members") or {}).get(acc) or []) if acc else []
    if not accounts:
        return None
    forms = _form_shows(store, cube, acc, accounts)
    return (store, cube, forms, accounts) if forms else None


def _choose(dim_row, names, members, conv, ctx=None):
    """The default (member, sentence, evidenced) for one dimension, or None; evidenced is False for a guess."""
    dim, dim_type = dim_row["dim"], dim_row["type"]
    found = _convention_default(dim, dim_type, names, conv)
    if dim_type in SPECIAL_TYPES:
        return (found[0], found[1], True) if found is not None and found[2] else None
    if found is not None and found[2]:
        return found[0], found[1], True
    if found is not None:
        return found[0], found[1], False
    from_form = _form_default(dim, names, ctx) if ctx is not None else None
    if from_form is not None:
        return from_form[0], from_form[1], True
    guess = _named_default(dim, names) or _top_default(dim, members)
    return None if guess is None else (guess[0], guess[1], False)

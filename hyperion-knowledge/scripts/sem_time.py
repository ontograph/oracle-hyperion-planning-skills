"""Time phrases to members.

Contract: docs/contracts.md section 5 (sem_time.parse_time). Tokens come from sem_text.tokens.
A time phrase that cannot be resolved is never guessed: its phrase text goes to "unresolved".
Only a confirmed time word (conventions.is_confirmed) resolves "this year", "last year", "this month", "last month".
"""
import re

import conventions
import sem_text

MONTHS = (("jan", "january"), ("feb", "february"), ("mar", "march"), ("apr", "april"), ("may", "may"),
          ("jun", "june"), ("jul", "july"), ("aug", "august"), ("sep", "september"), ("oct", "october"),
          ("nov", "november"), ("dec", "december"))
MONTH_INDEX = {name: index for index, pair in enumerate(MONTHS) for name in pair}
TIME_WORD_KIND = {"this year": "year", "last year": "year", "this month": "month", "last month": "month"}
QUARTER = re.compile(r"^q([1-4])$")
FISCAL_YEAR = re.compile(r"^fy(\d{2})$")
CALENDAR_YEAR = re.compile(r"^(20\d{2})$")
MONTH_PAIR = re.compile(r"^([a-z]+)-([a-z]+)$")
RANGE_LINKS = ("to", "through")


def _hit(span, phrase, consumed, periods=(), years=(), balance=None, assumed=()):
    """One match: the number of tokens it spans, its phrase text and what it adds to the result."""
    return {"span": span, "phrase": phrase, "consumed": consumed, "periods": list(periods),
            "years": list(years), "balance": balance, "assumed": list(assumed)}


def _names(value):
    """A list of member names from a JSON list; anything else is no names."""
    if isinstance(value, (list, tuple)):
        return [str(v) for v in value]
    return []


def _canon(names, wanted):
    """The member name from names equal to wanted (case-insensitive), or None."""
    if wanted is None:
        return None
    target = sem_text.normalize(str(wanted))
    for name in names:
        if sem_text.normalize(name) == target:
            return name
    return None


def _confirmed_words(conv):
    """The confirmed time words of the conventions, keyed by normalized phrase."""
    words = conv.get("time_words") or {}
    return {sem_text.normalize(key): entry for key, entry in words.items() if conventions.is_confirmed(entry)}


def _context(time_model, subvars, conv):
    """The time model, sub-vars and confirmed time words in one place; missing parts are empty."""
    model = time_model or {}
    conv = conv or {}
    months = _names(model.get("months"))
    quarters = model.get("quarters")
    return {"months": months,
            "beg_names": months + _names(model.get("special")),
            "years": _names(model.get("years")),
            "quarters": quarters if isinstance(quarters, dict) else {},
            "dts": model.get("dts") if isinstance(model.get("dts"), dict) else {},
            "subvars": subvars or {},
            "confirmed_words": _confirmed_words(conv)}


def _quarter_months(word, ctx):
    """The month members of a quarter word such as q3, or None when the time model has no such quarter."""
    for name, months in ctx["quarters"].items():
        if sem_text.normalize(name) == word:
            return _names(months)
    return None


def _month_member(word, ctx):
    """The month member of an English month name (3-letter or full, any case), or None."""
    index = MONTH_INDEX.get(word)
    if index is None:
        return None
    accepted = MONTHS[index]
    for month in ctx["months"]:
        if sem_text.normalize(month) in accepted:
            return month
    return None


def _time_word_member(phrase, kind, ctx):
    """The member a confirmed time word points to through its sub-var, or None."""
    entry = ctx["confirmed_words"].get(phrase)
    if entry is None:
        return None
    value = ctx["subvars"].get(entry.get("subvar"))
    names = ctx["years"] if kind == "year" else ctx["months"]
    return _canon(names, value)


def _end_of(words, i, ctx):
    """'end of q3' or 'end of mar': the months of the quarter or the month, with balance point last."""
    if words[i:i + 2] != ["end", "of"] or i + 2 >= len(words):
        return None
    target = words[i + 2]
    phrase = "end of " + target
    if QUARTER.match(target):
        months = _quarter_months(target, ctx)
        if months is None:
            return _hit(3, phrase, False)
        return _hit(3, phrase, True, periods=months, balance="last")
    month = _month_member(target, ctx)
    if month is None:
        return None
    return _hit(3, phrase, True, periods=[month], balance="last")


def _time_word(words, i, ctx):
    """'this year', 'last year', 'this month', 'last month': resolved only by a confirmed time word."""
    phrase = " ".join(words[i:i + 2])
    kind = TIME_WORD_KIND.get(phrase)
    if kind is None:
        return None
    member = _time_word_member(phrase, kind, ctx)
    if member is None:
        return _hit(2, phrase, False)
    if kind == "year":
        return _hit(2, phrase, True, years=[member])
    return _hit(2, phrase, True, periods=[member])


def _opening(words, i, ctx):
    """'opening balance' is the BegBalance member when the time model has it."""
    if words[i:i + 2] != ["opening", "balance"]:
        return None
    member = _canon(ctx["beg_names"], "BegBalance")
    if member is None:
        return _hit(2, "opening balance", False)
    return _hit(2, "opening balance", True, periods=[member])


def _ytd_members(dts):
    """The members of the YTD dynamic time series from the time model, or [] when there are none."""
    value = None
    for key, entry in dts.items():
        if sem_text.normalize(key) == "ytd":
            value = entry
    if isinstance(value, str) and value.strip():
        return [value]
    if isinstance(value, list):
        return [str(v) for v in value if str(v).strip()]
    return []


def _ytd(words, i, ctx):
    """'ytd', 'year-to-date' or 'year to date' as the YTD dynamic time series."""
    if words[i] in ("ytd", "year-to-date"):
        span = 1
    elif words[i:i + 3] == ["year", "to", "date"]:
        span = 3
    else:
        return None
    phrase = " ".join(words[i:i + span])
    members = _ytd_members(ctx["dts"])
    if not members:
        return _hit(span, phrase, False)
    return _hit(span, phrase, True, periods=members)


def _quarter(words, i, ctx):
    """A quarter word such as q3: its months."""
    word = words[i]
    if not QUARTER.match(word):
        return None
    months = _quarter_months(word, ctx)
    if months is None:
        return _hit(1, word, False)
    return _hit(1, word, True, periods=months)


def _month(words, i, ctx):
    """A month name: its month member. A name the model does not have is left alone for the caller."""
    member = _month_member(words[i], ctx)
    if member is None:
        return None
    return _hit(1, words[i], True, periods=[member])


def _fiscal_year(words, i, ctx):
    """'fy13' is FY13; '2013' is FY13 when FY13 exists in the time model; otherwise left alone."""
    word = words[i]
    fy = FISCAL_YEAR.match(word)
    if fy:
        member = _canon(ctx["years"], "FY" + fy.group(1))
        if member is None:
            return _hit(1, word, False)
        return _hit(1, word, True, years=[member])
    calendar = CALENDAR_YEAR.match(word)
    if not calendar:
        return None
    member = _canon(ctx["years"], "FY" + calendar.group(1)[2:])
    if member is None:
        return None
    return _hit(1, word, True, years=[member], assumed=["%s read as %s." % (word, member)])


MATCHERS = (_end_of, _time_word, _opening, _ytd, _quarter, _month, _fiscal_year)


def _first_hit(words, i, ctx):
    """The first matcher that recognises a time phrase at token i, or None."""
    for matcher in MATCHERS:
        hit = matcher(words, i, ctx)
        if hit is not None:
            return hit
    return None


def _range_words(words, i):
    """(span, first, last) of a month range at token i, or None: 'jul to sep', 'jul-sep', 'from jul to sep', 'july through september'."""
    j = i + 1 if words[i] == "from" else i
    if j >= len(words):
        return None
    if words[j] in MONTH_INDEX and j + 2 < len(words) and words[j + 1] in RANGE_LINKS and words[j + 2] in MONTH_INDEX:
        return (j + 3 - i, words[j], words[j + 2])
    pair = MONTH_PAIR.match(words[j])
    if pair and pair.group(1) in MONTH_INDEX and pair.group(2) in MONTH_INDEX:
        return (j + 1 - i, pair.group(1), pair.group(2))
    return None


def _expand(first, last, ctx):
    """The model months from first to last inclusive, in model order; None when a month is missing or last comes first."""
    start = _month_member(first, ctx)
    end = _month_member(last, ctx)
    if start is None or end is None:
        return None
    names = ctx["months"]
    if names.index(end) < names.index(start):
        return None
    return names[names.index(start):names.index(end) + 1]


def _take_range(words, i, ctx, result):
    """Expand a month range at token i into result; returns the tokens it spans, or 0 when there is no expandable range there."""
    rng = _range_words(words, i)
    if rng is None:
        return 0
    span, first, last = rng
    phrase = " ".join(words[i:i + span])
    months = _expand(first, last, ctx)
    if months is None:
        result["unresolved"].append(phrase)
        return 0
    sentence = "%s to %s read as %s." % (months[0], months[-1], ", ".join(months))
    _apply(result, _hit(span, phrase, True, periods=months, assumed=[sentence]), i)
    return span


def _add_unique(target, values):
    """Append the values that are not in the target yet, keeping order."""
    for value in values:
        if value not in target:
            target.append(value)


def _apply(result, hit, start):
    """Add one match to the result: resolved phrases mark their tokens consumed, others go to unresolved."""
    if not hit["consumed"]:
        result["unresolved"].append(hit["phrase"])
        return
    result["consumed"].extend(range(start, start + hit["span"]))
    _add_unique(result["periods"], hit["periods"])
    _add_unique(result["years"], hit["years"])
    _add_unique(result["assumed"], hit["assumed"])
    if hit["balance"]:
        result["balance_point"] = hit["balance"]


def parse_time(tokens, time_model, subvars, conv):
    """Time members of a question: periods, years, balance point, consumed token indexes, unresolved phrases, assumptions."""
    words = [sem_text.normalize(t) for t in (tokens or [])]
    ctx = _context(time_model, subvars, conv)
    result = {"periods": [], "years": [], "balance_point": None, "consumed": [], "unresolved": [], "assumed": []}
    i = 0
    while i < len(words):
        span = _take_range(words, i, ctx, result)
        if span:
            i += span
            continue
        hit = _first_hit(words, i, ctx)
        if hit is None:
            i += 1
            continue
        _apply(result, hit, i)
        i += hit["span"]
    return result

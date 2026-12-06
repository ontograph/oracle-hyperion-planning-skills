"""Number semantics: time balance, variance, never-sum rules.

Contract: docs/contracts.md section 6. Builds the plain-English notes and the
aggregation rule for one member, from its member_info properties.
"""

MAX_SAYS = 4
PERCENT_TYPES = ("percentage", "ratio")
SKIP_WORDS = {"missing": "missing", "zeros": "zero", "missing and zeros": "missing and zero"}


def _prop(props, key):
    """Return the stripped, lower-cased property, or None when missing or unknown."""
    value = props.get(key)
    if value is None:
        return None
    text = str(value).strip().lower()
    return text or None


def _time_kind(props):
    """Map TimeBalance to (kind, aggregation); kind is None when unknown."""
    tb = _prop(props, "TimeBalance")
    if tb is None:
        return None, "none"
    if tb == "flow":
        return "flow", "sum"
    if tb == "first":
        return "first", "first"
    if tb in ("balance", "fill"):
        return tb, "last"
    if tb == "average":
        return "average", "average"
    if tb.startswith("weighted average"):
        return "weighted", "average"
    return None, "none"


def _is_percent(props):
    """True for percentage-like accounts (DataType or PlanningAccountType)."""
    return _prop(props, "DataType") == "percentage" or _prop(props, "PlanningAccountType") in PERCENT_TYPES


def _skip_sentence(props):
    """Sentence naming a SkipValue other than none, or None."""
    word = SKIP_WORDS.get(_prop(props, "SkipValue") or "")
    if word is None:
        return None
    return ("Skip value '%s': %s periods are skipped when picking the first/last value."
            % (str(props["SkipValue"]).strip(), word))


def _time_sentence(kind, label, periods):
    """The sentence describing how the time balance aggregates."""
    many = len(periods) > 1
    period = periods[0] if periods else "the selected period"
    if kind == "flow":
        return "%s is a flow account, so periods add up." % label
    if kind == "balance":
        if many:
            return "%s is a balance account: show each period's balance, do not add them." % label
        return "%s is a balance account, so %s means the closing balance (last period), not a sum." % (label, period)
    if kind == "first":
        if many:
            return "%s is a first-period account: show the opening/first period's value, do not add them." % label
        return "%s is a first-period account, so %s means the opening/first period, not a sum." % (label, period)
    if kind == "fill":
        return "%s is a fill account: it fills missing periods from the last value, so do not add periods." % label
    if kind == "average":
        return "%s is averaged over the periods." % label
    return "%s is a weighted average over days." % label


def _is_begbalance(name):
    """True when a period name is BegBalance (any case)."""
    return str(name).strip().lower() == "begbalance"


def notes(props, periods, years, member_label):
    """Return the notes and aggregation rule for one member.

    Result: {"say": [sentences, at most 4], "aggregation": sum|last|first|average|none,
    "never_sum": bool}. Missing properties are unknown and produce no sentence.
    """
    props = props or {}
    label = str(member_label)
    periods = list(periods or [])
    years = list(years or [])
    say = []

    beg = [p for p in periods if _is_begbalance(p)]
    if beg:
        periods = [beg[0]]
        say.append("BegBalance is the opening balance and lies outside YearTotal.")

    kind, aggregation = _time_kind(props)
    if _is_percent(props):
        kind, aggregation = None, "none"
        say.insert(0, "%s is a percentage, so it is not summed or averaged across periods." % label)
    elif kind is not None:
        say.insert(0, _time_sentence(kind, label, periods))

    if kind in ("balance", "first", "fill") and len(years) > 1:
        say.append("Balances are never added across years.")
    if kind in ("balance", "first", "fill", "average"):
        skip = _skip_sentence(props)
        if skip:
            say.append(skip)
    if _prop(props, "VarianceReporting") == "expense":
        say.append("%s is an expense: spending below plan is favourable." % label)
    if _prop(props, "DataType") == "smart list":
        say.append("%s holds Smart List values; show the label, not the code." % label)

    never_sum = aggregation != "sum" and (len(periods) > 1 or len(years) > 1)
    return {"say": say[:MAX_SAYS], "aggregation": aggregation, "never_sum": never_sum}

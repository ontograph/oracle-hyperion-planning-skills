# Contracts of the knowledge skill (R1.1)

Builders read **this file and their card only**. Changing this file is the architect's job. If something here is unclear or
wrong, stop and ask. Do not invent an interface.

This file describes the code as it is after R1.1 and review round 11 (2026-12-06). Where the code and an older version of this
file disagreed, the code won; the differences are listed in "Changed in R1.1" and "Changed in review round 11" at the end.

Paths: `skills/hyperion-knowledge/scripts/*.py` (modules), `skills/hyperion-knowledge/tests/` (tests, fixtures).
Every test file starts with:
```python
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
```
and ends with `if __name__ == "__main__": unittest.main()`. A card's "Done" command is
`PY <tests/test_x.py>` (PY: Python 3.9 or newer), which must end with `OK` (unittest prints `OK`).
All tests: `tests/run_tests.py`. Python 3.9 syntax gate: `tests/check_py39.py`.

## 0. Environment variables used by tests (always set to temp folders in tests)

| Variable | Meaning |
|---|---|
| `HYPERION_CONN_DIR` | connection store folder (connection manager); tests must set it to a temp folder |
| `HYPERION_KNOWLEDGE_DIR` | snapshot folder override (see `kstore.base_dir`) |
| `HYPERION_CONVENTIONS_DIR` | conventions folder override (see `conventions.conventions_dir`) |
| `HYPERION_API_PY` | folder of the API clients; default works (`hyperion_conn.find_api()`: `api/python` next to the skills folder, else `install.json`) |

API clients are imported with: `import hyperion_conn; sys.path.insert(0, hyperion_conn.API)` and then
`from hyperion_sv import SmartView, SmartViewError, SmartViewTransportError, WRITE_OR_EXECUTE`, `from hyperion_xmla import Xmla`,
`from hbr_parse import parse_hbr`. `scripts/_paths.py` puts `hyperion-connections/scripts` and the API folder on `sys.path`:
`import _paths` once at the top of a module.

## 1. Outcomes (`answer.py`)

An **Outcome** is a plain dict:
```python
{"status": "ok" | "ask" | "stop",
 "source": str,               # "From DEV data (connection dev-admin, role admin)"; first key after status in RESULT
 "say": [str],                # sentences for the user, in order, at most 6 (more raises ValueError)
 "assumed": [str],            # one sentence per default or ignored word
 "data": dict | None,         # small details for follow-ups
 "csv": str | None,           # absolute path of a saved table
 "question": str | None,      # ask only
 "options": [{"label": str, "rerun": str}],   # ask only
 "next": str | None,          # the command to run next, or None
 "code": int}                 # exit code: ok/ask -> 0; stop -> given code (default 3; 0 for build progress)
```
Functions: `ok(source, say, assumed=(), data=None, csv=None)`, `ask(source, question, options, say=())` (empty question or
empty options -> `ValueError`), `stop(source, say, next_cmd=None, code=3)`, `fmt_number(x, kind="currency")` (kind: `currency`
2 decimals, `percent` 1 decimal, `count` 0 decimals; thousands separator `,`; half-up rounding; no `%` sign added; accepts
str/float/int; `""`/None/non-numeric -> `"#Missing"`), `emit(outcome, more=False) -> int` (prints `RESULT {json}` as the LAST
line, `ensure_ascii=False`, key order: status, source, say, assumed, question, options, next, csv, data; omits None/empty keys
except status/source/say; returns `outcome["code"]`).

Command helpers (used for `next` and `rerun`):
- `quote_arg(text, windows=None) -> str`: one argument quoted with `shlex.quote` on **every** OS (Claude Code runs commands in
  bash everywhere, Git Bash on Windows); `windows` is accepted and changes nothing. An argument with a newline, carriage return
  or NUL raises `ValueError` (the CLI replaces newlines in questions by spaces; a follow-up that still cannot be quoted is not
  offered). This is the only quoting helper (`value_query` and `knowledge` use it).
- `full_command(args, script, windows=None, python=None) -> str`: interpreter (`sys.executable` unless `python` is given),
  absolute script path, then the arguments, each quoted with `quote_arg`; with `windows` (None = this OS) the interpreter and
  script paths use forward slashes.

Limits: RESULT at most 2048 bytes UTF-8 (8192 with `more=True`). Shrink in this order until it fits: drop `data`, keep only the
first 3 `assumed`, keep only the first 4 `say`, cut each `say` sentence to 200 characters, cut `question` to 300 characters,
drop trailing options one by one (at least 2 stay), then cut option labels to 60 characters. Never shrink status, source,
next or any `rerun`.

**Full commands.** Modules build `next` and `rerun` as bare arguments quoted with `quote_arg` (`build --app Vision`,
`value 'cash in Q3'`); `knowledge.py` splits them with `shlex.split`. Before printing,
`knowledge.py` turns every `next` and every option's `rerun` into a full runnable command with `answer.full_command`:
interpreter + absolute path of `knowledge.py` + the arguments + the original `--conn`, `--app` and `--more` when they were given
and are not already there. The model runs them exactly as printed.

## 2. Snapshot store (`kstore.py`)

`base_dir()` -> snapshot folder: env `HYPERION_KNOWLEDGE_DIR`; else on Windows `%LOCALAPPDATA%\Hyperion\knowledge` (fallback
`~\AppData\Local\Hyperion\knowledge`); else `<hyperion_conn.DIR>/knowledge` (Linux `~/.config/hyperion/knowledge`, macOS
`~/Library/Application Support/Hyperion/knowledge`, or `$HYPERION_CONN_DIR/knowledge`).
`db_path(connection, app, base=None)` -> `<base>/<connection>/<app>.db` (names sanitized to `[A-Za-z0-9._-]`).
`SCHEMA_VERSION = 3`. `CONNECT_TIMEOUT_S = 30` (sqlite busy timeout). `KEEP_OK_BUILDS = 3`.

`class Store`: `Store.open(connection, app, base=None)` creates the folder (mode 700 on POSIX) and the file (mode 600, also the
`-wal`/`-shm` files), sets the journal mode (WAL when the file system allows it, else DELETE), creates the tables, and creates
the indexes only when the file is new or has the current schema version; writes `meta` (schema_version, connection, app) for a
new file. `.close()`; `.schema_ok()` (False when `meta.schema_version` differs). Every read returns empty when `schema_ok()` is
False.

Tables (build = INTEGER build id; every table except `meta` and `builds` has a `build` column and an index on it):
```
meta(key PRIMARY KEY, value)                      schema_version, connection, app
builds(id INTEGER PRIMARY KEY AUTOINCREMENT, status, role, started, finished, state, signals, counts, warnings)
         status: running | ok | failed; times ISO "YYYY-MM-DDTHH:MM:SS" local; state/signals/counts/warnings are JSON text
dims(build, cube, dim, type)                      type from EnumDims: Accounts|Time|Year|Scenario|Version|Entity|None|...
members(build, cube, dim, name, generation, parent, ord)       outline order = ord; parent is a member name or NULL
vocab(build, cube, dim, member, kind, text, norm)   kinds written by the build: name | code | alias:<table> | label:<table> |
         description (a non-empty member description of EnumMembersForDimForCube; no UDA is collected by any request)
props(build, cube, dim, member, json)             json of hyperion_sv member_info() (+ "_dim"); Accounts/Scenario/Version only
smart_lists(build, list_id, name)
smart_list_entries(build, list_name, value, name, label, ord)
subvars(build, cube, name, value)
time_model(build, cube, json)
rules(build, rule_id, name, kind, plan_type, script_hash, json)    kind: rule | ruleset
rule_forms(build, rule_name, form, rule_type, run_on_save, run_on_load, hide_prompt, use_mru, rtp, ord, flags)
         flags 1/0, NULL = the server did not send it; ord = position in the form's rule list; flags = JSON of all attributes
forms(build, form, folder, cube, read_only, hidden, composite, description, props)
         read_only/hidden 1/0, NULL = unknown; composite 1/0; props = JSON of GetFormProperties
form_axes(build, form, axis, dim, member, selection, ord)
         axis: pov | page | row | column; member = plain member name, NULL for a function such as IDescendants(...);
         selection = the raw text; at most 2000 members per form axis and dimension
form_parts(build, form, part_form, ord)           parts of a composite form
```
Unique indexes (current schema only): `members(build, cube, dim, name, COALESCE(parent,''))`,
`vocab(build, cube, dim, member, kind, norm)`, `props(build, cube, dim, member)`, `dims(build, cube, dim)`,
`subvars(build, cube, name)`, `time_model(build, cube)`, `smart_lists(build, list_id)`, `rule_forms(build, rule_name, form)`,
`forms(build, form)`, `form_axes(build, form, axis, dim, ord)`, `form_parts(build, form, part_form)`. Plain indexes:
`form_axes(build, dim, member)`, `vocab(build, norm)`, `vocab(build, cube, dim, member)`. Rows are inserted with
`INSERT OR IGNORE`, so a repeated unit adds no duplicates.

Build lifecycle: `begin_build(role) -> build_id` (status running, state `{"stage": "dims", "cursor": {}}`);
`resume() -> (build_id, state) | None` (the newest running build; a `failed` build is not resumed);
`commit_chunk(build_id, state, rows)` where `rows = {table: [ {column: value, ...}, ... ]}` (the store adds `build`; an unknown
table or column raises `ValueError`) — one transaction, also stores `state` (JSON); `finish_build(build_id, signals, counts,
warnings)` sets status ok and finished (this makes the build **active**) and prunes: keep the newest 3 `ok` builds and delete
the rows of older ones and of `failed` builds; `fail_build(build_id, reason)` (status failed, warnings `{"reason": ...}`);
`active_build() -> dict | None` (newest `ok` build row with JSON fields decoded).

Reads (all use the active build; return `[]`/`None`/`{}` when there is none):
`cubes()`, `dims(cube)` -> `[{dim, type}]`, `members(cube, dim)` -> `[{name, generation, parent, ord}]`,
`vocab(norm=None, kind_prefix=None, cube=None, dim=None)` -> `[{cube, dim, member, kind, text, norm}]`,
`props(cube, dim, member)` -> dict, `smart_lists()` -> `[{list_id, name, entries:[{value, name, label}]}]`,
`subvars(cube)` -> `{name: value}`, `time_model(cube)` -> dict, `rules(kind=None)` -> `[{rule_id, name, kind, plan_type,
script_hash, **json}]`, `rule_forms(rule_name)` -> `[form]`.
Form reads: `forms()` -> `[{form, folder, cube, read_only, hidden, composite, description}]` by name; `form(name)` -> that row
or None (exact name); `form_axes(name)` -> `[{axis, dim, member, selection, ord}]` in the order pov, page, row, column;
`form_parts(name)` -> `[part_form]`; `forms_with_member(dim, member)` -> `[{form, axis, dim, member, selection}]` (dim None =
any dimension); `rule_forms_full(rule_name=None, form=None)` -> `[{rule_name, form, rule_type, run_on_save, run_on_load,
hide_prompt, use_mru, rtp, ord, flags}]` (flags decoded).

There is no live cache: `live_cache`, `cache_get` and `cache_put` were removed.

Staleness: `staleness(build, signals, now=None, max_age_days=7) -> [reason]`. `build` is the `active_build()` dict, `signals` the
current live signals `{"outline_stamp": {cube: str}, "last_refresh_job": str|None, "rule_hash": str|None}`. Reasons:
`no_build` (build is None; nothing else is checked), `outline` (an outline stamp of a cube that the build also has differs, or
`last_refresh_job` is newer than `build.finished`), `rules` (rule_hash differs), `age` (older than max_age_days). A signal that
is None/missing is not compared. A schema mismatch is reported by `schema_ok()`, not here.
The code still compares a `schema_stamp` field if one is present, but **no code produces `schema_stamp`** (XMLA
`LAST_SCHEMA_UPDATE` and `GetApplicationInfo` are not read), so in practice only `outline_stamp` is compared.

## 3. Build state and collectors (`sem_build.py`)

Collectors take `sv`, an object with the `hyperion_sv.SmartView` methods (tests pass `tests/fakes.FakeSV`). Every collector
**returns rows** `{table: [dict, ...]}` and does not write to the store.

Allow-list: `ALLOWED = frozenset({...})` of Smart View request names the builder may send:
`ConnectToProvider ListServers ListApplications OpenApplication ListCubes OpenCube EnumDims EnumAliasTables EnumAliases
EnumMembersForDimForCube GetMemberInformation GetEnumerations GetOutline ExportBusinessRuleXML EnumBusinessRules
EnumBusinessRulesForForm ListDocuments EnumJobs GetJobDetails Logout GetApplicationInfo GetFormMembers GetFormProperties`.
(`GetApplicationInfo` is allowed but no code sends it.)
`REFUSED = frozenset(hyperion_sv.WRITE_OR_EXECUTE | {"GetFormSlice", "GetCompositeForm", "GetFormGridNoData"})`: the three
return cell data (GetCompositeForm the full slice of every part; it may also trigger run-on-load rules). `ALLOWED & REFUSED` must be empty (asserted at import).
`GuardedSmartView(SmartView)` overrides `request(name, inner="", raw=False, ecid=None)`: a name not in `ALLOWED` raises
`SmartViewError("not-allowed", ...)`; then calls the parent.

`EnumDims` is sent as the real client sends it, with `<cube>` and `<alsTbl>Default</alsTbl>`.

`is_dead_connection(err) -> bool`: True for a `SmartViewTransportError` and for a `SmartViewError` with code `20001` (the
session expired or has no valid credentials). Such errors are treated as transport errors everywhere: they propagate, they
count no failure strike, and the build stays resumable.

Collectors: `collect_dims(sv, cube)`, `collect_members(sv, cube, dim, exclude_dims=())` (one EnumMembersForDimForCube; also
`description` vocab rows from its `<descriptions>` list),
`collect_aliases(sv, cube, dim, members, tables, stop=None, pace=None)` (one request per alias table for all members),
`collect_member_info(sv, cube, dim, members, stop=None, pace=None)` (a SmartViewError of one member that is not a dead
connection is a warning `member M: <code>` and is skipped), `collect_smart_lists(sv, pace=None)`, `collect_outline(sv, cube)`
-> `{subvars, outline_stamp}`, `collect_rule_repository(sv, plan_types)` -> `{rules}`,
`collect_form_rules(sv, forms, rule_names, stop=None, pace=None)` -> `{rule_forms, warnings, done}` (rows with the attach flags),
`collect_form(sv, info)` and `collect_forms(sv, infos, stop=None, pace=None)` -> `{forms, form_axes, form_parts, warnings,
done}`. A composite form (list type 16) is stored from its listing only (`composite = 1`, no `form_parts` rows, no request):
neither ListDocuments nor GetFormProperties lists the parts, and GetCompositeForm is refused. A simple form is read with
`GetFormProperties` and `GetFormMembers`. A SmartViewError of one form is a warning and the form is still stored from its listing. Nothing reads cell
data. `stop()` is asked inside the loops (the in-loop budget check); `pace()` before each request.
`collect_rules(sv, plan_types)` (rules plus one unbounded form walk) is kept for tests only; the build does not call it.

`derive_time_model(dims_rows, members_rows) -> dict`: `{"months": [...outline order], "quarters": {"Q1": [...]}, "years": [...],
"dts": {"YTD": name}, "special": ["BegBalance"]}` from the Time and Year dimensions of one cube. Quarters are the members named
Q1..Q4 and their children are the months; years are the non-root members of Year dimensions.

`rules_signature(rule_rows) -> str | None`: sha256 over the sorted `name` + `script_hash` of all rules; the `rule_hash` signal.

Stages in order: `dims`, `members`, `aliases`, `props`, `smartlists`, `outline`, `rules`, `forms`, `done`.
Units of work: dims and outline one cube; members one dimension; aliases 200 members (`ALIAS_BATCH`) per dimension and table;
props 25 members (`BATCH`) of Accounts/Scenario/Version dimensions; smartlists all; rules three phases (repository export, the
form walk, then forms in batches of 20, `FORM_BATCH`); forms two phases (the form walk, then forms in batches of 20). The form
walk (ListDocuments) runs **once per build**: its result is kept in `state.form_infos`/`state.form_names` and reused.
A dimension whose member list is identical to the same dimension of an earlier cube is fetched once: its aliases and props are
copied from that cube (`counts.reused_dims`). Dimensions in the conventions' `exclude_dims` are not collected.

State (JSON in `builds.state`): `{"stage", "cursor", "progress": {"done", "total"}, "cubes", "dims", "stamps", "stamps0",
"warnings", "reuse", "alias_tables", "rule_names", "form_names", "form_infos", "failures"}`.

`build(sv, store, app, role, budget_s=60, clock=time.monotonic, throttle_per_s=5, sleep=time.sleep) -> Outcome`:
1. **Lock.** `BuildLock(path, stale_s=600, now=time.time)` on `<db path>.lock`: created with `O_EXCL`, holds `"<pid> <token>"`.
   If another build holds it -> `busy_outcome(source, app)` = `stop(source, ["A build of APP is already running. ..."],
   code=0)` with no `next`, and nothing is touched. A lock not touched for 600 s (`LOCK_STALE_S`) is taken over: staleness is
   checked again, a fresh temp lock replaces it with `os.replace`, and the lock is ours only when the file then holds our
   token. `release()` removes the file only while it holds our token. The lock is touched after every unit. When the caller
   already holds the lock and hands it in with `with handed_lock(lock):` (knowledge.py does), `build` uses that lock and
   does not take or release its own.
2. **Resume or begin.** Resumes `store.resume()`; a running build started more than 12 hours ago (`MAX_RUNNING_HOURS`) is
   failed and a new one begins (the outcome then starts with a sentence saying so).
3. **Units.** Runs the stages, calling `store.commit_chunk` after each unit. No unit (and, inside the member, alias and form
   loops, no request) starts once `clock()` passes start + budget_s - 30 (`REQUEST_TIMEOUT_S`), so the last request still ends
   inside the budget; it then returns `stop(source, ["Build NN% done (stage S)."], next_cmd="build --app APP",
   code=0)`.
4. **Outline stamps.** The outline timestamp of each cube is read at the start (dims stage) and again at the outline stage. If
   they differ, a warning `outline of CUBE changed during the build` is added; the **start** stamp is stored as the signal, so
   the next check reports the snapshot as stale.
5. **Finish.** Collects the signals (`outline_stamp`, `last_refresh_job` from `EnumJobs`, `rule_hash`), the counts (cubes, dims,
   members, vocab, props, smart_lists, subvars, rules, rule_forms, forms, form_axes, form_parts, excluded_dims, reused_dims)
   and the warnings, calls `store.finish_build` and returns `ok(...)`.

Errors: a transport error or a dead session propagates and the build stays running (resumable; `fail_build` is not called).
Any other exception in a unit counts one **failure strike** for that stage and cursor (kept in `state.failures`); the third strike
on the same cursor (`MAX_UNIT_FAILURES = 3`) fails the build. The exception is raised in every case. `build` returns
`stop(..., code=3)` when the application has no cubes.
`sv.logout()` is always called in a `finally` by the caller (`knowledge.py`), not by `build`.

## 4. Conventions (`conventions.py`)

`conventions_dir()` -> env `HYPERION_CONVENTIONS_DIR`; else `<_wrk>/knowledge/conventions` when `<_wrk>/api` exists
(`_wrk` = three folders above the real path of `scripts`); else `<kstore.base_dir()>/conventions`.
File `<dir>/<app>.json` (app sanitized to `[A-Za-z0-9._-]`):
```json
{"app": "Vision",
 "glossary":   {"revenue": {"members": [{"dim": "Account", "member": "4110"}], "status": "confirmed", "confirmed_by": "NAME", "confirmed_on": "2026-12-07"}},
 "defaults":   {"Scenario": {"member": "Forecast", "status": "proposed", "evidence": "..."}, "Version": {...}, "Year": {...}},
 "time_words": {"this year": {"subvar": "CurYr", "status": "confirmed", "confirmed_by": "NAME", "confirmed_on": "..."}},
 "exclude_dims": ["Employee"],
 "number_format": {"currency": 2, "percent": 1},
 "env": {"prod": {"defaults": {"Version": {"member": "Final", "status": "confirmed", "confirmed_by": "NAME", "confirmed_on": "..."}}}}}
```
`ENTRY_SECTIONS = ("glossary", "defaults", "time_words")`: the only sections whose entries can be confirmed.
`load(app, env=None) -> dict` (missing file -> `{"app": app}` with empty sections; the `env` overrides are merged per top-level
section and per key); `is_confirmed(entry) -> bool` (status == "confirmed" and confirmed_by and confirmed_on);
`validate(conv, store) -> [problem str]`; `propose(store, conv) -> conv` (adds `proposed` entries for defaults and time words;
never writes `confirmed`; never overwrites); `save(app, conv)` (atomic; keeps an existing `env` block unless `conv` has one);
`confirm(app, section, key, by, today=None) -> conv` (`by` empty -> `ValueError`; a section not in `ENTRY_SECTIONS` ->
`SectionNotConfirmable` (a `KeyError`); a missing entry -> `KeyError`; sets status confirmed, confirmed_by, confirmed_on).
`knowledge.py build`, after a build that ends `ok`, writes `propose(store, load(app))` with `save` when the application has no
conventions file yet (entries `proposed` only) and adds the sentence "Proposed conventions written to PATH; nothing is confirmed
until the owner confirms it."; an existing file is never touched. No CLI verb calls `validate`.

## 5. Text, time, resolve, defaults (`sem_text.py`, `sem_time.py`, `sem_resolve.py`)

`sem_text.normalize(s) -> str`: casefold; `ё`->`е`; unify quotes and dashes; collapse whitespace; keep quoted text as is.
`tokens(s) -> [str]`; `STOPWORDS` (English and Russian filler words); `content_tokens(s) -> [str]` = tokens without STOPWORDS.

`sem_time.parse_time(tokens, time_model, subvars, conv) -> TimeResult`:
`TimeResult = {"periods": [member names], "years": [member names], "balance_point": "last"|"first"|None,
"consumed": [token indexes], "unresolved": [token], "assumed": [str]}`.
Rules: `q1..q4` -> the quarter's months from `time_model["quarters"]`; `end of q3` -> the quarter's months with
`balance_point = "last"`; month names (English, 3-letter or full) and month ranges -> month members; `fy13`, `2013` -> `FY13`
when it is in `time_model["years"]`; `this year` / `last year` / `this month` / `last month` -> the sub-var named in a
**confirmed** `conv["time_words"]` entry (else the phrase stays in `unresolved`); `ytd`/`year to date` ->
`time_model["dts"]["YTD"]` when present, else `unresolved`; `opening balance` -> `BegBalance`.

`sem_resolve.resolve_cubes(text, store, conv) -> {"cube", "resolved", "split"}`: resolves against every cube; the first cube
where every phrase matches exactly (no unmatched or ambiguous phrase, at least one member) wins; several such cubes that pick
different members -> `split` = `[(cube, resolved)]` and the caller asks (`value_query.cube_ask`, options repeat the question with
the members only that cube has); no exact cube -> the cube with the fewest unmatched and ambiguous phrases and the most members
(first cube on a tie). `value`, `explain` (member) and `trace` use it. `cube_choices(split) -> [(cube, [(dim, member)])]`.

`sem_resolve.resolve(text, store, conv, cube=None) -> Resolved`:
```python
Resolved = {"members": {dim: [member names]}, "time": TimeResult-like dict,
            "candidates": {phrase: [{"dim", "member", "label", "matched_on", "score"}]},
            "ambiguous": [phrase], "ignored": [token], "assumed": [str], "unmatched": [token]}
```
Matching order: time phrases, then glossary (confirmed entries only), then exact `name`/`code`/`label`/`alias` match, then
prefix, then description/fuzzy (`difflib`, cutoff 0.8; fuzzy only to `candidates`). Exact and prefix lookups go through SQL on
the `vocab(build, norm)` index; fuzzy runs over distinct norms only. Ties across dimensions or of equal rank -> `ambiguous`.
`default_pov(cube, resolved, conv, store) -> {"members": {dim: member}, "assumed": [str], "missing": [dim], "guessed": [dim]}` (`guessed` = dims defaulted with no confirmed convention and no form evidence; an empty value result names them). Order for non-Scenario/Version/Year dims: confirmed convention, proposed convention, POV/page member of same-cube simple forms that show the resolved account, No/Unspecified/Total member, dimension top:
Scenario/Version/Year (by dimension type) only from a **confirmed** `conv["defaults"]` entry, else the dim goes into `missing`;
other dims: a confirmed or proposed convention (the sentence says which), else a member named "No/Unspecified/Total <dim>",
else the dimension top (generation 0). Each default adds one `assumed` sentence.

## 6. Number semantics (`sem_rules.py`)

`notes(props, periods, years, member_label) -> {"say": [str], "aggregation": "sum"|"last"|"first"|"average"|"none",
"never_sum": bool}`. Flow -> sum; First -> first; Balance and Fill -> last; Average and weighted -> average; never add
Balance/First/Fill across periods or years; percentage-like accounts never sum or average; skip value other than none -> a
sentence; Expense variance -> "below plan is favourable"; `BegBalance` -> "opening balance, outside YearTotal".

## 7. `value` path (`value_query.py`)

`build_mdx(app, cube, axes_members, slicer_members, store) -> str`; `run_value(question, xmla, store, conv, source) -> Outcome`:
resolve -> ask on `unmatched` words (named first), `ambiguous` phrases or a `missing` Scenario/Version/Year (options carry bare
`value "..."` reruns; `knowledge.py` makes them full commands; an option whose new question would be empty is not offered, and
no option left -> stop with guidance) -> MDX -> `xmla.mdx(stmt, app)` -> `sem_rules.notes` -> `ok`.
More than 20 cells (`MAX_CELLS`) -> the grid is saved as `value-YYYYMMDD-HHMMSS.csv` in the snapshot folder and summarized.
A value is never changed except by `fmt_number`. An empty result says "no data for <members>", never 0.

## 8. Rule text (`rule_text.py`)

`describe_rule(name, store, last_run=None) -> {"say": [str] (at most 6), "data": {...}, "found": bool}`. Uses `store.rules()`,
the stored rule json (`{"script", "variables", "steps"}`) and `store.rule_forms(name)`. Facts: kind, plan type, FIX scopes,
assignment targets, runtime prompts, sub-vars with their build-time values, containing rule sets, forms attaching it, last run.
**`knowledge.py` does not pass `last_run`** (the job console is not read for rules), so every answer says
"last run: no run seen in the job console". An unknown name gives `found` False and up to 3 near names.

## 9. Forms and trace (`forms_text.py`)

Reads only the snapshot. Facts come from form definitions (`GetFormMembers`, `GetFormProperties`, the ListDocuments listing,
`EnumBusinessRulesForForm`) and from rule text. No cell data is read and no rule is run. Composite forms say "Composite parts
not read".

`describe_form(name, store) -> {"say": [str] (at most 8), "data": {...}, "found": bool}`: kind (form or composite), plan type,
read-only (yes/no/unknown), description, one sentence per axis (POV, page, rows, columns), composite parts, attached rules
with when they run (on save, on load, prompts hidden), and a closing sentence that no data was read and no rule was run.
Exact name first, then case-insensitive; unknown -> `found` False and up to 3 near names. `data`: name, folder, plan_type,
composite, read_only, description, axes `{axis: [{dim, members}]}`, parts, rules `[{rule, type, run_on_save, run_on_load,
hide_prompt, use_mru, order}]`.

`forms_in(text, store) -> [form]`: forms named in the text as whole words (longest first). `is_separator(name) -> bool`: a layout
row made only of punctuation (such as `x-----x`), not a real member.

`trace(text, store, resolved_members) -> {"say": [str] (at most 8, the last is the basis sentence), "data": {"edges": [...]}}`
**(v0, text-level)**. `resolved_members` = `[{"member", "dim", "cube"}]` (plain names accepted). For each member: forms that
show the member itself (exact) or an ancestor (approx, up to 20 levels; sentence "<member> is not shown itself, but its
ancestor <A> is on: ..."), whether it can be entered there, and rules whose
assignment targets name it or an ancestor, with the forms that run those rules on save. For each form named in `text`: the
attached rules that run on save and what they write. At most 60 edges, de-duplicated.

Edge shape:
```python
{"from": str, "to": str,
 "kind": "SHOWS" | "INPUTS" | "ATTACHED" | "WRITES",
 "evidence": str,              # e.g. "form F, row axis, Account (ancestor X)" or "rule R, script line 12, target ..."
 "confidence": "exact" | "approx"}
```
- `SHOWS` form -> `Dim:member`: the member (exact) or an ancestor (approx) is on an axis of the form.
- `INPUTS` form -> `Dim:member`: only for the member itself (never via an ancestor), only for a level-0 member (no children in
  the members table of that cube/dimension), on a row or column of a form that is not known to be read-only, and not when the
  stored properties name a storage of dynamic calc, label only or shared. `exact` only when the form is known not read-only and
  the member is known to be stored ("It can be entered on"); else `approx` ("It may be entered on"). The captured
  GetMemberInformation answers carry no storage key, so in practice INPUTS is `approx`. A parent gets SHOWS only and the sentence
  "<member> is shown (it is a parent, so it is calculated, not entered) on form ...".
- `ATTACHED` form -> rule: from `EnumBusinessRulesForForm`, with the run flags in the evidence; `approx` when `run_on_save` is
  unknown (NULL). Unknown flags are said as "when it runs is not known", never as "not run on save".
- `WRITES` rule -> `Dim:member` or target text: an assignment target in the rule text (not a full calc parse; `approx` for an
  ancestor). The script line is the first line that holds the target's first member in quotes; when not found, the evidence
  has no line number.

v0 limits: no region graph, no FIX expansion, no aggregation lineage, no member formulas, no cell-level input flags (V1). These
are ADR-001 / R3.

## 10. CLI (`knowledge.py`)

`knowledge.py <verb> [question words] [--conn NAME] [--app APP] [--more] [--restart] [--section S --key K --by NAME]`.
Verbs: `value "<q>"`, `explain "<q>"` (rule or rule set, form, Smart List, member; a name that is both a rule and a form ->
ask), `find "<q>"` (members, rules, forms), `trace "<q>"` (v0, section 9), `build` (`--restart` fails an unfinished build first),
`status`, `conventions confirm --section S --key K --by NAME`, `daily` (hook only).
`--conn` is removed with `hyperion_conn.take_conn_arg(sys.argv)` before argparse. Source line:
`hyperion_conn.use(CONN_ARG, need="data")` -> `(name, public, label)`; `source` = `"From <ENV> data (<rest of label>)"`.
`--app` is optional when exactly one application has a finished snapshot for the connection; several -> ask; none -> stop
(code 2) with a template build command. Exit code = `emit(outcome)`. Every outcome goes through the full-command step (section 1)
and one log line (section 12). A Python exception never prints a traceback: it becomes a stop (section 14).

Snapshot checks before `value`/`explain`/`find`/`trace`/`status`/`conventions`: no file -> stop with `next` build (code 3);
another schema version -> stop "made by another version. Build it again." with `next` build; no finished build -> stop with
`next` build (code 0 when a build is running, else 3).

`build`: opens Smart View with request timeout 30 s and **no retry**; then takes the build lock (another build holds it -> the
busy stop, nothing touched); with the lock held: a file with another schema version is deleted and built new, `--restart`
marks the running build failed, `sem_build.build` runs with the lock handed in and budget 60 s minus the time spent connecting,
proposed conventions are written (section 4), and a file left with no finished build and no committed unit is deleted; then
the lock is released. The session is always logged out.
`status`: age, counts, then the live signals (outline stamps, refresh job, rule hash) when the server answers; reasons as in
section 2; a stale snapshot gets a sentence with the full build command and `next` build. It also says how many
Scenario/Version/Year dimensions have no confirmed default (`data.unconfirmed_defaults`).
`explain` of a member: label, parent, properties, notes, aliases and a stored description (no UDAs: none is collected).
`conventions confirm`: needs `--section` in `ENTRY_SECTIONS`, `--key` and a non-empty `--by` (else stop, code 2); the entry must
exist (else stop, code 3).

## 11. Daily check (`knowledge.py daily`, ADR-004)

Stamp file `<base_dir>/daily.json`: `{"date": "YYYY-MM-DD", "lines": [str], "unresolved": bool}`. Same local day -> print nothing
(or only the stored lines if `unresolved`) and exit 0. Lock file `<base_dir>/daily.lock`, wait up to 1 s, then exit silently; a
lock older than 60 s is removed. Budget 15 s total, at most 5 s per request, no retries, at most 5 applications (snapshots with a
finished build). Output at most 4 lines of plain text; one line per application:
`Hyperion knowledge (checked YYYY-MM-DD HH:MM): <CONN> <App> snapshot is fresh (built <time>).` Stale lines name the reasons and
the full build command. Unreachable server or a missing password -> one line and no stamp. An application whose live check was
incomplete gives no line; when no line or not all applications were checked, no stamp is written (the check runs again in the
next session). **Always exit 0.**

## 12. Log (`klog.py`)

`log(event, base=None)` appends one JSON line to `<base_dir>/knowledge.log`: `{"t", "verb", "q" (normalized), "members" (resolved
names), "status", "ms", "code"}`. Only these keys are written. No values or numbers. Rotates at 5 MB, keeps 3 files (`.1`, `.2`).

## 13. Fakes and fixtures (`tests/fakes.py`, `tests/fixtures/`, `tests/replay.py`)

`FakeSV(answers=None)` subclasses `GuardedSmartView`; `_post(xml, name)` returns bytes: `answers[name]` (bytes, a fixture file name,
or a callable `(xml) -> bytes`) else the default fixture `tests/fixtures/<name>.xml`. Records every request name in `.sent`.
`FakeXmla(rows_by_query=None)` has `mdx(stmt, catalog)`. `make_store(tmp, build=True)` returns an open `Store` (connection "dev",
application "Vision") with one finished build made by `sem_build.build()` from the fixtures. `tests/replay.py` serves real captured
answers from `api/xml_examples`, `api/python/fixtures` and `api/python/xmla_fixtures` through the real parsers. Synthetic fixtures
carry `synthetic` in their file name.

## 14. Exit codes and secrets

0 ok (also ask, build progress, a build already running, an unfinished snapshot), 2 setup/usage (bad command line, connection
not set up, unexpected error), 3 not found / nothing matched / stop, 4 server or network error. `daily` always exits 0.
Never print or log passwords, tokens or session ids. Never write to the Hyperion server. `LaunchBusinessRule`, `GetFormSlice`,
`GetCompositeForm`, `GetFormGridNoData` and every request in `hyperion_sv.WRITE_OR_EXECUTE` are refused before anything is sent.

## Changed in R1.1

| Area | Before (R1 contract) | Now (code) |
|---|---|---|
| Schema | `SCHEMA_VERSION = 1` | `3`; an older file is deleted and rebuilt by `build` |
| Cache | `live_cache` table, `cache_get`, `cache_put` | removed |
| New tables | — | `forms`, `form_axes`, `form_parts`; `rule_forms` gained `rule_type, run_on_save, run_on_load, hide_prompt, use_mru, rtp, ord, flags` |
| Indexes | none named | unique indexes per table (members include `COALESCE(parent,'')`), `vocab(build, norm)`; `INSERT OR IGNORE` |
| Store | WAL | WAL, else DELETE journal; sqlite timeout 30 s |
| Allow-list | 21 requests | adds `GetFormMembers`, `GetFormProperties`, `GetCompositeForm` |
| EnumDims | client default | sent with `<alsTbl>Default</alsTbl>` |
| Stages | ... `rules`, `done` | ... `rules` (repo, walk, batches of 20), `forms`, `done` |
| Budget | `budget_s=90` | `budget_s=60`, checked inside member/alias/form loops; request timeout 30 s, 1 retry |
| Concurrency | none | build lock file `<db>.lock`, stale after 600 s; a second build gets a stop (code 0) |
| Old builds | `MAX_RUNNING_DAYS` | `MAX_RUNNING_HOURS = 12`: older running build is failed and restarted |
| Errors | transport errors keep the build resumable | also an expired session (code 20001); other errors: 3 strikes per cursor fail the build |
| Restart | — | `build --restart` |
| Outline stamp | read at the outline stage | read at the start and compared at the outline stage; start stamp stored |
| Signals | `outline_stamp`, `schema_stamp`, `last_refresh_job`, `rule_hash` | `schema_stamp` is not produced; `rule_hash` = `rules_signature()` |
| Time model | not specified | `derive_time_model()` |
| Shared dims | fetched per cube | fetched once when the member list is identical; aliases/props copied |
| Conventions | `confirm(app, section, key, by)` | plus `ENTRY_SECTIONS` and `SectionNotConfirmable` |
| Commands | `next`/`rerun` were bare arguments | full commands via `answer.full_command` / `quote_arg` |
| Rule text | last run from the job console | `last_run` never supplied; always "no run seen" |
| Forms | R2 | `forms_text.describe_form`, `explain` and `find` for forms |
| `trace` | stop: later release | v0 text-level lineage (section 9) |
| RESULT shrink | 3 steps | 4th step: cut `say` sentences to 200 characters |
| Daily check | — | lock older than 60 s removed; no stamp when the check was incomplete or unreachable |

## Changed in review round 11

| Area | Before | Now |
|---|---|---|
| Quoting | `list2cmdline` on Windows; a second double-quote helper in `value_query` | `shlex.quote` on every OS, forward-slash paths on Windows, one helper; newline/NUL refused |
| Allow-list | `GetCompositeForm` allowed | `GetCompositeForm`, `GetFormGridNoData` refused (cell data); composites stored without parts |
| Build lock | pid only; takeover by delete + create; release always deletes | pid + token, re-checked atomic takeover, release only with our token; knowledge.py holds it around reset/restart/clean-up |
| Budget | units until start + budget_s; 1 retry | no unit/request after start + budget_s - 30; no retry |
| Form walk | twice per build | once, kept in the build state |
| Cubes | `value`/`explain`/`trace` resolved in the first cube | `resolve_cubes` over all cubes, ask when cubes disagree |
| Reruns | `trace ""` could be offered | options with an empty question are dropped; none left -> stop |
| RESULT shrink | question/options never shrunk | question 300 chars, trailing options (keep 2), labels 60 chars |
| Trace | parents and any member "can be entered"; ancestor sentence without the member; unknown flags = not run; line 1 | INPUTS for level-0 only (approx when storage unknown); parent sentence; named ancestor sentence; unknown flags said so; no guessed line |
| Vocab | no `description`; explain read `uda` | `description` from EnumMembersForDimForCube; UDA claim removed |
| Conventions | never proposed | first ok build writes a proposed file; `status` counts unconfirmed defaults |

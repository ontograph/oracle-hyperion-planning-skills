# Implementation plan: Planning knowledge skill (revision 8)

Implements:
- [ADR-003](ADR-003-haiku-first-skill-interface.md) (interface; it wins);
- [ADR-002](ADR-002-planning-semantic-layer.md) (semantic layer);
- [ADR-001](ADR-001-planning-lineage-ontology.md) (lineage);
- [ADR-004](ADR-004-daily-freshness-check.md) (daily check).

**Revision 7 makes the plan cheap to carry out.** The work is cut into small **work packages** with fixed interfaces, inline facts and a mechanical "done" command, so **Claude Haiku** builds most of it. Stronger models are kept for the few packages that need design judgement.

## 1. How the work is run

### 1.1 Who does what

| Role | Model | Does |
|---|---|---|
| **Architect** | Opus | writes `contracts.md` and the module skeletons (R1-00); writes the cards of later releases; reviews contracts |
| **Builder, hard** | Sonnet | packages marked **[S]**: resolver ranking, build orchestration, the MDX answer path, settings-file editing, the calc parser |
| **Builder, routine** | **Haiku** | packages marked **[H]**, about two thirds of all packages |
| **Reviewer** | Sonnet | reads the diff of each [H] package (≤ 400 lines) against its card; approves or returns one list of fixes |
| **Owner** | human | decisions (G-items), conventions, live checks that need the Planning UI, the release go |

### 1.2 Rules every builder follows

These rules are copied into every agent prompt, so builders don't have to read this document.

1. **Read only** the card, `docs/contracts.md` and the files the card lists. Don't read the ADRs.
2. **Standard library only**, and Python 3.9 syntax: no `match`, no `X | Y` type unions at run time, no parenthesized context managers. `tests/check_py39.py` must pass.
3. **No network.** Use the fake transport and the fixtures. Live checks belong to the owner or the architect.
4. **Paths** use `os.path` and work on Windows and POSIX. No shell-specific code.
5. **This server's shell.** No `python -c`, no heredoc into Python, no `find -exec`, no `$VAR` as the command. Put helper scripts in the session scratchpad. The interpreter is `<python3.9+>`.
6. **Done** means the card's done-command prints `OK` and `tests/check_py39.py` passes. Then stop and report: files changed, the test output, and any questions.
7. **If the card is ambiguous, stop and ask.** Never invent an interface. Changing `contracts.md` is the architect's job.
8. **Never** write to the Hyperion server, run rules, or touch `~/.config/hyperion` or the real connection store. Tests use `HYPERION_CONN_DIR` set to a temporary folder.

### 1.3 Card format

```
### ID  title   [H|S]  size S (≤150 lines) | M (≤300 lines)   depends: IDs
Files:      what to create or change (nothing else)
Interface:  exact signatures, from contracts.md
Facts:      what the builder needs to know, inline
Tests:      the cases that must pass (the builder writes them as unittest)
Done:       the command that must print OK
```

### 1.4 Order and parallelism

R1-00 comes first. After it, packages whose dependencies are done can run in parallel, at most 3 builders at a time. Every package ends with tests and a review before anything depends on it.

## 2. Release R0: decisions, verifications, inputs (before code)

| ID | Item | Who | Output |
|---|---|---|---|
| G1 | **Data governance:** answers send Planning numbers, names and rule text to the model provider. Approval or policy needed before use beyond sample data | Owner | Written decision |
| G2 | **Least privilege:** a dedicated read-only developer account for builds and the daily check, instead of `admin`; rotate the admin password | Owner + Hyperion admin | New connection in the manager |
| G3 | **Tell the Hyperion admins** about daily logins, MDX during business hours and session use; agree on times and limits | Owner | Agreement noted |
| G4 | **Version control for `_wrk`** (it isn't a git repository, so conventions and docs have no history) | Owner decides; architect runs `git init` only after approval | Repository, or a backup plan |
| P1 | **Pilot application:** one real application next to Vision, with `exclude_dims` for personal data | Owner | App name and exclusions |
| Q1 | **Real questions:** 20–30 questions from planners, controllers and developers; they become eval cases, stopwords and glossary terms | Owner | `tests/questions_owner.txt` |
| V-set | Read-only checks S3, S6, S7, S8 (R1 needs them); S4, S5, S10, V1, V5 (R2); F1–F5 (daily hook) | Architect (live); owner for V5 (Planning UI) | Results in the ADRs |
| A0 | **Haiku baseline:** 10 questions through the existing skills; pass rate, tool calls, tokens | Architect | Baseline numbers |

**R1 starts after:** G1 (at least for Vision), G2 (or a documented exception), S6/S7/S8, F1, Q1 (≥ 10 questions).

## 3. Release R1: number and meaning questions

**Goal (unchanged):** `value`, `explain` (member, rule), `find`, `build`, `status`, the daily check; Haiku eval ≥ 23/25.

### R1-00 Skeleton and contracts   [Opus]  M   depends: R0
- **Files:**
  - `skills/hyperion-knowledge/` with `scripts/*.py` stubs, each with signatures and docstrings and raising `NotImplementedError`;
  - `docs/contracts.md`;
  - `tests/run_tests.py`, which runs all test files and prints `OK`;
  - `tests/check_py39.py`, which runs `ast.parse(src, feature_version=(3, 9))` on every `.py` file.
- **`contracts.md` defines:**
  - the `RESULT` shapes for `ok`/`ask`/`stop`;
  - the exit codes, as in the other skills: 0 ok, 2 setup, 3 not found, 4 server;
  - the internal data shapes `Member`, `Resolved`, `Outcome`, `BuildState`, `Snapshot` row types;
  - the fake transport API;
  - the allow-list and the refusal list;
  - the snapshot `schema_version`;
  - the log record format.
- **Done:** `tests/run_tests.py` prints `OK` (with stubs skipped) and `check_py39.py` prints `OK`.

### R1-01 Fixtures   [H]  S   depends: R1-00
- **Files:** `tests/fixtures/make_fixtures.py`, and its output in `tests/fixtures/`.
- **Facts:**
  - Copy and trim these answers from `<_wrk>/api/xml_examples/`: `GetMemberInformation`, `EnumAliasTables`, `EnumAliases`, `EnumMembersForDimForCube`, `GetEnumerations`, `GetOutline` (keep `<substVars>`, `<timestamp>`, `<locationAlias>`; cut the rest), `EnumJobs`, `GetJobDetails__2`, `EnumBusinessRulesForForm`, `EnumBusinessRules`, `ListDocuments*`.
  - Copy `api/sample_Vision_HBRRepo.xml` whole.
  - Add **synthetic** member-info answers for a Flow account, an Expense account, a percentage account, a Smart List account, a Scenario and a Version member. Mark them `synthetic` in the file name.
- **Done:** `make_fixtures.py` prints `OK` and lists the files.

### R1-02 Outcome builder   [H]  M   depends: R1-00
- **Files:** `scripts/answer.py`, `tests/test_answer.py`.
- **Interface:** `ok(source, say, assumed=(), data=None, csv=None)`, `ask(source, question, options)`, `stop(source, say, next_cmd=None)`, `fmt_number(x, kind)`, `emit(outcome, more=False)`. `emit` prints `RESULT {json}` and returns the exit code.
- **Facts:**
  - `say` holds at most 6 sentences; `RESULT` is at most 2 048 bytes (8 192 with `more`).
  - Shrink in this order: `data`, then `assumed` beyond 3 entries, then `say` beyond 4 sentences. Never shrink `source`, `status`, `question`, `options` or `next`.
  - Numbers: currency to 2 decimals and percentages to 1, with thousands separators.
- **Tests:** each status; the size limits with oversized data; shrink order; number formats; non-ASCII names (UTF-8).
- **Done:** `python3.13 tests/test_answer.py` → `OK`.

### R1-03 Snapshot store   [S]  M   depends: R1-00
- **Files:** `scripts/kstore.py`, `tests/test_kstore.py`.
- **Facts:**
  - One SQLite file per connection and application.
  - WAL mode.
  - Tables as in `contracts.md`.
  - Builds: `begin_build` → `commit_chunk` (repeated) → `finish_build`. Only `finish_build` makes a build active. Keep the last 3 `ok` builds.
  - `schema_version` mismatch → `open()` returns `stale: "schema"`.
  - Folder: on Windows `%LOCALAPPDATA%\Hyperion\knowledge`, otherwise the connection store folder; files mode 600 on POSIX.
- **Tests:** atomic switch; a crash between chunks (the old build stays active, and a resume continues); pruning; schema mismatch; Windows path with a simulated `os.name`; file mode.
- **Done:** `python3.13 tests/test_kstore.py` → `OK`.

### R1-04 Live cache and staleness fields   [H]  S   depends: R1-03
- **Files:** `kstore.py` (functions `cache_get`, `cache_put`, `staleness`), `tests/test_kstore_cache.py`.
- **Facts:**
  - The cache entry time-to-live is 15 minutes.
  - `staleness(snapshot, signals)` compares the outline timestamp, `LAST_SCHEMA_UPDATE`, the newest cube-refresh job, the rule hash and the age (7 days). It returns a list of reasons.
- **Done:** its test → `OK`.

### R1-05 Conventions   [H]  M   depends: R1-00
- **Files:** `scripts/conventions.py`, `tests/test_conventions.py`.
- **Interface:** `load(app, env)`, `validate(conv, snapshot)`, `propose(snapshot)`, `confirm(app, key, by)`.
- **Facts:**
  - The file is `<_wrk>/knowledge/conventions/<app>.json`.
  - Keys: `glossary`, `defaults`, `time_words`, `exclude_dims`, `number_format`, `env` overrides.
  - Each entry has `status` (proposed or confirmed), `evidence`, `confirmed_by` and `confirmed_on`.
  - `confirm` without `by` → error.
- **Tests:** load with an env override; validate reports unknown members; propose never writes `confirmed`; `confirm` requires `by`.
- **Done:** its test → `OK`.

### R1-06 Collectors A: members and aliases   [H]  M   depends: R1-01, R1-03
- **Files:** `scripts/sem_build.py` (`collect_members`), `tests/test_collect_members.py`.
- **Facts:**
  - Aliases look like `1110: Cash`. Split on the first `": "` into code and label, and keep the full text too.
  - The `Default` and `English` alias tables are identical on Vision; store each.
  - Generations come from `EnumMembersForDimForCube` `gens`.
  - Members of an `exclude_dims` dimension are counted, not stored.
- **Tests:** on the fixtures, 1110 gets code `1110` and label `Cash`; exclusion works.
- **Done:** its test → `OK`.

### R1-07 Collectors B: semantics sources   [H]  M   depends: R1-06
- **Files:** `sem_build.py` (`collect_member_info`, `collect_smart_lists`, `collect_outline`, `collect_rules`), and tests.
- **Facts:**
  - Member info for 1110 is `PlanningAccountType=Asset`, `TimeBalance=Balance`, `VarianceReporting=NonExpense`, `SkipValue=none`.
  - Smart List entries are `names` / `labels` / `vals`, each `|`-separated.
  - `GetOutline` gives `<substVars><var name>value</var>`, `<timestamp>` and `<locationAlias>`.
  - Rules come from `hbr_parse.parse_hbr` (import it from the API folder through `hyperion_conn.API`). Rule-set steps link to rules by **id**.
  - Forms attaching a rule come from `EnumBusinessRulesForForm`.
- **Done:** its tests → `OK`.

### R1-08 Build orchestration   [S]  M   depends: R1-04, R1-07
- **Files:** `sem_build.py` (`build(conn, app, budget_s=90)`), `tests/test_build_chunks.py`.
- **Facts:**
  - Every request name is checked against the allow-list before sending; a refusal-list name raises an error.
  - Requests are throttled to 5 per second.
  - The build stops at 90 s and returns `stop` with `next: "build --app APP"`; each chunk is committed.
  - Sessions always end in `Logout`, in a `finally`.
- **Tests:**
  - With the fake transport, an interruption at every chunk boundary gives the same snapshot as an uninterrupted build.
  - A refused request name raises an error.
  - `Logout` is sent even after an exception.
- **Done:** its test → `OK`.

### R1-09 Text normalizer   [H]  S   depends: R1-00
- **Files:** `scripts/sem_text.py` (`normalize`, `tokens`, `STOPWORDS`), `tests/test_text.py`.
- **Facts:**
  - Case-fold; unify quotes and dashes; keep `code: label` and quoted names whole; `ё`→`е`.
  - Stopwords: English question and filler words plus Russian question words, as a fixed list in the code. Q1's questions add any that are missing.
- **Tests:** 30 phrasings, including Q1's.
- **Done:** its test → `OK`.

### R1-10 Time phrases   [H]  M   depends: R1-09, R1-05
- **Files:** `scripts/sem_time.py` (`parse_time(tokens, time_model, subvars, conv)`), `tests/test_time.py`.
- **Facts:**
  - Q1–Q4 → the quarter members; month names (English) → Period members; "end of Qn" → the last month of the quarter (only used for balance accounts, by R1-13).
  - "FY13" or "2013" → `FY13`.
  - "this year" / "last year" / "this month" → the sub-var named in a **confirmed** `time_words` convention; otherwise the token is left for `ask`.
  - "YTD"/"year to date" → the DTS member if it exists; "opening balance" → `BegBalance`.
- **Done:** its test → `OK`.

### R1-11 Resolver and ask rules   [S]  M   depends: R1-06, R1-09, R1-10, R1-05
- **Files:** `scripts/sem_resolve.py` (`resolve`), `tests/test_resolve.py`.
- **Facts (ADR-003 §2.3):**
  - Phrases are matched first, longest first: time, then glossary, then multi-word aliases.
  - Ranking: an exact name/code/label match beats a prefix match, which beats description or fuzzy matches. Fuzzy matches are candidates only.
  - A cross-dimension tie or an equal-score tie → `ask`.
  - Leftover member-like tokens → `ask`; other leftovers → `assumed: "ignored: …"`.
- **Tests:**
  - "cash" → 1110, with "also matched 1100 by prefix";
  - "Sales East" → 420;
  - an unknown code → `ask` with candidates;
  - a cross-dimension tie → `ask`;
  - 20 of Q1's questions with expected members.
- **Done:** its test → `OK`.

### R1-12 Default POV   [H]  S   depends: R1-11
- **Files:** `sem_resolve.py` (`default_pov(cube, resolved, conv, snapshot)`), tests.
- **Facts:**
  - Scenario, Version and Year are defaulted **only** from a confirmed convention; otherwise the result is `ask`.
  - Other dimensions use a convention, otherwise a "No …"/"Unspecified …"/"Total …" member, otherwise the dimension top.
  - Every default produces one `assumed` sentence naming its evidence.
- **Done:** its test → `OK`.

### R1-13 Number semantics   [H]  M   depends: R1-07
- **Files:** `scripts/sem_rules.py` (`notes(member_props, periods, years)`), tests.
- **Facts:**
  - The time balance table: Flow → sum; First/Balance/Fill → first or last value; Average/weighted → average.
  - Skip value: none / missing / zeros / both.
  - Never sum Balance accounts across periods or years; never sum percentages; `BegBalance` lies outside YearTotal.
  - Variance: Expense → "below plan is favourable".
  - Smart List: label, with the value in brackets. Dates are `yyyymmdd`.
- **Tests:** a table-driven case per rule.
- **Done:** its test → `OK`.

### R1-14 `value` answer path   [S]  M   depends: R1-02, R1-11, R1-12, R1-13
- **Files:** `scripts/value_query.py`, tests with the fake XMLA transport.
- **Facts:**
  - Build one MDX query: the named members on the axes, every other dimension in `WHERE`.
  - Use the existing XMLA client found through `hyperion_conn.API`.
  - Grids with more than 20 cells go to a CSV, and `say` summarizes them.
  - Apply `notes`. Never change a value except formatting it.
- **Tests:** a single cell; a 3-month balance grid gives no total and the balance note; an empty result gives "no data for …", not 0.
- **Done:** its test → `OK`.

### R1-15 Rule description   [H]  M   depends: R1-07
- **Files:** `scripts/rule_text.py`, tests.
- **Facts:**
  - Light tokenizer: comments, `FIX(...)`/`ENDFIX` text, assignment targets (text left of `=` at statement level), `{prompts}`, `&subvars`.
  - No expansion.
  - Rule sets: the steps by id, and the prompts as the union of the steps' prompts.
  - Output: ≤ 6 `say` sentences, with the details in `data`.
- **Tests:** on 3 Vision rules (one `DATACOPY`, one with prompts, one rule set).
- **Done:** its test → `OK`.

### R1-16 CLI wiring   [H]  M   depends: R1-02, R1-08, R1-14, R1-15, R1-05
- **Files:** `scripts/knowledge.py`, tests.
- **Verbs:** `value`, `explain`, `find`, `build`, `status`, `conventions confirm --by`, `daily` (hook-only), plus `--conn`, `--app`, `--more`.
- **Facts:**
  - Use `hyperion_conn.take_conn_arg` / `use(…, need="data")`.
  - `explain` dispatches to a member or a rule by `resolve`.
  - `trace` → `stop` with "available in a later release".
- **Tests:** each verb on fixtures; the exit codes.
- **Done:** its test → `OK`.

### R1-17 Daily check and status   [H]  M   depends: R1-04, R1-16
- **Files:** `knowledge.py` (`daily`, `status`), tests.
- **Facts (ADR-004):**
  - Once per local day, using `daily.json` and a lock (1 s wait, then exit silently).
  - At most 5 apps; 5 s per request; 15 s in total.
  - At most 4 lines of plain text; one line when fresh.
  - An unreachable gate or a missing password gives one line.
  - **Always exits 0.**
- **Tests:** once a day; repeat silent; budget; unreachable; missing password; line limits.
- **Done:** its test → `OK`.

### R1-18 Installer: skill and hook   [S]  M   depends: R1-17
- **Files:** `_wrk/skills/install.py`, `hyperion_check.py` (make `sqlite3` required), tests.
- **Facts:**
  - `--daily-check` merges one `SessionStart` hook (matcher `startup`, timeout 20) into `~/.claude/settings.json`, after a backup. It never removes other entries, and never writes invalid JSON.
  - `--no-daily-check` removes only the entry it added.
  - The command uses the absolute path of `sys.executable` and of `knowledge.py`, both quoted.
  - The installer reports the skill version.
  - It no longer assumes a fixed number of skills.
- **Tests:** merge into an empty file, an existing file and a file with other hooks; removal; backup made; invalid input left untouched.
- **Done:** its test → `OK`.

### R1-19 `SKILL.md` and routing   [H]  S   depends: R1-16
- **Files:**
  - `SKILL.md`, structured as below;
  - one routing line in the descriptions of `hyperion-mdx-query` and `hyperion-form-data`;
  - `tests/test_skill_md.py`, which checks ≤ 120 lines and ≤ 1 500 words.
- **`SKILL.md` sections:**
  1. when to use;
  2. how to run;
  3. pick the verb (2 columns);
  4. read `RESULT`;
  5. ≤ 9 rules, including the daily stale-line rule;
  6. "If Python fails".
- **Done:** its test → `OK`.

### R1-20 Log and schema version   [H]  S   depends: R1-16
- **Files:** `scripts/klog.py`, tests.
- **Facts:**
  - One JSON line per command in the snapshot folder: time, verb, normalized question, resolved members, status, duration, exit code.
  - **No values or numbers.**
  - Rotate at 5 MB and keep 3 files.
- **Done:** its test → `OK`.

### R1-21 Haiku eval runner   [S]  M   depends: R1-16, R1-19
- **Files:** `tests/haiku_eval.jsonl` (25 cases: 10 from Q1, plus the cases from revision 6: cash Q3, version ask, Jul–Sep balances, explain 1110, explain a rule, find receivables, an alias with missing context, an unknown word, no snapshot, conventions confirm, stale line ×2, PROD without a connection, …), `tests/run_haiku_eval.py`.
- **Modes:**
  - `--offline` checks the scripts' outcomes without a model; it runs on every change.
  - `--live` prints the Agent prompts for the architect to run with Haiku against DEV, then scores the transcripts. Gate: ≥ 23/25, 0 forbidden, median ≤ 2 tool calls.
- **Done:** `run_haiku_eval.py --offline` → `OK`.

### R1-22 Live acceptance   [Opus + owner]   depends: all R1
- Build Vision (chunked, interrupted once) and the pilot app (P1).
- **Golden check:** `value` answers for 10 cells match the same cells read by `hyperion-form-data`.
- The live Haiku eval passes the gate and beats the A0 baseline.
- The daily hook was seen in a fresh session (F1).
- A short user guide (one page) and an owner runbook (rebuild, confirm, troubleshoot) are written.
- **The owner's go.**

### R1 summary

| Model | Packages | Share |
|---|---|---|
| Haiku | 01, 02, 04, 05, 06, 07, 09, 10, 12, 13, 15, 16, 17, 19, 20 | 15 of 23 (65 %) |
| Sonnet | 03, 08, 11, 14, 18, 21 | 6 of 23 |
| Opus / owner | 00, 22 | 2 of 23 |

Elapsed time with up to 3 builders in parallel: about **8–10 working days**, including reviews. The longest dependency chain is 00 → 01 → 06 → 07 → 08 → 16 → 17 → 18 → 22.

## 4. Release R2 (cards written by the architect after R1-22)

Planned packages:
- [H] form catalogue collectors;
- [H] `find` for forms;
- [S] `explain` for forms with input candidates (version type, scenario range, `ReadOnly`, cell flags V1);
- [H] form-POV evidence for defaults;
- [H] hierarchy-hazard notes (needs S4);
- [H] data type evaluation order and dates (S5/S10);
- [S] the R2 Haiku eval.

Gate: S4 and V1 (or its fallback).

## 5. Release R3 (cards written after R2)

Planned packages:
- [S] interval sets with shared → base mapping;
- [S] the calc parser;
- [H] parser test tables from 5 developer-reviewed rules;
- [S] the lineage build;
- [H] `trace` direction words and `say` sentences;
- [S] the R3 Haiku eval.

Gate: R2 done; a Planning developer is available for the rule review.

## 6. Later

The items are unchanged: process state (S2), data presence (S9), member formulas, `cld_hr`, cell evidence, export, DEV/PROD diff, an LCM offline source, incremental builds, 11.2, ASO. **New capabilities enter through the existing verbs** and add eval cases.

## 7. Quality gates (every package and release)

- **The package done-command prints `OK`;** `check_py39.py` passes; `run_tests.py` passes; the existing 111 API tests and 16 connection-manager tests still pass.
- **Every [H] package gets a Sonnet review** of its diff against its card before anything depends on it.
- **Release:**
  - `run_haiku_eval.py --offline` passes on every change;
  - the live Haiku eval is the release gate;
  - the golden check against form data passes;
  - the size tests (`SKILL.md`, `RESULT`, `say`) pass.
- **Security tests:** no write or execute request can be built; `Logout` is always sent; the log holds no values; no test touches the real connection store.

## 8. Risks

| Risk | Mitigation |
|---|---|
| Haiku invents interfaces | Fixed `contracts.md` and stubs from R1-00; rule 7 (stop and ask); Sonnet review |
| Python 3.10+ syntax slips in | `check_py39.py` on every package |
| Packages fit badly together | Contract tests in R1-00; R1-16 wiring tests; offline eval on every change |
| Haiku fails on a package twice | Reassign it to Sonnet and record why, so the card can be improved for the next release |
| Real questions differ from Vision | Q1 and the P1 pilot drive tests and acceptance |
| Governance not approved (G1) | R1 stays on sample data only |
| Effort overrun | Releases and packages are independent; R1 is useful alone |

## 9. Review log

| Revision | Change |
|---|---|
| 1–6 | Lineage plan → semantic layer first → small releases → Haiku-first interface → daily check |
| **7** | **Plan made cheap to carry out:** 23 R1 work packages with fixed interfaces, inline facts and done-commands, about 65 % for Haiku and the rest for Sonnet/Opus; builder rules (this server's shell, Python 3.9 gate, no network, stop when unsure); contracts and skeletons first; Sonnet review of Haiku diffs; R0 adds governance (G1–G4), the pilot application (P1) and real questions (Q1); the log, schema version, golden check against form data and user/owner docs added; R2/R3 cards deferred (rolling wave); elapsed R1 time about 8–10 days with 3 parallel builders |
| **8** | **Review of the offline R1 build and plan R1.1** (2026-12-06): four independent reviews (§10.1); consolidated offline plan W1–W7 (§10.2); status table (§10.3); the list of steps before the live run (§10.4); `contracts.md` brought in line with the code; ADR status lines updated; one-page `USER_GUIDE.md` and owner `RUNBOOK.md` added |

## 10. Revision 8: review of the offline R1 build and the consolidated next plan (2026-12-06)

R1-00..R1-21 were built offline (385 tests, offline eval 22/25, 3 model-only). R1-22 was not run: the owner declined the
live build for now. Four independent reviews (overengineering, forgotten items, robustness/performance, test realism and
Haiku usability) produced the findings below.

### 10.1 Findings

| | Finding | Source |
|---|---|---|
| Well | Safety held (allow-list, no guessing Scenario/Version/Year, no summing balances, Logout in finally); contracts-first and the Python 3.9 gate worked; real captured XMLA replays correctly through `value` | all |
| Worst | The user's first request (forms and rules as lineage edges, form definitions as input/output evidence) is not delivered: forms were pushed to R2 and `trace` to R3 | forgotten |
| Worst | `next`/`rerun` are not runnable as printed (no interpreter/script prefix, `--app` dropped, one stop without `next`); asks can hide unmatched words | Haiku |
| Worst | Build would not finish at real scale: rules stage is one unbounded unit, 180 s x 3 request timeout vs a 90 s budget and 120 s tool limit, no build lock (duplicate rows), about 30-90 min per app | robustness |
| Worst | Each question rebuilds the whole vocabulary index: 1.5-3 s at 20k members | performance |
| Forgotten | R0 gates skipped (G1, G2, S6-S8, F1, Q1, A0); Sonnet review per [H] package not recorded; golden check, user guide, runbook missing; docs and contracts not updated; routing lines pointed live sibling skills at an uninstalled skill (reverted 2026-12-06) | forgotten |
| Weak | Offline eval is leaky (`must` matched anywhere in the JSON, value grids keyed per case); no replay of real captured Smart View answers through the build | tests |
| Over | Unused `live_cache`; per-cube re-download of shared dimensions; doc weight (4 ADRs + plan + contracts) | over |

Rejected proposals, with reasons: dropping the daily hook (the owner asked for it; it logs in once a day, not per
session); temp-file rebuild of the build lifecycle (large churn for behaviour that is already tested); replacing
`rule_text` by the raw script (deterministic wording is safer for Haiku); merging all docs now (do it after R1-22).

### 10.2 Consolidated plan R1.1 (offline; nothing touches the server)

Wave 1 (parallel, disjoint files):
- **W1 Build robustness and speed** [S] `sem_build.py`, `kstore.py`: build lock file; rules stage cursor (form batches,
  throttled); request timeout 30 s and 1 retry for builds, budget 60 s, clock checked inside per-member loops; dead-session
  errors count as transport; EnumAliases batch 200 with latency-aware pause; shared dimensions fetched once per app when the
  member list is identical across cubes; outline stamp read at start and compared at finish; WAL result checked with
  DELETE fallback, sqlite timeout 30 s; `MAX_RUNNING_DAYS` -> 12 h; `vocab(build, norm)` index; remove unused `live_cache`.
- **W2 Haiku contract** [S] `knowledge.py`, `value_query.py`, `answer.py`, `SKILL.md`: every `next` and `rerun` is the full
  runnable command (interpreter + script path + verb + all of `--conn`/`--app`); no stop without a usable `next` or a clear
  sentence for the user; an ask names every unmatched word first and offers options for the most important problem; the
  ask carries the source; SKILL.md says this in one line.
- **W3 Replay harness and honest eval** [S] tests only: FakeSV/FakeXmla serving the real captured answers from
  `api/xml_examples`, `api/python/fixtures`, `api/python/xmla_fixtures` with the real parsers, plus a request-shape check;
  eval `must` checked on say/question/assumed/data values (not keys), `forbidden` on all visible text; `test_skill_md`
  routing check inverted until install.

Wave 2:
- **W4 Fast resolve** [S] `sem_resolve.py`, `knowledge.py` (find): exact/prefix through SQL on the norm index, fuzzy over
  distinct norms only, `find` through SQL; target < 300 ms per question at 20k members (benchmark test).
- **W5 Forms collection** [S] `sem_build.py`, `kstore.py`, new `forms_text.py`: allow `GetFormMembers`,
  `GetFormProperties`, `GetCompositeForm` (read-only); `forms` stage writing forms (cube, folder, read-only flag,
  composite parts) and form axes (POV/page/row/column members); attached-rule flags (run on save/load, prompts) on
  `rule_forms`; `forms_text.describe_form` and `forms_text.trace` (text-level lineage v0: where a member is entered or
  shown, what happens on save, with evidence and confidence `exact`/`approx`).

Wave 3:
- **W6 Wiring** [S] `knowledge.py`, `SKILL.md`, eval: `explain` for forms, `find` forms by member, `trace` v0 verb, 4 new
  eval cases.
- **W7 Docs** [Opus] plan status, contracts updated to the code (drift list from the review), ADR status lines, one-page
  user guide and owner runbook.

Gate for R1.1: all suites green, offline eval and replay green, benchmark met, independent review of each wave's diff.
R1-22 (live acceptance) then runs once, with the owner's go, together with A0, Q1 and the golden check.

### 10.3 Status of R1.1 (2026-12-06)

| Package | Status | Evidence in the code |
|---|---|---|
| W1 Build robustness and speed | done | build lock, rules/forms stages in batches of 20, budget 60 s with in-loop checks, request timeout 30 s, no retry (resume handles failures), no new unit in the last 30 s, dead session = transport, 3 strikes per cursor, `MAX_RUNNING_HOURS = 12`, start/finish outline stamps, `live_cache` removed (`tests/test_build_robust.py`) |
| W2 Haiku contract | done | full `next`/`rerun` commands (`answer.full_command`), asks name unmatched words first |
| W3 Replay harness and honest eval | done | `tests/replay.py`, `tests/test_replay.py`; eval checks values, not keys |
| W4 Fast resolve | done | SQL lookups on `vocab(build, norm)`; `tests/test_bench.py` (300 ms per question) |
| W5 Forms collection | done | `forms` stage, tables `forms`/`form_axes`/`form_parts`, `rule_forms` flags, `forms_text.py` (`tests/test_forms.py`) |
| W6 Wiring | done | `explain` for forms, `find` forms by member, `trace` v0 verb, new eval cases |
| W7 Docs | done | `contracts.md` updated to the code, ADR status lines, `USER_GUIDE.md`, `RUNBOOK.md` |
| Review round | done | independent review of W1-W6: 8 defects + 11 doc-time findings fixed, each with a test that failed before; GetCompositeForm and GetFormGridNoData moved to the refused list (they return cell data) |

| R1-22 Live acceptance | done (DEV Vision, 2026-12-06) | read-only build of Vision; golden check 16/16 cells equal to `hyperion-form-data`; live Haiku eval 12/12 |

Test counts (2026-12-06): knowledge suite 524 (5 benchmark tests opt-in with HYPERION_BENCH=1); offline eval 29 cases: 26 pass, 3 model-only; API 111; connection manager 16; installer hook 12. Benchmark at 20k members: exact/prefix 1 ms, fuzzy 0.18 s, find 0.2-0.3 s.

### 10.4 Before the live run

Status 2026-12-06: accepted on DEV Vision 2026-12-06 (read-only build, golden check 16/16 cells, live Haiku eval 12/12). Done: 6 (golden check, 16/16 cells) and 7 (R1-22: build and live eval; the daily hook not yet seen
live). Still open: G1, G2, admin password change, Q1, P1, A0 baseline, F1 (daily hook seen live). In order:

1. **G1** — the owner's written decision on data governance. Until then: sample data (Vision) only.
2. **G2** — a dedicated read-only account for builds and the daily check, or a written exception for using `admin`.
3. **Change the admin password**. Type the new one in the connection manager, never in chat.
4. **Q1** — at least 10 real questions from the owner's planners, controllers and developers, added to `tests/haiku_eval.jsonl`.
5. **A0** — the Haiku baseline: the same questions through the existing skills (pass rate, tool calls, tokens).
6. **Golden check** — `value` answers for 10 cells compared with the same cells read by `hyperion-form-data`.
7. **R1-22** — live acceptance, with the owner's go: build Vision (chunked, interrupted once), the live Haiku eval, the daily
   hook seen in a fresh session (F1).
8. **Install** — only after R1-22 passes: `install.py` (optionally `--daily-check`). Then, and only then, add the routing lines
   back to the descriptions of `hyperion-mdx-query` and `hyperion-form-data` (they were removed on 2026-12-06 because they
   pointed live skills at an uninstalled one).

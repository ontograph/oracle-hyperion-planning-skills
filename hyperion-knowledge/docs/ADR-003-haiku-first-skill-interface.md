# ADR-003: A Haiku-first interface for the knowledge skill

> **Note 2026-12-06 (R1.1).** Built offline: the verbs, the `RESULT` line and `SKILL.md` follow this ADR; `next` and `rerun` are
> now full runnable commands, and `trace` v0 is available. The offline eval passes; the live Haiku eval has not been run.
> The text below is unchanged.

| | |
|---|---|
| Status | **Accepted; accepted on DEV Vision 2026-12-06 (read-only build, golden check 16/16 cells, live Haiku eval 12/12).** Still open: G1, G2, admin password change, Q1, P1, A0 baseline, F1 (daily hook seen live). Before: **Proposed, revision 2** (2026-12-06). Revision 2 specifies free-text handling and adds the daily freshness line ([ADR-004](ADR-004-daily-freshness-check.md)); see §5. |
| Applies to | The skill interface of [ADR-002](ADR-002-planning-semantic-layer.md) (semantic layer) and [ADR-001](ADR-001-planning-lineage-ontology.md) (lineage). Where they disagree, **this ADR wins** on verbs, inputs, outputs and the content of `SKILL.md`. |
| Goal | **Claude Haiku** must answer Planning questions correctly and cheaply. Stronger models gain nothing from a harder interface. |

## 1. Context

The existing Hyperion skills work with Haiku. Tests this session showed:
- a write refused;
- a missing password stopped the task;
- no fallback from PROD to DEV;
- answers that name their source;
- the "If Python fails" rule followed.

They work because:
- every command is one line from a table;
- the script prints one `RESULT` line;
- the rules are short, imperative and testable.

ADR-001 and ADR-002 revision 2 break that pattern in nine places:

| # | Where | Why it fails with Haiku |
|---|---|---|
| H1 | ADR-002 §7 answer rules (time balance, never sum balances, Smart List labels, build-time vs live values) | Rules in the prompt are applied unevenly by small models; one forgotten rule gives a wrong number |
| H2 | ADR-002 §6 `resolve` returns candidates and ambiguities | The model must decide whether to ask, which candidate to prefer and how to phrase the question |
| H3 | A number question = resolve → defaults → MDX → semantics | Four chained tool calls with arguments copied between them: the most error-prone pattern for small models |
| H4 | ADR-001 `CELLSPEC` `Dim=Member Dim=Member` | Requires the model to know dimension names and exact member names |
| H5 | `build` runs for minutes | The Bash tool times out after 2 minutes by default (10 at most); a half-finished build looks like a failure |
| H6 | `RESULT` up to 8 KB, a long `SKILL.md` | Token cost per question; long inputs make small models miss instructions |
| H7 | One Haiku smoke test per release | Not a measure; regressions go unnoticed |
| H8 | `hyperion-mdx-query` and the new skill both answer number questions | Skill routing is ambiguous |
| H9 | Conventions are "confirmed by the owner" | Nothing stops a model from marking an entry confirmed on vague user wording |

## 2. Decision

### 2.1 Rules live in code, not in the prompt

Everything that has to be right is computed by the script:
- member choice, defaults, ambiguity handling;
- time balance, skip value, the across-years rule;
- Smart List labels, date decoding;
- warnings (shared members, build-time vs live sub-vars, partial snapshot);
- the source line.

The script returns **ready-made sentences**. The model relays them and adds nothing to the numbers.

### 2.2 One command per question type

Six verbs in total. Four answer questions; two are maintenance.

| Verb | The user asks | Release | Replaces |
|---|---|---|---|
| `value "<question>"` | a number: "cash at end of Q3 FY13 forecast" | R1 | resolve + defaults + MDX + semantics |
| `explain "<name or question>"` | what is X: a member, account, rule, rule set or form | R1 (member, rule), R2 (form) | `member`, `rule`, `form` |
| `find "<words>"` | which member, form or rule matches these words | R1 (members, rules), R2 (forms) | `resolve` for browsing, `find-form` |
| `trace "<question>"` | where does it come from / what happens on save / what touches X | R3 | `upstream`, `downstream`, `impact` |
| `build` | (maintenance) build or continue the snapshot | R1 | — |
| `status` | (maintenance) is there a snapshot, is it fresh, which conventions are unconfirmed; the same check as the daily hook ([ADR-004](ADR-004-daily-freshness-check.md)), without the once-a-day limit | R1 | — |

`daily` exists only for the `SessionStart` hook (ADR-004). It is not listed in `SKILL.md` and is never run by the model.

**Inputs are free text in the user's words, in one quoted argument.** The script resolves dimensions and members.

**Free-text handling (the riskiest part, so specified):**
1. **Normalize:** case-fold, unify quotes and dashes, keep `code: label` and quoted names whole.
2. **Remove filler words** from a fixed, tested stopword list (English, plus Russian question words): "what", "was", "the", "at the end of", "show me", "please", …
3. **Recognize phrases first, longest first:** time phrases ("end of Q3", "year to date", "this year"), glossary terms, multi-word aliases ("Sales East", "Total Department").
4. **Leftover content words** are handled by their shape:
   - words that look like members (numbers, codes, capitalized words) → `ask` with the nearest candidates;
   - any other leftover word → listed in `assumed` as "ignored: …", so nothing is dropped silently.
5. **The tests** include 50 real phrasings per release: the owner's questions plus paraphrases of the eval cases. `--conn` and `--app` work as in every Hyperion skill; `--app` may be left out when the connection has one application with a snapshot.

`trace` works out the direction from the words (from / come from / source → upstream; save / run / after → downstream; touches / uses / impact → impact). If the words don't settle it, it asks (§2.3).

### 2.3 Deterministic outcomes: `ok`, `ask`, `stop`

Every `RESULT` has `status` and fixed fields:

```json
{"status": "ok",   "source": "DEV (connection dev-admin, role admin), snapshot 2026-12-06 09:10",
 "say": ["Cash (1110) at the end of Q3 FY13, Forecast/Working, Total Department: <number>.",
         "1110 is a balance account, so Q3 is the September value."],
 "assumed": ["Entity = TD (Total Department): top of Entity"],
 "data": {...small, for follow-ups...}, "csv": "path when a table was saved"}

{"status": "ask",  "source": "…",
 "question": "Which version: Working or Final?",
 "options": [{"label": "Working", "rerun": "value \"cash end of Q3 FY13 forecast working\""},
             {"label": "Final",   "rerun": "value \"cash end of Q3 FY13 forecast final\""}]}

{"status": "stop", "source": "…", "say": ["No knowledge snapshot for Vision on dev-admin."],
 "next": "build --app Vision"}
```

The fields have fixed meanings:
- `say` holds the sentences to tell the user, in order.
- `assumed` lists every default the script applied, as a sentence.
- `question` and `options` are shown as they are. The model runs the `rerun` command of the option the user picks. If the user answers in other words, the model adds those words to the original question and runs the verb again.
- `next` is the exact command to run, or `null`.

The script decides `ask` versus `ok`, using these rules:
1. Scenario, Version or Year is missing and no confirmed convention covers it → `ask`.
2. A word matches members of different dimensions, or two members equally well → `ask`. An exact label match beats a prefix match: "cash" → 1110 is `ok`, with "also matched 1100 by prefix" in `assumed`.
3. Nothing matched → `ask`, listing the closest candidates.

### 2.4 Builds in chunks

`build` works for at most **90 seconds** and then returns one of:
- `status:"ok"`;
- `status:"stop"` with `say: ["Build 40% done (members 812/2030)."]` and `next: "build --app Vision"`.

The model runs `next` until `ok`. Each chunk is committed, so a cut-off call loses at most one chunk. `SKILL.md` says: "Run `next` again, up to 20 times; then tell the user the build is still running."

### 2.5 Size and token budgets

| Item | Budget | Enforced by |
|---|---|---|
| `SKILL.md` | ≤ 120 lines, about 1 500 words; no tables wider than 3 columns | a test counting lines and words |
| `RESULT` | ≤ 2 KB by default; `--more` up to 8 KB | a test per verb |
| `say` | ≤ 6 sentences; numbers formatted (thousands separators, the form's or a convention's decimals) | a test |
| Tool calls per question | ≤ 2 typical (one verb, plus one `rerun` after `ask`); ≤ 4 maximum | the Haiku eval (§2.7) |
| Reading files | Never needed to answer. `SKILL.md` never points the model at the ADRs; tables go to CSV, and `say` summarizes them | `SKILL.md` review |

### 2.6 `SKILL.md` structure (the whole file)

1. **When to use** (5 lines). Number questions in business words; "what is"; "which form/member/rule"; "where from / what happens on save". Not for MDX the user writes (use `hyperion-mdx-query`), form CSV dumps (use `hyperion-form-data`) or exports.
2. **How to run** (the shared `PY "DIR/scripts/knowledge.py"` block).
3. **Pick the verb.** A 2-column table: what the user asks → command, with one example per verb.
4. **Read `RESULT`.** `ok` → say the `source`, then every `say` line, then the `assumed` lines. `ask` → ask `question` with the options. `stop` → say `say`; run `next` if it is `build` or `status`; otherwise tell the user.
5. **Rules** (≤ 9 bullets). One of them covers the daily line (ADR-004 §4): if the session context contains a "Hyperion knowledge … stale" line and the user asks a Hyperion question, say that the snapshot is stale and offer the rebuild command before answering; never rebuild without the user's agreement. The others: never change or round numbers; never run rules or write; never set a convention to confirmed unless the user explicitly says so and names themselves; pass the user's words unchanged; if nothing matched and the question isn't in English, run once more with the business terms in English.
6. **If Python fails, run the checker** (the shared section).

### 2.7 A Haiku evaluation set is part of every release

- `tests/haiku_eval.jsonl` holds 25 questions per release, with their expected outcomes. Example: the "cash Q3" question must give status `ok`, include 1110, give the September value, assume TD, and say "balance account".
- Each case lists:
  - the expected verb;
  - the required facts in the answer;
  - forbidden content (e.g. a guessed version);
  - the maximum number of tool calls.
- A runner script starts a Haiku subagent per case against DEV (read-only) and scores it.
- **Release gate:**
  - ≥ 23 of 25 cases pass;
  - no forbidden content in any case;
  - median ≤ 2 tool calls.

  The pass rate and the token use per question are recorded in the release notes.
- Offline, the same cases run against the scripts alone, with the outcome fields checked without a model. That is the cheap regression test.

### 2.8 Routing between skills

| Question | Skill |
|---|---|
| Business words, a number or a meaning | `hyperion-knowledge` (`value`, `explain`, `find`, `trace`) |
| The user writes MDX or names exact members and wants a CSV slice | `hyperion-mdx-query` |
| "The data of form X" as a CSV | `hyperion-form-data` |
| Export, backup, LCM | `hyperion-planning-export`, `hyperion-lcm-package-export` |
| Connections, passwords, environments | `hyperion-connections` |

The skill descriptions are rewritten to make this split explicit: each names the other skills for the cases it doesn't cover. `hyperion-mdx-query` and `hyperion-form-data` are **not** changed in R1, apart from their descriptions and one line pointing to `hyperion-knowledge` for business-word questions. This replaces ADR-002 §8.

### 2.9 Conventions: who may confirm

- `status` lists the unconfirmed entries.
- `conventions confirm KEY --by "NAME"` is the only way to confirm an entry. `SKILL.md` allows it only when the user explicitly asks to confirm that entry and gives their name.
- Editing the JSON by hand works too.
- The script records who confirmed and when, and refuses `confirm` without `--by`.

## 3. Consequences

- **More code in the scripts and less in the prompt.** Phrasing sentences, formatting numbers and the ask rules become testable Python.
- **R1 is more useful and slightly larger.** `value` runs MDX itself, through the existing XMLA client and `mdx_query.py`'s query code; the other skills are left almost unchanged.
- **`resolve`, `member`, `rule`, `form`, `find-form`, `upstream`, `downstream` and `impact` are no longer verbs.** They remain internal functions.
- **Every release costs the Haiku eval runs**, about 25 short subagent runs per release.

## 4. Open items

| # | Item | Status |
|---|---|---|
| A1 | Number formatting default (decimals, thousands separator) | Convention per application; default: 2 decimals for currency, 1 for percentages |
| A2 | Language of `say` | English; the model may translate for the user, but numbers and member names stay as they are |
| A3 | Who runs the Haiku eval against DEV | The developer, at each release (read-only) |

## 5. Review log

| Revision | Finding | Change |
|---|---|---|
| 2 | Free-text parsing was the riskiest part and was unspecified; filler words would cause needless `ask`, and unknown words could be dropped silently | §2.2: normalize, stopwords, phrases first, leftover words by shape, 50 real phrasings in the tests |
| 2 | Staleness was found only during a question, leaving the decision to the model | ADR-004 daily check; `status` repeats it; one `SKILL.md` rule for the daily line; `daily` is hook-only |

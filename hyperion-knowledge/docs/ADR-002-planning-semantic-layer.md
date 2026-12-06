# ADR-002: Planning semantic layer: metadata that answers user questions

> **Note 2026-12-06 (R1.1).** The layer is built offline and tested on fixtures and replayed real answers; it has not been
> built against a live server yet (R1-22). Where details below differ from the code (schema, signals, stages), `contracts.md`
> describes the code. The text below is unchanged.

| | |
|---|---|
| Status | **Accepted; accepted on DEV Vision 2026-12-06 (read-only build, golden check 16/16 cells, live Haiku eval 12/12).** Still open: G1, G2, admin password change, Q1, P1, A0 baseline, F1 (daily hook seen live). Before: **Proposed, revision 3** (2026-12-06). Revision 2 followed an independent review; revision 3 aligns the interface with [ADR-003](ADR-003-haiku-first-skill-interface.md). See §13. Waiting for the owner's decisions (§11). |
| Interface | **[ADR-003](ADR-003-haiku-first-skill-interface.md) wins** on verbs, inputs, outputs and `SKILL.md`. `resolve`, `default_pov` and `semantics` below are **internal functions** behind the verbs `value`, `explain` and `find`. |
| Scope | Oracle Hyperion Planning 11.1.2.4 on-prem, block storage plan types, application **Vision** first. `cld_hr` comes later and needs a privacy review (§10). |
| Relation | **The base layer.** [ADR-001](ADR-001-planning-lineage-ontology.md) (lineage) builds on it. Release order: `IMPLEMENTATION_PLAN.md`. |
| Deliverable | One knowledge skill (working name `hyperion-knowledge`, D1). Its snapshot holds this layer and, later, the lineage graph. The existing `hyperion-mdx-query` and `hyperion-form-data` skills can use it. |
| Security model | Defined **here** (§10); ADR-001 refers to it. |

## 1. Context

Most user questions ask what a number is and what it means:

- "Cash at the end of Q3 FY13 in the forecast": the number, for the right members and the right time aggregation.
- "Revenue for Sales East this year versus plan": vocabulary, time and the meaning of a variance.
- "Which form should I use to enter travel expenses?": routing to a form.
- "What does the rule 'Calculate Revenue' do?": a rule description.

The skills built so far have had these failures:
- MDX with a dimension left out used its top member, so every cell was empty.
- The server silently ignored aliases given as form page members.
- Nothing handled time balance, Smart List labels, or the meaning of Scenario and Version.

ADR-001 prepares structure. This ADR prepares **meaning**.

## 2. Decision drivers

1. **Correct numbers before rich answers.**
   - A balance account is not summed over months, nor over years.
   - A Smart List value is shown as its label.
   - A shared member is not counted twice.
2. **The user's words.** Business terms, and member aliases written as `code: label` (Vision: `1110: Cash`). Other languages only where aliases or the glossary actually contain them (S8).
3. **Evidence or confirmation.** Every semantic fact is either read from the server (with its request) or confirmed by the owner in a reviewed conventions file. Anything inferred is labelled "proposed" until it is confirmed.
4. **One value per question.**
   - Static facts (outline, properties) come from the snapshot.
   - Volatile facts (sub-var values, job history) are read live, at most 15 minutes old.
   - When the snapshot's build-time value differs from the live value, the answer says so (§4).
5. Shared with ADR-001: read-only; per environment; standard library only; usable by Haiku with few verbs; scales to 10⁵ members.

## 3. What the layer holds

Release (R1, R2, …) refers to `IMPLEMENTATION_PLAN.md`. The status column states what was verified from captured answers in `api/xml_examples/`.

| Layer | Content | Source (read-only) | Status of the evidence | Release |
|---|---|---|---|---|
| **A. Account semantics** | Account type; time balance (Flow, First, Balance, Average, **Fill**, **Weighted Average – Actual_Actual / Actual_365**); **skip value** (none / missing / zeros / missing and zeros); variance reporting (Expense or NonExpense); exchange-rate type; 445 flag | `GetMemberInformation` (one request per member) | **Verified** for 1110: `PlanningAccountType=Asset`, `TimeBalance=Balance`, `VarianceReporting=NonExpense`, `SkipValue=none`. No data-type field in that answer | R1 |
| **A2. Scenario and Version semantics** | Scenario start/end **year and period**; Version **type** (bottom-up or target) | `GetMemberInformation` on Scenario and Version members | To verify (S6) | R1 |
| **A3. Data type** | The cell data type (currency, non-currency, percentage, Smart List, date, text) comes from the plan type's **data type evaluation order** across dimensions, not from the account alone. Date cells are stored as `yyyymmdd` numbers; text cells hold an ID whose text is in the Planning repository and can't be read through MDX | Member data type per dimension (S5), plus the evaluation order (S10) | To verify | R2 (R1 only decodes Smart Lists) |
| **B. Smart Lists** | Per list: internal entry **name** (`LYActPct`), **label** (`LY Actual +/- %`), numeric **value** (`1`), and the missing-label setting | `GetEnumerations` (`smart_lists`) | **Verified** (Vision list `Method`: 3 entries) | R1 |
| **C. Vocabulary** | Member names; aliases per table split into code and label (`1110: Cash` → code `1110`, label `Cash`); descriptions; UDAs; attributes; the owner's glossary | `EnumMembersForDimForCube`, `EnumAliases` (per table), `EnumAliasTables` (`Default|English`), conventions file | **Verified:** both alias tables hold `1110: Cash` (identical) | R1 |
| **D. Time model** | Period hierarchy with quarters and **BegBalance** (opening balance, outside YearTotal); Year members; dynamic time series members if enabled; the current year and period from sub-vars | XMLA or `EnumMembersForDimForCube` trees; sub-vars from **`GetOutline` `<substVars>`** (per cube) | **Verified:** `GetOutline` returns sub-vars, e.g. `LastYr=FY12`; there is **no** `GetSubVar` request | R1 |
| **E. Defaults and conventions** | Default member per cube and dimension; meaning of Scenario × Version; naming conventions | Ranked evidence (§5.3). `GetDefaultPOV` is **not used** | **Verified:** `GetDefaultPOV` returns only dimension tops | R1 (conventions), R2 (form evidence) |
| **F. Hierarchy hazards** | Shared members, alternate hierarchies, `~`/`^` operators, label-only and dynamic-calc parents | **Not in XMLA** (`XMLA_API.md`: no storage, operator, shared flag or formula). From `GetMemberInformation`, or the LCM dimension export (S4) | Gate S4 | R2 |
| **G. Form catalogue** | Folder, plan type, description, instruction, POV, shown members | `ListDocuments`, `GetFormInstruction`, `GetFormMembers` | **Verified:** the instruction for "Balance Sheet - Forecast" is empty; `GetFormMembers` POVs are aliases ("Total Department") while `GetFormGridNoData` gives names ("TD") | R2 |
| **H. Process state** | Approval status and owner per planning unit. Planning-unit hierarchies can include a **secondary dimension**, not just Scenario × Version × Entity | `GetProcessDef` (Scenario/Version list); `EnumPUnits`, `SearchPUnits`, `EnumPUnitsForACell` (arguments unknown) | **Not working:** plain `EnumPUFilters` → "Not a valid request"; `EnumPUnits` → 50012 "Invalid planning unit"; the `__dims` variant returns only the status vocabulary | Deferred until S2 passes |
| **I. Rule runs** | Rule and cube-refresh runs in the job console: user, server-local start/end time (`yyyyMMddHHmmss`, no time zone), status, prompts | `EnumJobs`, `GetJobDetails` | **Verified:** cube-refresh jobs only; `<prompts>` is empty for them. Which job types appear and how long they are kept: S3 | R2 (live lookup) |
| **J. Data presence** | Whether a Scenario × Version × Year slice has data | MDX at **level 0** with a sample, not upper-level counts (stored parents may be `#Missing` when nothing aggregated them) | S9 | Deferred |
| **K. Viewpoint** | The role and connection the snapshot was built with | the connection | — | R1 |
| **L. Cell evidence** | Cell text, attachments, supporting detail, audit trail | `cell_notes`, `cell_attachments`, `cell_details`, `cell_audit_trail` | Captured | Later, on demand only, never stored |

## 4. Decision

1. **The semantic layer is built first** and released in small steps (R1 accounts, members, time and rules as text; R2 forms and hazards). It is stored per connection and application (§9).
2. **Static layers go in the snapshot.** The sub-var values and the job history are read live (≤ 15 minutes old). The snapshot also keeps the build-time sub-var values, because lineage parsing uses them (ADR-001 §6.3). **When the two differ, every answer that depends on them says so**, e.g. "`&CurYr` is FY14 now; the rules were parsed when it was FY13".
3. **Owner-confirmed conventions.**
   - The file is versioned with the project: `_wrk/knowledge/conventions/<app>.json`, one per application, with per-environment overrides (`"env": {"prod": {…}}`).
   - `propose` adds entries marked `"proposed"`, with their evidence. Only entries marked `"confirmed"` are stated as fact.
4. **Internal functions** `resolve` (§6), `default_pov` (§5.3) and `semantics` (§7) power the verbs of ADR-003. The other Hyperion skills don't call them (ADR-003 §2.8).

## 5. Model

### 5.1 Tables

| Table | Key | Content |
|---|---|---|
| `members` | cube, dim, name | parent, level, generation, alias per table (code and label), storage, operator and shared flag (when available, §3 F) |
| `member_props` | cube, dim, member | layer A/A2 fields as typed columns, plus `raw JSON` |
| `smart_lists`, `smart_list_entries` | list; list, value | list name; entry name, label, value, order |
| `vocab` | cube, dim, member, kind, text | kind: name, code, label:<table>, description, uda, attribute, glossary; plus a normalized form (case-folded, punctuation removed; for Cyrillic, `ё`→`е`) |
| `time_model` | cube | period tree, quarters, BegBalance, DTS members, sub-var names and **build-time values** |
| `defaults` | cube, dim | member, evidence (convention / forms / naming), confidence |
| `form_catalog` (R2) | form | plan type, description, instruction, POV (names), shown members |
| `live_cache` | kind, key | sub-var values, jobs; value and server-local read time; ≤ 15 minutes |

The conventions are read from the project file at query time and are not copied into the snapshot.

### 5.2 Time and account rules

- **Over periods:**
  - **Flow** is summed.
  - **First**, **Balance** and **Fill** take the first, last or filled value.
  - **Average** and the weighted averages are averaged over days or periods.
- **Skip value:** missing and/or zero periods are skipped when Essbase picks the "last" or "first" value. An answer that names a quarter's balance says which month the value came from, and whether skipping applied.
- **Over years:** time balance does **not** apply across Year. Adding Balance accounts across FY12 and FY13 is wrong, and so is averaging Flow accounts across years.
- **BegBalance** is the opening balance. It is not part of YearTotal, and answers about opening positions use it.
- **Dynamic calc parents:** quarter and YearTotal parents are usually dynamic calc and are computed by Essbase on retrieve. The layer explains the result; it never recomputes it.
- **Variance:** with `VarianceReporting=Expense`, "actual below plan" is favourable.

### 5.3 Default members (ranked evidence)

For a cube and a dimension the question doesn't mention:
1. **A confirmed convention.** This is the only way Scenario, Version or Year may be defaulted.
2. **(R2) The POV most forms of the cube use**, counted over the form catalogue and stated as evidence ("as 13 of 13 Plan1 forecast forms use"). Not used for Scenario, Version or Year unless a convention confirms it.
3. **Naming conventions:** a "No …", "Unspecified …" or "Total …" member, or the top of a consolidating dimension (Entity, Product).
4. **Otherwise ask.** Scenario, Version and Year are **never guessed silently**. Without a confirmed convention, the skill asks the user or names the assumption in the question back to the user.

## 6. Phrase resolution

`resolve(app, cube, text)` returns candidates per dimension, each with `matched_on` (name, code, label:<table>, glossary, uda, attribute, description, fuzzy) and a score, plus the words it could not place and the **ambiguities**.

1. **Time words:** "this year", "last month", "Q3", "YTD", "FY13"/"2013", "opening balance". Current values come from the sub-vars, read live, mapped by **confirmed** conventions (e.g. "this year" = `&CurYr`).
2. **The glossary** (owner terms win).
3. **Exact match** on a member name, an alias code, or an alias label, after splitting `code: label`.
4. **UDA or attribute value.**
5. **Prefix, description and fuzzy matches** (`difflib`), offered as **candidates only**.
6. **Ambiguity is the normal case** and is returned, never decided silently. Example: "cash" matches the label `Cash` (1110) and is a prefix of `Cash and Short Term Equivalents` (1100). The skill asks, or prefers the exact label and says so.

Non-English words are matched only through aliases or glossary entries that contain them (S8). There is no built-in translation.

## 7. Answer rules (applied by the script, ADR-003 §2.1)

The script applies these rules and writes the resulting sentences into `say` and `assumed`. They are **not** instructions to the model.

- **Name the members and the assumptions**, e.g. "Cash (1110), Forecast/Working (convention, confirmed by … on …), TD, FY13 Q3".
- **Time balance:** say when a period value is a closing balance, which month it came from, and whether skip-missing applied. Never add balances across periods or years.
- **Smart Lists:** show the label, with the value in brackets. **Date** values are shown as dates. **Text** cells can't be read through MDX, and the answer says so.
- **Percentage and ratio accounts** are never summed or averaged.
- **Shared members (R2):** warn when a requested set has a member and its shared copy.
- **Live facts carry their read time** in server-local time, e.g. "rule last seen in the job console 2026-12-05 16:39 (server time) by admin". A rule run is **not** proof that the data is current: form saves, Smart View submits and data loads are not jobs.
- **Build-time versus live values:** say when they differ (§4).

## 8. Integration with the existing skills

**Replaced by ADR-003 §2.8.** In summary:
- Number and meaning questions in business words go to the knowledge skill's `value`, `explain` and `find`, which run the MDX themselves (with the existing XMLA client).
- `hyperion-mdx-query` and `hyperion-form-data` keep their behaviour. Only their descriptions change, with one line that points to the knowledge skill.
- `hyperion-connections` `explore` shows the snapshot status (R1).
- ADR-001 lineage reuses `members`, `vocab` and `time_model` (R3).

## 9. Snapshots, builds and operations

- **One file per connection and application:** `<snapshot folder>/<connection>/<app>.db`. Builds are atomic per application, and different applications don't lock each other.
- **SQLite WAL mode:** readers keep using the last `ok` build while a new one is written.
- **Snapshot folder:**
  - Linux and macOS: the connection store folder (mode 700, files 600).
  - **Windows:** `%LOCALAPPDATA%\Hyperion\knowledge`, which is not roaming. SQLite locking is unreliable on roaming or OneDrive-synced folders, and the folder is protected by the profile ACL; POSIX modes don't apply.
- **Rebuilds:**
  - `status` reports staleness: outline timestamp (`GetOutline <timestamp>` / `LAST_SCHEMA_UPDATE`), the rule repository hash (ADR-001), a forms hash (R2), and the age.
  - The skill suggests a rebuild and never rebuilds by itself. The maximum age is a setting (default 7 days).
  - **Once a day, at the first session start, these checks run** by themselves through a `SessionStart` hook, which is opt-in ([ADR-004](ADR-004-daily-freshness-check.md)). It also checks the cube-refresh jobs and sub-var rollover, because the two outline stamps disagree on Vision.
- **Build cost:** `GetMemberInformation` is one request per member.
  - R1 reads **all Account members** plus the Scenario and Version members. On Vision that is a few hundred requests; on large applications it may be thousands. The build is throttled, shows progress and can be resumed.
  - Other dimensions are read on demand and cached.
- **Errors:** a failed build leaves the previous one active. The build report lists the failed requests, skipped members and warnings.

## 10. Security and privacy

- **Read-only.** Only requests on the shared allow-list are sent (ADR-001 §8).
- **Security model (one place, used by both ADRs):**
  - Planning member access rights **cannot be read** through the requests available. `EnumFilters` returns member-selection *functions*, not permissions. So the skill **does not filter answers by the asking user's rights**.
  - **A snapshot shows what the role of its connection can see.** Builds use a developer or admin connection for completeness. A `user`-role build is allowed with `--partial`, and every answer then says "partial: built with role user".
  - **Every answer names the connection and role of its snapshot.** Whoever owns a developer or admin connection is responsible for whom they share answers with.
- **Privacy:**
  - A conventions entry `"exclude_dims"` (e.g. an Employee dimension in `cld_hr`) keeps a dimension's member names, aliases and descriptions out of `vocab` and the full-text index. Only counts are stored.
  - `cld_hr` is not built until the owner has set it.
- **Cell evidence** (layer L) is read only on request and never stored, and quotes are ≤ 300 characters.
- **No credentials** in the snapshot or the conventions file.

## 11. Open decisions and verifications

| # | Item | Status / how it will be settled |
|---|---|---|
| S1 | `GetDefaultPOV` | **Closed:** returns dimension tops; not used |
| S2 | Process state: `EnumPUnits`/`SearchPUnits` arguments; secondary dimension | Open; layer H deferred until it passes |
| S3 | Job console: which job types appear (rules, Copy Data, Clear Cell Details?), whether prompts are recorded for rule jobs, retention | Open; read-only. Running a rule to test is the owner's decision |
| S4 | Storage, operator, shared flag and formula: `GetMemberInformation` fields, or the LCM dimension export | **Gate for R2**; XMLA does not have them (verified) |
| S5 | Data type per member (not in 1110's member info) | Open |
| S6 | Scenario start/end year and period; Version type | Open; needed in R1 |
| S7 | DTS settings; fiscal start month | Open; convention if not readable |
| S8 | Aliases in other languages | Open; nothing captured shows any |
| S9 | Data presence at level 0 | Deferred |
| S10 | Data type evaluation order per plan type | Open; R2 |
| D1 | One skill `hyperion-knowledge` for both ADRs, or two skills | **Owner decision** |
| D2 | Owner confirms the Vision conventions: the official Scenario × Version, defaults, glossary, `exclude_dims` | **Owner review** |
| D3 | Live cache time (15 minutes), maximum snapshot age (7 days) | Owner may change them |

## 12. Consequences

- **R1 fixes most of the known failures** (§1) without the lineage engine.
- **The owner maintains one small conventions file per application.** Without it, Scenario, Version and Year are asked, not assumed.
- **Process state and data presence wait** for working requests (S2, S9).
- **Answers never claim** that data is current, or that the asking user is allowed to see it.

## 13. Review log

### Revision 1 → revision 2 (independent review, 2026-12-06)

| # | Finding | Change |
|---|---|---|
| F1 | `member_filters` returns selection functions, not access rights; the filtering promise couldn't be built, and §10 contradicted ADR-001 §4 | §10: one security model, no filtering promise, role named in answers |
| F2 | XMLA has no storage, operator, shared flag or formula | Layer F source changed; S4 is the R2 gate |
| F5 | No working process-state request (`EnumPUFilters` invalid, `EnumPUnits` 50012) | Layer H deferred; secondary dimension noted |
| F6 | `GetSubVar` doesn't exist; sub-vars come from `GetOutline` | Layer D source corrected |
| F8 | Aliases are `code: label`, identical in both tables; "cash" is ambiguous; no evidence of Russian aliases | §6 splits codes and labels, treats ambiguity as normal, drops Russian from R1 (S8) |
| F9 | "Never guess Scenario/Version/Year" contradicted plan acceptance #4 | §5.3: only confirmed conventions may default them; the plan's acceptance changed |
| F10 | Time-balance types, skip value, BegBalance and across-years rules were missing | §3 A, §5.2 |
| F11 | Smart Lists have name, label and value; the data type comes from the evaluation order; date and text cells | §3 A3/B, §7 |
| F12 | Job console: server-local times, empty prompts, not all writes are jobs | Layer I is "rule runs", not "freshness"; S3 |
| F13 | Upper-level presence counts are wrong where nothing aggregates | Layer J at level 0, deferred |
| F16 | Live versus build-time sub-var values could disagree | §4.2 |
| F17 | Build cost of one member-info request per account was ignored | §9 |
| F21 | Conventions in a per-user folder; one database for many apps; SQLite on roaming Windows profiles; mode 600 on Windows | §4.3, §9 |
| F22 | Personal data in `cld_hr` | §10 `exclude_dims` |
| F23 | Currency, exchange rate and 445 are low value on a single-currency application | Kept as stored fields only, without answer rules in R1 |

### Revision 2 → revision 3 (Haiku review, 2026-12-06)

| # | Finding | Change |
|---|---|---|
| H1 | The answer rules in §7 were instructions to the model; Haiku applies them unevenly | §7 is applied by the script (ADR-003 §2.1) |
| H2, H3 | `resolve` left the ask-or-proceed decision and a 4-step chain to the model | Internal functions behind `value`/`explain`/`find`, with `ok`/`ask`/`stop` outcomes (ADR-003 §2.2–2.3) |
| H8 | Changing `hyperion-mdx-query` and `hyperion-form-data` blurred skill routing | §8 replaced by ADR-003 §2.8 |
| H9 | Conventions could be confirmed by the model | ADR-003 §2.9: `confirm --by`, only on the user's explicit request |

# ADR-001: Planning lineage ontology: forms and rules as a knowledge graph

> **Note 2026-12-06 (R1.1).** A first, text-level part is built offline: forms, their axes and attached rules are collected,
> and `trace` v0 answers from form definitions and rule text with `exact`/`approx` edges (`SHOWS`, `INPUTS`, `ATTACHED`,
> `WRITES`; see `contracts.md` §9). The region graph, the calc parser and cell-level input evidence (R3, V1) are not built.
> The text below is unchanged.

| | |
|---|---|
| Status | **Partly built: v0 text-level lineage (forms, attached rules, rule targets) in R1.1, accepted on DEV Vision 2026-12-06 (read-only build, golden check 16/16 cells, live Haiku eval 12/12); region-level graph (R3) not built** (2026-12-06). Still open: G1, G2, admin password change, Q1, P1, A0 baseline, F1 (daily hook seen live). Before: **Proposed, revision 5** (2026-12-06). Revisions 2–4 followed reviews; revision 5 aligns the verbs with [ADR-003](ADR-003-haiku-first-skill-interface.md). See §12. Waiting for the owner's decisions (§9). |
| Interface | **ADR-003 wins** on verbs, inputs and outputs: the lineage questions are the verbs `explain` (rule, form) and `trace` (upstream, downstream, impact), with free-text input. |
| Scope | Oracle Hyperion Planning 11.1.2.4 on-prem (`EPM-HOST`, gate `https://EPM-HOST:19000`), block storage plan types, application Vision. Release 11.2 and ASO are later steps. |
| Depends on | [ADR-002: Planning semantic layer](ADR-002-planning-semantic-layer.md): its snapshot, `members`, `vocab`, `time_model`, the security model (ADR-002 §10) and operations (ADR-002 §9). |
| Deliverable | The lineage part of the knowledge skill (ADR-002 D1). Release order: `IMPLEMENTATION_PLAN.md`. Rule descriptions as text come in R1; the region graph comes in R3. |
| Related | `api/HYPERION_API.md`, `api/SMARTVIEW_API.md`, `api/python/hbr_parse.py`, `api/sample_Vision_HBRRepo.xml` |

## 1. Context

Lineage questions:
- *Where does* Cash, FY13 Forecast in Plan1 *come from*?
- *What happens when* someone saves "Balance Sheet - Forecast"?
- *What touches* account 1110?
- *Describe* a form or a rule.

Sources (all read-only; captured answers are in `api/xml_examples/`):

| Fact | Request | What the evidence shows |
|---|---|---|
| Forms and folders | `ListDocuments` | type 8 = simple, 16 = composite |
| Form axes and members | `GetFormMembers` | the **expanded** member list as `name: alias` labels (not the selection expression); POVs as **aliases** ("Total Department"). Security filtering: V7 |
| Form grid and cell flags | `GetFormGridNoData` | dims with `pov`/`row`/`col` as **names** ("TD"), `hidden`, `formula`; per-cell `types`/`status` (codes undocumented, V1); default page only |
| Form properties | `GetFormProperties` | `ReadOnly`, `Hidden`, suppression |
| Rules attached to a form | `EnumBusinessRulesForForm` | for "Balance Sheet - Forecast": `<Calculate Form>` (native, `runOnSave=0`, `runOnLoad=0`) and rule set "Financial Statements - Forecast" (`runOnSave=1`, `rtp=1`, `hidePrompt=1`, `useMRU=1`) |
| Rules, rule sets, variables, scripts | `ExportBusinessRuleXML` + `hbr_parse` | **27 rules, all with a non-empty `<script>`** (graphical rules included), 4 rule sets whose `<step>` names are upper case, so steps are linked by **id** |
| Prompts | `EnumRunTimePrompts` | empty for rule sets (`sequence`), so prompts are collected from the steps |
| Sub-vars, location aliases, source cubes | **`GetOutline`** (per cube) | `<substVars>` (e.g. `LastYr=FY12`), `<locationAlias>` `_BsCube_|_PnlCube_`, `<sourceCubes>` `Plan3|Plan2`, `<timestamp>` |
| Storage, operator, shared flag, formula | `GetMemberInformation`, or the LCM dimension export | **not in XMLA** (`XMLA_API.md`); gate S4 (ADR-002) |
| Rule runs | `EnumJobs`, `GetJobDetails` | cube-refresh jobs only; `<prompts>` empty for them (ADR-002 S3) |

Vision rule content (`sample_Vision_HBRRepo.xml`, counted naively):

| Construct | Count |
|---|---|
| `FIX` | 113 |
| `@ISMBR` (in `IF` conditions) | 102 |
| `@PRIOR` | 80 |
| `@IDESCENDANTS` | 47 |
| `{prompt}` | 40 |
| `@CHILDREN` | 19 |
| `CALC DIM` | 17 |
| `@RELATIVE` | 10 |
| `DATACOPY` (some with `->` on both sides) | 7 |
| `@XREF`/`@XWRITE` | **0** |
| `&substitution variables` | ≈ 300 |

## 2. Decision drivers

1. **Read-only by construction.** No `LaunchBusinessRule`, no `GetFormSlice`, no writes.
2. **Evidence over assertion.** Every edge carries its evidence and confidence. An empty answer reads "no known writer in forms or rules".
3. **Per environment and per viewpoint.** One snapshot per connection and application; the role is named (ADR-002 §10).
4. **Standard library only**, on Linux, macOS and Windows.
5. **Usable by Haiku.** Few verbs and size-limited answers.
6. **Scales** to 10⁵ members without listing them.

## 3. Options considered

| Option | Verdict |
|---|---|
| A. Donor `ontograph/mcp-hyperion-smartview` (AGPL-3.0): member metadata snapshot plus form names | Not a base: no lineage model. Ideas only (§8) |
| B. Donor `ontograph/oracle-hyperion-planning-skills` | Only a LICENSE file |
| C. Cell-level lineage | Rejected: combinatorial explosion |
| D. **Region-level graph in SQLite** | **Chosen** |
| E. RDF/OWL, Neo4j | Rejected for now (not in the standard library); a JSON/GraphML export keeps the door open |
| F. LCM export | Secondary source: form expressions (V6), the dimension properties (S4), and offline lineage (later) |

## 4. Decision

- **Rule descriptions as text come first (R1).** For each rule: its script, its FIX scopes and targets *as text*, its prompts and sub-vars, the rule sets that contain it, and the forms that attach it. This needs no overlap engine.
- **The region graph follows (R3)**, once its gates are passed:
  - S4: storage, operator and shared flag available;
  - V1: the cell codes decoded, or the fallback accepted;
  - the shared-member rule (§5.3) implemented.
- **Forms are the entry point** for output and input evidence. Rules connect regions. The hierarchy connects members only where aggregation is evidenced (§6.5).
- **Security model, snapshots and operations:** ADR-002 §9–§10.

## 5. Ontology

### 5.1 Nodes

| Node | Key | Main properties |
|---|---|---|
| `Application`, `PlanType`, `Dimension`, `Member` | as ADR-002 `members` | plus pre/post-order numbers (§5.3) |
| `Form` | app.folder/name | kind, plan type, read-only, hidden, description |
| `Rule` | app.id | name, type (graphical/native), plan type, script hash |
| `RuleSet` | app.id | name, sequential or parallel |
| `Prompt` | rule.variable | dimension, choice, default |
| `SubVar` | cube.name | **build-time value** (the live value is compared at answer time, ADR-002 §4) |
| `Region` | canonical hash | cube; per dimension the expression and an interval set |

### 5.2 Edges

| Edge | From → to | Properties | Evidence |
|---|---|---|---|
| `SHOWS` | Form → Region | axis per dim | `GetFormMembers`, `GetFormGridNoData` |
| `INPUTS` | Form → Region | candidate input cells (§6.1) | cell flags, version type, scenario range, storage, form `ReadOnly` |
| `ATTACHED` | Form → Rule/RuleSet | order, `runOnLoad`, `runOnSave`, `rtp`, `hidePrompt`, `useMRU` | `EnumBusinessRulesForForm` |
| `CONTAINS` | Composite → Form | position | `GetCompositeForm` |
| `STEP` | RuleSet → Rule/RuleSet | `seq`, parallel flag; linked by id | HBRRepo |
| `READS`, `WRITES`, `AGGREGATES`, `COPIES`, `XREF` | Rule → Region | line, kind | script parse (§6.3) |
| `USES` | Rule → Prompt/SubVar | — | script, variable references |
| `CHILD_OF` | Member → Member | operator, shared | S4 source |
| `FORMULA_READS` | Member → Member | — | member formulas (later) |

**Rule runs are not edges.** They are a **live lookup** (ADR-002 layer I), joined at answer time: "last seen in the job console …".

Confidence values:

| Confidence | Meaning |
|---|---|
| `exact` | The member is named literally. |
| `expanded` | A member function was expanded against the outline. |
| `via_prompt` | Depends on a run-time prompt. |
| `via_subvar` | Depends on a sub-var's build-time value. |
| `widened` | A relative or time function made the region wider. |
| `approx` | Condition-dependent, or a construct not fully resolved. |
| `unresolved` | Kept as text only. |

### 5.3 Regions as interval sets

- **Numbering.** Pre/post-order numbers come from one depth-first walk per dimension. `@IDESCENDANTS(m)` is one interval, and level and generation filters are conditions on the interval.
- **Shared members.** A shared position gets its own number for hierarchy *paths*. **For overlap, every shared position is mapped to its base member**, so that a form showing the shared copy overlaps a rule that writes the base member, and the other way round.
- **Overlap.** Two regions of the same plan type overlap when, for every dimension, their (base-mapped) interval sets intersect. A missing dimension means the whole dimension; an unresolved one is assumed to overlap, with confidence `approx`.
- **Cross-cube.** Through `COPIES`/`XREF` with a location alias from `GetOutline` (Vision has none in its rules).

## 6. Extraction rules

### 6.1 Forms: output and input evidence

- **Members.** From `GetFormMembers`: `name: alias` labels split into names; POV aliases mapped to names (`GetFormGridNoData` gives the names directly). Selection expressions come from the LCM form XML when available (V6).
- **Page axis.** Cell flags describe the default page only, so they are `approx` for the other pages.
- **`SHOWS`:** the full displayed region.
- **`INPUTS` (input candidates).** Evidence, strongest first:
  1. the decoded cell flags (V1);
  2. form `ReadOnly=1` (nothing is input);
  3. **Version type**: a **bottom-up** version accepts input only at level 0 of every dimension; a **target** version also accepts stored upper-level members;
  4. the **Scenario's start/end year and period** (cells outside the range are read-only);
  5. formula rows/columns, dynamic-calc and label-only members.

  Approvals ownership, member security and **valid intersections** (if defined) also block input at run time; they are known limits (§10).
- **`ATTACHED`.** The order is kept.
  - `runOnSave` rules run after the save, and `runOnLoad` rules before display.
  - `useMRU` is taken to be the form option **"Use Members on Form"**. This is a hypothesis, to be confirmed once in the Planning UI (V5).
  - **`<Calculate Form>`** recalculates the form's **subtotals** (stored parents shown on the form) and its member formulas. It is therefore **aggregation evidence** (§6.5) for the form's region, whenever it is attached and run.
  - `<Calculate Currencies>` handles currency members; not relevant to Vision (single currency).
- **Composite forms:** `CONTAINS`.

### 6.2 Members and storage

Storage, operator, shared flag and formula **do not come from XMLA**. They come from `GetMemberInformation` or the LCM dimension export (gate S4, ADR-002). Dense or sparse is needed for `AGG` and the input hint (V2).

### 6.3 Rules: calc-script parsing

- **Tokenizer and names.** Comments and quoted names are handled. A name is looked up as a member name, then as an alias label or code.
- **Scope.** A `FIX`/`ENDFIX` stack; the scope is the intersection of the open FIX sets per dimension.
- **Assignments and member blocks.**
  - The target within the scope is `WRITES`; a `->` on the target side narrows the region.
  - The members on the right side are `READS`; a `->` there moves the read region.
  - A member block without an explicit target writes the block member.
- **`DATACOPY src TO dst`.** `src` and `dst` may be cross-dimensional tuples (`"A"->"B" TO "C"->"D"`).
  - Read region: the FIX scope with the dimensions of `src` replaced by `src`.
  - Write region: the FIX scope with those dimensions replaced by `dst`.
  - The two are linked by `COPIES`.
- **`CLEARDATA` / `CLEARBLOCK`:** `WRITES` of kind clear.
- **Aggregation.**
  - `AGG(dims)` aggregates **sparse** dimensions and does **not** run member formulas: `AGGREGATES`.
  - `CALC DIM(dims)` aggregates **and runs member formulas** on those dimensions: `AGGREGATES`, plus "formula writes (unparsed)" at `approx` until member formulas are modelled.
  - `CALC ALL`: everything, `approx`.
- **`SET` commands.** `SET CREATEBLOCKONEQ`, `SET AGGMISSG` and `SET FRMLBOTTOMUP` are recorded on the rule, because they change which blocks are written. They don't change the regions.
- **Relative and time functions** (`@PRIOR` ×80 in Vision, `@NEXT`, `@SHIFT`, `@MDSHIFT`, `@PARENTVAL`, `@ANCESTVAL`): the read region is widened on their dimension, `widened`.
- **Conditions.** `IF` with `@ISMBR` (×102 in Vision) **narrows** the write region to the tested members when the condition is a pure member test. Data-dependent conditions give `approx`. The tested members are `READS` only when the condition reads data.
- **Member functions** become interval sets; unknown ones stay as text, `approx`.
- **Variables.** `{Prompt}` → `Prompt` (§6.4); `&SubVar` → the build-time value, `via_subvar`. A list value becomes several points.
- **Cross-cube.** `@XREF`/`@XWRITE` resolve through the location aliases (`_BsCube_`, `_PnlCube_` on Vision); there are none in Vision's rules.
- **Parse quality is two figures**, reported per rule and in total:
  - **parsed:** the share of statements whose kind, scope and targets were extracted. **Target ≥ 95 %.**
  - **confidence distribution:** the share of edges at `exact`, `expanded`, `via_*`, `widened`, `approx` and `unresolved`. This is **reported, not targeted**, because `@PRIOR` and `IF` make `widened`/`approx` correct rather than a failure.

### 6.4 Prompt binding

- **The default rule.** A prompt is resolved to the form's POV or page member when the attached rule has "Use Members on Form" set (`useMRU=1`, pending V5). Otherwise its default, or its whole member choice. Confidence `via_prompt`.
- **Observed values.** When the job console records prompt values for runs of the rule (ADR-002 S3), the answer adds "last run used Entity=TD …". This is a live lookup, not stored.
- **Naming.** The answer names the prompt and the value it assumed or observed.

### 6.5 Aggregation lineage

A parent's value comes from its children only with evidence:
- the parent is dynamic calc (`exact`);
- a rule `AGGREGATES` that dimension in a scope containing the parent;
- `<Calculate Form>` on a form showing the parent (`exact` for the form's region);
- otherwise "possible aggregation (no rule found)", `approx`.

`~` and `^` children are excluded. Shared positions follow §5.3. Answers that combine two hierarchies warn against double counting (ADR-002 §7).

### 6.6 Rule sets and ordering

- **Order.** Steps are linked by id in `seq` order: a sequential rule set passes writes to later reads, and a parallel rule set has no order. Attached rules keep their form order.
- **Rule-set prompts.** These are the union of their steps' prompts.

## 7. Queries

The verbs follow ADR-003: free text in; `ok`/`ask`/`stop` with ready sentences out. The internal operations are:

| Verb (ADR-003) | Internal operation | Release | Content |
|---|---|---|---|
| `explain "<rule>"` | rule description | R1 | script, FIX scopes and targets as text, prompts, sub-vars (build-time and live), containing rule sets, forms that attach it, last job-console run |
| `explain "<form>"` | form description | R2 | `SHOWS`, input candidates, attached rules with flags, prompts |
| `trace "where does … come from"` | upstream | R3 | forms that input there, rules that write there (and forms that trigger them), evidenced aggregation, copies |
| `trace "what happens when … is saved / … runs"` | downstream | R3 | run-on-save rules in order, then steps, then written regions, then the forms and rules that show or read them |
| `trace "what touches …"` | impact | R3 | every edge whose region contains the member (base-mapped), grouped |

- **Members and regions** come from the free text through ADR-002 `resolve`. Dimensions that aren't mentioned mean "any member"; there is no `CELLSPEC` syntax.
- **Direction.** When the words don't settle the direction, `trace` returns `ask`.
- **Answers.** The paths and evidence are turned into ≤ 6 `say` sentences, e.g. "Saving the form runs 'Financial Statements - Forecast' (rule set, 3 steps). Step 2 'Calc BS' writes Cash (1110) for all level-0 entities (line 42)". Full details are in `data`, or `--more`.

**Limits:**
- depth 3 by default (maximum 6), with cycle detection;
- at most 20 edges per hop, `exact` first, with a summary of the rest;
- `RESULT` at most 2 KB by default and 8 KB with `--more` (ADR-003 §2.5).

**Every answer lists:**
- the path with its evidence;
- the lowest confidence on it;
- the snapshot's build time and role;
- the applicable limits.

## 8. Ideas adopted from the donor (ideas only, no code)

- A read-only allow-list plus a refusal list, checked for overlap at import time.
- Atomic builds with a build ID; the previous build stays active while a new one is written.
- A staleness check against the outline timestamp and content hashes.
- Sensitive sub-vars withheld.
- Size-limited answers that shrink in a fixed order.

## 9. Open decisions and verifications

| # | Item | Status |
|---|---|---|
| V1 | Cell `status`/`types` codes | Open; fallback: the other `INPUTS` evidence, `approx` |
| V2 | Dense or sparse per dimension | Open; per-application setting otherwise |
| V3 | Graphical rules have scripts | **Closed:** 27 of 27 rules have a non-empty script |
| V4 | Location aliases | **Mostly closed:** `GetOutline` gives `_BsCube_|_PnlCube_`; target cube per alias to confirm. Not needed for Vision's rules |
| V5 | `useMRU` = "Use Members on Form", `hidePrompt` = "Hide Prompt" | Hypothesis; confirm once in the Planning UI |
| V6 | Form expressions in the LCM form XML | Open (optional) |
| V7 | Security filtering of `GetFormMembers` | Open; the ADR-002 §10 role rule applies anyway |
| D2 | Skill name | Replaced by ADR-002 D1 |
| D3 | Snapshot location | Replaced by ADR-002 §9 |
| D1 | Member formulas: when | **Owner decision**; default: after R3 |

## 10. Consequences and known limits

These are stated in every lineage answer where they apply.

- **Invisible writers.** Data loads (FDMEE/ODI, EAS load rules, `OutlineLoad`), Smart View ad hoc submits, MaxL/EAS scripts, and Planning calc scripts run outside Calc Manager. Copy Data and Clear Cell Details **may** appear in the job console (ADR-002 S3). The job console is not an audit trail.
- **Input blockers not modelled:** approvals ownership, member security, valid intersections.
- **Region, not cell.** Condition-dependent writes are `approx`.
- **Prompts and sub-vars** use the form context or the build-time values; the answers name them.
- **ASO** plan types: forms and hierarchy only.
- **Build cost.** About 4 requests per form plus the ADR-002 build. Builds are throttled, show progress and can be resumed.

## 11. Security

As ADR-002 §10. The snapshot holds business logic (scripts, form designs). It uses the snapshot folder of ADR-002 §9; `--no-scripts` keeps only hashes and evidence snippets.

## 12. Review log

| # | Revision | Finding | Change |
|---|---|---|---|
| R1–R12 | 1 → 2 | Expanded members, input rule, aggregation evidence, interval sets, parser gaps, prompt binding, ordering, traversal limits, invisible writers, staleness, confidentiality, evidence of acceptance values | See revision 2 (applied, and refined below) |
| R13–R16 | 2 → 3 | Semantic layer missing; job history; shared members; one skill | ADR-002; this ADR depends on it |
| R17 | 3 → 4 | `GetSubVar` doesn't exist; sub-vars and location aliases come from `GetOutline` | §1, V4 mostly closed |
| R18 | 3 → 4 | XMLA has no storage, operator, shared flag or formula | §6.2; gate S4 |
| R19 | 3 → 4 | Shared positions would never overlap their base member | §5.3 base mapping |
| R20 | 3 → 4 | Input into stored parents depends on the Version type; scenario ranges and valid intersections were missing; "version locks" is not a Planning concept | §6.1, §10 |
| R21 | 3 → 4 | V3 already answered (27/27 scripts); V5 likely "Use Members on Form" | §9 |
| R22 | 3 → 4 | `<Calculate Form>` computes subtotals; `CALC DIM` runs formulas and `AGG` doesn't | §6.1, §6.3, §6.5 |
| R23 | 3 → 4 | The 90 % coverage target was unreachable by definition; cross-dimensional `DATACOPY`; `@ISMBR` conditions | §6.3: two figures, `DATACOPY` rule, `@ISMBR` narrowing |
| R24 | 3 → 4 | Job history as a stored edge contradicted "read live"; sub-var build-time versus live values | `RAN` removed; live lookup; ADR-002 §4 |
| R25 | 3 → 4 | Rule-set steps have upper-case names; rule-set prompts come back empty | Steps linked by id; prompts from steps |
| R26 | 3 → 4 | Too many verbs for Haiku (`form` and `forms`, `search`) | §7: five lineage verbs; search through `resolve` |
| R27 | 3 → 4 | The security model was defined twice, inconsistently | ADR-002 §10 is the only definition |
| R28 | 4 → 5 | Five lineage verbs with a `Dim=Member` syntax were too hard for Haiku | §7: `explain`/`trace` with free text; direction from the words or `ask` (ADR-003) |
| R29 | 4 → 5 | Paths and evidence returned as raw data left the wording to the model | §7: ≤ 6 ready `say` sentences; details in `data`/`--more` |

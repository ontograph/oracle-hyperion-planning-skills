# ADR-004: Daily freshness check at session start

> **Note 2026-12-06 (R1.1).** Built offline: `knowledge.py daily` and the installer options `--daily-check` /
> `--no-daily-check`. The hook has not been seen in a live session (F1, still open after the DEV acceptance of
> 2026-12-06). The installer adds the hook WITH the matcher `"startup"` (new sessions only, not resume/clear/compact); the
> daily stamp keeps it to one check a day. The text below is unchanged.

| | |
|---|---|
| Status | **Accepted; accepted on DEV Vision 2026-12-06 (read-only build, golden check 16/16 cells, live Haiku eval 12/12).** Still open: G1, G2, admin password change, Q1, P1, A0 baseline, F1 (daily hook seen live). Before: **Proposed** (2026-12-06). |
| Applies to | The knowledge skill's snapshots ([ADR-002](ADR-002-planning-semantic-layer.md) §9, [ADR-001](ADR-001-planning-lineage-ontology.md)), within the interface rules of [ADR-003](ADR-003-haiku-first-skill-interface.md). |
| Requirement | The owner asked for a freshness check when a Claude Code session starts on a new day. |

## 1. Context

- **Snapshots go stale** when the outline changes (a cube refresh), when rules are edited, when sub-var values roll over (`&CurYr` and the current month), or when forms are added.
- **Until now, staleness was found late:** only when a question was asked (ADR-002 §9), in the middle of an answer. The model then had to decide what to do, which Haiku handles badly (ADR-003 H1).
- **A check at the first session of the day** tells the user and the model once, before any question, what is stale and the exact command to fix it.
- **Evidence for the stamps:**

  | Stamp | Vision value | Source |
  |---|---|---|
  | `GetOutline` `<timestamp>` | `2026-12-05 16:39:50.0` | matches the job-console "Refresh Database" at 16:39:36 |
  | XMLA `LAST_SCHEMA_UPDATE` (Plan1) | `2026-12-05T12:52:48` | `XMLA_API.md` |

  The two **disagree**. No single stamp can be trusted, so the check uses several signals (§3).
- **Sizes on Vision:** the rule repository export is about 68 KB; each cube's `GetOutline` answer is about 95 KB (28 sub-vars).

## 2. Decision

A **Claude Code `SessionStart` hook** runs `knowledge.py daily` when a session starts. The command:

1. **Runs at most once per local calendar day per user.**
   - A stamp file in the snapshot folder (`daily.json`: last check date, results) makes later sessions that day exit at once.
   - The exit is silent, unless the morning check found something stale that is still unresolved; then it prints that one line again.
2. **Checks only what has a snapshot**, plus the owner's conventions file:
   - every connection and application that has an `ok` build, at most 5 applications;
   - the default connection first.
3. **Is cheap and bounded.**
   - Every request has a 5-second timeout, and the whole check is limited to **15 seconds**.
   - Any application not checked in that time is reported as "not checked".
   - An unreachable gate gives one line, never an error, a wait or a password prompt.
4. **Never builds, never writes, and never runs a rule.** It reports, and it gives the exact command to fix each problem.
5. **Prints at most 4 lines** of plain text, which Claude Code adds to the session context. On a fresh day it prints **one** line.
6. **Is opt-in.**
   - `install.py --daily-check` adds the hook to the user's Claude Code settings; `install.py --no-daily-check` removes it.
   - It uses the stored connections without anyone asking (read-only), so the owner chooses it explicitly.

## 3. Signals

| Signal | Request (read-only) | Size / cost | Meaning when changed |
|---|---|---|---|
| Outline stamp per cube | `GetOutline` `<timestamp>` | ≈ 95 KB per cube | outline or cube refresh, so a rebuild is needed |
| Schema stamp per cube | XMLA `MDSCHEMA_CUBES` `LAST_SCHEMA_UPDATE` | 1 small call per application | outline change, so a rebuild is needed |
| Cube refreshes since the build | `EnumJobs`: jobs of type cube refresh newer than the build | 1 small call | outline pushed to Essbase, so a rebuild is needed |
| Rule repository hash | `ExportBusinessRuleXML` | ≈ 68 KB | rules edited: rebuild the rule part (R1) or the lineage (R3) |
| Sub-var values | `GetOutline` `<substVars>` (same answer as the outline stamp) | 0 extra | values rolled over (e.g. `CurYr` FY13 → FY14). **No rebuild for R1** (live values are used); lineage edges parsed with old values are flagged (ADR-001 §5.1) |
| Snapshot age | the snapshot itself | 0 | older than the maximum age (default 7 days): rebuild recommended |
| Conventions file | local file vs snapshot (`conventions validate`) | 0 | entries refer to members that no longer exist, or proposals are waiting for confirmation |
| Forms list hash | `ListDocuments` walk | several calls | **weekly only**, not daily; forms added or removed |

**Rule:** any of the first three signals changed → `stale: outline`. A changed rule hash → `stale: rules`.

## 4. Output (what the model and the user see)

On a fresh day (one line):
```
Hyperion knowledge (checked 2026-12-07 08:55): DEV Vision snapshot is fresh (built 2026-12-06 09:10).
```

When something changed (at most 4 lines; the commands are exact):
```
Hyperion knowledge (checked 2026-12-07 08:55):
- DEV Vision: outline changed (cube refresh 2026-12-06 17:02 by admin). Rebuild: knowledge.py build --conn dev-admin --app Vision
- DEV Vision: sub-var CurMonth changed Nov -> Dec; answers use the live value.
- 2 conventions are still unconfirmed (knowledge.py status).
```

When the gate is unreachable:
```
Hyperion knowledge: could not check DEV (gate EPM-HOST:19000 unreachable); snapshots unchecked since 2026-12-06.
```

**What the model does with it** (one rule in `SKILL.md`):
- When a stale line is present and the user asks a Hyperion question, say that the snapshot is stale and offer the rebuild before answering.
- Otherwise ignore the line.
- Never rebuild without the user's agreement, because a build runs for minutes.

The same facts are available any time through `status`, which repeats the daily check without the once-a-day stamp.

## 5. Hook installation (cross-platform)

- **Where.** The installer adds a `SessionStart` hook with the matcher `startup` to the user's Claude Code settings (`~/.claude/settings.json`; on Windows, `%USERPROFILE%\.claude\settings.json`). It changes nothing else, and keeps a backup of the previous file.
- **The command** uses the **absolute path of the Python interpreter that ran the installer** and the absolute path of `knowledge.py`, both quoted. No `py`/`python3` guessing and no shell variables, so it works the same way in Git Bash, cmd and on macOS:
  ```
  "C:/Users/NAME/AppData/Local/Programs/Python/Python312/python.exe" "C:/Users/NAME/.claude/skills/hyperion-knowledge/scripts/knowledge.py" daily
  ```
- **Timeouts.** The hook's own timeout is set to 20 seconds, above the command's 15-second budget.
- **Failure is harmless.** If Python or the skill is missing, the command prints one line pointing to the checker (`check.sh` / `check.cmd`) and exits 0. A hook must never block a session.
- **Removal:** `install.py --no-daily-check`, or delete the hook entry.

## 6. Haiku and token cost

- **Fresh day:** one line, about 30 tokens, once per day.
- **Stale:** at most 4 lines with exact commands. The model only relays and offers (§4).
- **Later sessions that day:** nothing, unless a problem is unresolved (one line).
- **No skill loading** is needed for the check itself: the hook runs a script, not the model.

## 7. Security

- Read-only requests from the shared allow-list only (ADR-001 §8).
- **No prompts.** Connections without a stored password are skipped with "password missing (run hyperion_conn.py password NAME)". The check never asks for one.
- **Nothing is sent anywhere except the Hyperion gate.** The output holds names, dates and stamps only, no data values.
- **Opt-in at install.** The README and the installer's output state what runs at session start and how to remove it.

## 8. Open items

| # | Item | How it will be settled |
|---|---|---|
| F1 | Does the `SessionStart` hook run on this server despite the lean-ctx shell policy? (Hooks are run by Claude Code, not by the Bash tool.) | R0: install the hook in a test profile, start a session, read the output |
| F2 | Which signal really changes on a cube refresh and on an outline edit (`GetOutline` timestamp vs `LAST_SCHEMA_UPDATE` vs jobs) | R0: compare after the next refresh the owner runs anyway; until then all three are used |
| F3 | Time of the full daily check on Vision (3 cubes) through the gate | R0: measure; the target is ≤ 5 seconds |
| F4 | How the hook output reaches the model in this Claude Code version (plain stdout vs `additionalContext` JSON) | R0: test both; use what works, with plain text as the fallback |
| F5 | Behaviour when two sessions start at once | A file lock on `daily.json`; the second session waits ≤ 1 second, then exits silently |

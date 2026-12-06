---
name: hyperion-mdx-query
description: Query Essbase data behind Oracle Hyperion Planning 11.1.2.4 applications (Vision, cld_hr) with MDX through Provider Services (XMLA), read-only, and save the result as CSV. Lists cubes/plan types, dimensions and members (names and aliases) to build the query. Use this whenever the user wants specific numbers from Hyperion/Essbase/Planning — "cash for Jul–Sep FY13 forecast", "revenue by entity", "headcount in cld_hr", "run this MDX", an ad-hoc grid or slice, or member lookups (children of TD, what is entity 420) — even if they don't say "MDX". If the user names a Planning data form, use hyperion-form-data instead. Not for writing data, calculations or running rules.
allowed-tools: Bash, Read, Write
---

# Query Hyperion data with MDX (XMLA, read-only)

One script does everything. Run it, read its last line (`RESULT {json}`), report.

Add `--conn NAME` to any command to choose the connection (see *Connection and source*).

## Running the scripts (Linux server, macOS, Windows)

Every command below has the form `PY "DIR/scripts/SCRIPT.py" ...`. Write `PY` and `DIR` out in full every time, because shell variables such as `$PY` may be blocked.

- `PY` is Python 3.9 or newer: on Linux and macOS `python3` (or the full path of a newer Python if `python3` is older than 3.9), on Windows `py -3`.
- `DIR` is this skill's base directory, shown above as "Base directory for this skill". Change `\` to `/` and keep the quotes, because Windows paths often contain spaces.
- Linux and macOS example: `python3 ~/.claude/skills/hyperion-mdx-query/scripts/mdx_query.py cubes --app Vision`
- Windows example: `py -3 "C:/Users/NAME/.claude/skills/hyperion-mdx-query/scripts/mdx_query.py" cubes --app Vision`

## If Python fails, run the checker

First, on Windows only: if `py -3` is not found, run the same command once with `python` in its place. If a command still fails because of Python itself, run the checker. Signs of that:
- `command not found`, `is not recognized`, or "Python was not found" (the Windows Store placeholder);
- `RESULT` says Python 3.9 or newer is needed;
- a `SyntaxError` before any `RESULT` line (the Python is too old);
- `ModuleNotFoundError` or `ImportError`, or `RESULT` names a missing module or package.

The checker command (macOS, Linux and Windows; Claude Code's shell on Windows is Git Bash):
`sh "DIR/../hyperion-connections/scripts/check.sh"`
If `sh` is missing on Windows: `cmd //c "DIR\..\hyperion-connections\scripts\check.cmd"`.

Then:
- Show the user every `MISSING` line with its fix. Mention `OPTIONAL` lines briefly.
- Never install software yourself (winget, brew, sudo dnf/apt, pip). The user does that. Afterwards run the checker again, then the original command.
- If the shell refuses to run the checker (a shell policy or allowlist), say so. Ask the user to run the same command in their own terminal. Do not look for another way around the block.
- `--install` also installs the skills. Add it only when the user asks.

## Pick the command

| The user wants | Command |
|---|---|
| cubes of an application | `PY "DIR/scripts/mdx_query.py" cubes --app APP` |
| dimensions of a cube | `PY "DIR/scripts/mdx_query.py" dims --app APP --cube CUBE` |
| members (top level, or children of one) | `PY "DIR/scripts/mdx_query.py" members --app APP --cube CUBE --dim DIM` (add `--parent NAME_OR_ALIAS`) |
| run a query, save CSV | `PY "DIR/scripts/mdx_query.py" query --app APP --mdx "SELECT ..."` (optional `--out FILE.csv`, `--formatted`) |
| a long query | write it to a `.mdx` file with the Write tool, then `... query --app APP --mdx-file FILE.mdx` |

Known cubes: `Vision` → `Plan1`, `Plan2`, `Plan3`; `cld_hr` → `HR`. For any other application, run `cubes` first.

## Build the query

```
SELECT {[Jul],[Aug],[Sep]} ON COLUMNS,
       {[1110],[1150]} ON ROWS
FROM [Vision].[Plan1]
WHERE ([Forecast],[Working],[TD],[P_TP],[FY13])
```

- Put one member of **every dimension** that is not on rows or columns into `WHERE`. A dimension you leave out uses its top member, which usually has no data. If `RESULT` has a `note` saying every cell is empty, that's the reason: add the missing members and run the query again.
- Write members as `[name]`. Use the member **name** (`TD`, `420`, `1110`), not the alias (`Total Department`, `Sales East`). `members` shows both as `name (alias)`. Names are case-sensitive.
- Vision Plan1 dimensions: Account, Period, Year, Scenario, Version, Entity, Product. Useful names: Scenario `Forecast`/`Plan`, Version `Working` (checked: Forecast+FY13 and Plan+FY14 have data), Entity `TD`, Product `P_TP`, Year `FY13`/`FY14`.
- Handy sets: `[Q3].Children`, `{[Jul]:[Sep]}`, `[TD].Children`. Use `NON EMPTY` before `{...} ON ROWS` to drop empty rows.
- Only `SELECT` and `WITH ... SELECT` statements are sent. Anything else is refused with exit `2`.

## Read the result

The last line is `RESULT {...}`. Exit code: `0` ok, `2` setup problem or query refused, `3` unknown member/dimension/cube, `4` server/network error.

- On success, report the `csv` path, `rows` × `columns` and `cells_with_values`. Lines before `RESULT` preview the first rows. Row and column labels in the output are aliases (for example `1110: Cash`).
- On exit `3`, the `error` names the unknown member. Look it up with `members` (try the parent dimension), fix the query, and run it once more. Don't guess more than twice.

## Connection and source

- Every command takes `--conn NAME` from the stored connections (hyperion-connections skill). Without it, the default connection is used.
  - `--conn prod` / `--conn test` / `--conn dev` works when that environment has exactly one connection.
  - If the user names an environment ("in prod", "test data") or a connection, pass it.
- Start every answer with the `source` from `RESULT`, for example: "From DEV data (connection dev-admin): …". If the user compares environments, run once per `--conn` and name each source.
- If `RESULT` says no connection, a missing password, or the wrong role, stop. Show the `error` and its `choices`, and point the user to the hyperion-connections skill. The user sets passwords in their own terminal. Never ask for a password in chat, and never put one in a command.
- Any role (`user`, `developer`, `admin`) can run MDX.

## Rules

- **Read-only:** this skill can't write data, load data, run calculations or run business rules. If the user asks for any of that:
  - Do the read part, if there is one.
  - Say plainly: "I can only read data. Changing values or running calculations changes the live cube and is done by a planner or an administrator."
  - Don't offer to do it later or "with approval", and don't look for another script.
- **Errors:** on exit `4`, show the `error` text. Retry at most once, and only for a network timeout.

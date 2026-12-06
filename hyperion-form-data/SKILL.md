---
name: hyperion-form-data
description: Read the numbers in Oracle Hyperion Planning 11.1.2.4 data forms (web forms, composite forms) through the Smart View protocol and save them as CSV. Read-only. Lists forms, shows a form's layout (POV, page, rows, columns), and fetches a form's data, optionally for a chosen page member (e.g. another entity or department). Use this whenever the user wants the data, values, figures or contents of a Planning form in an application such as Vision — "pull the Balance Sheet forecast", "what's in Revenue Forecast for Sales East", "dump the Expense Drivers form to CSV" — even if they don't say "Smart View". For free-form queries not tied to a form, or for applications without forms (cld_hr), use hyperion-mdx-query. For form definitions/XML (not data), use hyperion-planning-export. Not for saving data, submitting forms or running business rules.
allowed-tools: Bash, Read
---

# Read Hyperion Planning form data (Smart View, read-only)

One script does everything. Run it, read its last line (`RESULT {json}`), report.

Add `--conn NAME` to any command to choose the connection (see *Connection and source*).

## Running the scripts (Linux server, macOS, Windows)

Every command below has the form `PY "DIR/scripts/SCRIPT.py" ...`. Write `PY` and `DIR` out in full every time, because shell variables such as `$PY` may be blocked.

- `PY` is Python 3.9 or newer: on Linux and macOS `python3` (or the full path of a newer Python if `python3` is older than 3.9), on Windows `py -3`.
- `DIR` is this skill's base directory, shown above as "Base directory for this skill". Change `\` to `/` and keep the quotes, because Windows paths often contain spaces.
- Linux and macOS example: `python3 ~/.claude/skills/hyperion-form-data/scripts/form_data.py forms --app Vision`
- Windows example: `py -3 "C:/Users/NAME/.claude/skills/hyperion-form-data/scripts/form_data.py" forms --app Vision`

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
| which forms exist | `PY "DIR/scripts/form_data.py" forms --app APP` (optional `--match TEXT`) |
| how a form is laid out, which page members it offers | `PY "DIR/scripts/form_data.py" layout --app APP --form "FORM NAME"` |
| the form's data as CSV | `PY "DIR/scripts/form_data.py" get --app APP --form "FORM NAME"` |
| the data for another page member | add `--page "Entity=Sales East"` (repeatable, one per page dimension) |
| only rows/columns that have data | add `--suppress-missing` |
| a chosen output folder | add `--out DIR` (default `./hyperion_data`; files go to `DIR/APP/`) |

- Form and application names are exact (`Vision`, `Balance Sheet - Forecast`). If you're not sure of the name, run `forms --match WORD`. If `get` returns `did_you_mean`, pick from it; don't guess twice.
- `--page` only works for dimensions listed under `page` by `layout`. Each choice looks like `420 (Sales East)`; pass the name `420` or the alias `Sales East`. Dimensions under `pov` are fixed by the form and can't be changed here. If the user needs a different POV, use hyperion-mdx-query.
- A composite form (kind `composite form`) gives one CSV per subform. `--page` doesn't work on it; get the subform by its own name instead.

## Read the result

The last line is `RESULT {...}`. Exit code: `0` ok, `2` setup problem, `3` application/form/page member not found, `4` server/network error.

For `get`, report for each file: the `csv` path, `rows` × `cols`, `cells_with_values`, the `pov` (member names such as `TD` = Total Department) and `page` if set.
The CSV's first rows are column headers (for example year, then period). The first columns hold the row members, and empty cells mean no data. Members are shown as name and alias where the form defines them (`1110: Cash`, `420 (Sales East)`), so find rows by name or alias. Members the form expands at run time can show only the name. Show a few numbers only if the user asks about values; read them from the CSV with the Read tool.

## Connection and source

- Every command takes `--conn NAME` from the stored connections (hyperion-connections skill). Without it, the default connection is used.
  - `--conn prod` / `--conn test` / `--conn dev` works when that environment has exactly one connection.
  - If the user names an environment ("in prod", "test data") or a connection, pass it.
- Start every answer with the `source` from `RESULT`, for example: "From DEV data (connection dev-admin): …". If the user compares environments, run once per `--conn` and name each source.
- If `RESULT` says no connection, a missing password, or the wrong role, stop. Show the `error` and its `choices`, and point the user to the hyperion-connections skill. The user sets passwords in their own terminal. Never ask for a password in chat, and never put one in a command.
- Any role (`user`, `developer`, `admin`) can read form data.

## Rules

- **Read-only:** the client blocks every write or execute request, so this skill can't save values, submit or approve forms, or run business rules. If the user asks for any of that:
  - Do the read part, if there is one.
  - Say plainly: "I can only read form data. Saving values or running rules changes the live application and is done by a planner in Smart View or the Planning web UI."
  - Don't offer to do it later or "with approval", and don't look for another script.
- **Errors:** on exit `4`, show the `error` text. Retry at most once, and only for a network timeout.

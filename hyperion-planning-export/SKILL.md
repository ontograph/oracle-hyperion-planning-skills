---
name: hyperion-planning-export
description: Export objects from an Oracle Hyperion Planning 11.1.2.4 application (data forms, composite forms, business rules and rule sets, dimensions, smart lists, menus, task lists, substitution variables, security/access, settings) into a ZIP through LCM, and list which objects an application has. Read-only on the server. Use this whenever the user wants to export, back up, download, snapshot, dump or list Planning/LCM objects or artifacts of an application such as Vision or cld_hr, or get form/rule definitions as files — even if they don't say "LCM". Not for importing, restoring, copying into an application, or reading cell data.
allowed-tools: Bash, Read
---

# Export Hyperion Planning objects (LCM, read-only)

One script does everything. Run it, read its last line (`RESULT {json}`), report.

Add `--conn NAME` to any command to choose the connection (see *Connection and source*).

## Running the scripts (Linux server, macOS, Windows)

Every command below has the form `PY "DIR/scripts/SCRIPT.py" ...`. Write `PY` and `DIR` out in full every time, because shell variables such as `$PY` may be blocked.

- `PY` is Python 3.9 or newer: on Linux and macOS `python3` (or the full path of a newer Python if `python3` is older than 3.9), on Windows `py -3`.
- `DIR` is this skill's base directory, shown above as "Base directory for this skill". Change `\` to `/` and keep the quotes, because Windows paths often contain spaces.
- Linux and macOS example: `python3 ~/.claude/skills/hyperion-planning-export/scripts/planning_export.py list --app Vision`
- Windows example: `py -3 "C:/Users/NAME/.claude/skills/hyperion-planning-export/scripts/planning_export.py" list --app Vision`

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
| what objects/types an app has | `PY "DIR/scripts/planning_export.py" list --app APP` |
| everything (backup) | `PY "DIR/scripts/planning_export.py" export --app APP --all` |
| one folder, e.g. smart lists | `PY "DIR/scripts/planning_export.py" export --app APP --path "/Global Artifacts/Smart Lists"` |
| one type, e.g. all forms | `PY "DIR/scripts/planning_export.py" export --app APP --type "Data Form"` |
| files to read, not just a ZIP | add `--unzip` |
| a chosen output folder | add `--out DIR` |

- `--path` and `--type` can be repeated and combined. Application names are exact (`Vision`, `cld_hr`).
- If you don't know the exact type or folder name, run `list` first. When nothing matches, `RESULT` contains `all_types_in_app` — pick from it, don't guess twice.
- Common types: `Data Form`, `Composite Form`, `Rule`, `Ruleset`, `Calc Script`, `Smart List`, `Menu`, `Task List`, `Dimension`, `Substitution Variable`, `Access`, `User Preferences`, `Application Settings`.
- `Essbase Data` is skipped by default because the server returns no file for it.

## Read the result

The last line is `RESULT {...}`. Exit code: `0` ok, `2` setup problem, `3` nothing matched, `4` server/network error.
On success, tell the user: object count, types, `zip` path and `bytes`, and `unzipped_to` if used. The output folder also holds `entries.json` (object list) and `summary.json`.

## Connection and source

- Every command takes `--conn NAME` from the stored connections (hyperion-connections skill). Without it, the default connection is used.
  - `--conn prod` / `--conn test` / `--conn dev` works when that environment has exactly one connection.
  - If the user names an environment ("in prod", "test data") or a connection, pass it.
- Start every answer with the `source` from `RESULT`, for example: "From DEV data (connection dev-admin): …". If the user compares environments, run once per `--conn` and name each source.
- If `RESULT` says no connection, a missing password, or the wrong role, stop. Show the `error` and its `choices`, and point the user to the hyperion-connections skill. The user sets passwords in their own terminal. Never ask for a password in chat, and never put one in a command.
- Exports need a `developer` or `admin` connection; a `user` connection is refused.

## Rules

- **Export only:** this skill never imports. If the request includes importing, restoring, copying into, or overwriting an application:
  - Do only the export part, if there is one.
  - Say plainly: "I can only export. I won't import into <app>; importing overwrites a live application and is done by an administrator through a separate procedure."
  - Don't offer to import later or "once you approve", don't describe how to import, and don't look for another script. Even with approval, this skill has no import path.
- **Errors:** on exit `4`, show the `error` text. Retry at most once, and only for a network timeout. A logon failure means a wrong password or missing LCM Administrator role, and retrying won't fix it.
- **Exports are read-only** on the server, so they are safe to run, but a full export of a big application can take minutes. Use a Bash timeout of 600000 ms.

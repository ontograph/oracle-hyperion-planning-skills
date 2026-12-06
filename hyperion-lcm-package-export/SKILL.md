---
name: hyperion-lcm-package-export
description: Get objects out of Oracle Hyperion Shared Services LCM export packages (EPM 11.1.2.4) — list the packages in the server's import_export folder, download a package over HTTP as a ZIP, summarize which applications and object types it contains, and extract objects (data forms, rules, dimensions, smart lists, users/groups CSV, Calculation Manager rules) as files. Read-only. Use this whenever the user mentions an LCM package, an import_export folder, a migration/export package zip, Export.xml, or wants files out of an existing LCM export — even if they just say "the HR export" or "the backup package". For exporting live from a Planning application, use hyperion-planning-export instead. Not for importing, uploading or creating packages.
allowed-tools: Bash, Read
---

# Get objects out of LCM packages (read-only)

One script does everything. Run it, read its last line (`RESULT {json}`), report.

Add `--conn NAME` to any command to choose the connection (see *Connection and source*).

## Running the scripts (Linux server, macOS, Windows)

Every command below has the form `PY "DIR/scripts/SCRIPT.py" ...`. Write `PY` and `DIR` out in full every time, because shell variables such as `$PY` may be blocked.

- `PY` is Python 3.9 or newer: on Linux and macOS `python3` (or the full path of a newer Python if `python3` is older than 3.9), on Windows `py -3`.
- `DIR` is this skill's base directory, shown above as "Base directory for this skill". Change `\` to `/` and keep the quotes, because Windows paths often contain spaces.
- Linux and macOS example: `python3 ~/.claude/skills/hyperion-lcm-package-export/scripts/lcm_package.py summary PACKAGE`
- Windows example: `py -3 "C:/Users/NAME/.claude/skills/hyperion-lcm-package-export/scripts/lcm_package.py" summary PACKAGE`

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
| which packages exist on the server | `PY "DIR/scripts/lcm_package.py" packages` |
| a package as a ZIP file | `PY "DIR/scripts/lcm_package.py" download NAME` (optional `--out FILE`) |
| what is inside a package | `PY "DIR/scripts/lcm_package.py" summary PACKAGE` |
| the object files | `PY "DIR/scripts/lcm_package.py" extract PACKAGE --out DIR` |
| only some objects | add `--app HP-HR` and/or `--match 'Smart Lists'` (regex on the path) |

- `PACKAGE` is a local folder or `.zip`. A name from `packages` lives in the server's LCM folder `<MIDDLEWARE_HOME>/user_projects/<EPM instance>/import_export/NAME`. On the Hyperion server, pass that path directly; on another computer (Windows, macOS), `download` it first and pass the ZIP.
- Inside a package, each application folder is `<PRODUCT>-<app>`: `HP-HR` (Planning), `CALC-Calculation Manager`, `HSS-Shared Services`. Run `summary` before `extract --app` if you don't know the folder names.
- Useful `--match` values: `Data Forms/`, `Smart Lists`, `Standard Dimensions`, `Rules`, `Native Directory` (users/groups CSV), `Access Permissions`.

## Read the result

The last line is `RESULT {...}`. Exit code: `0` ok, `2` setup problem, `3` not found or nothing matched, `4` server/network/package error.
Report the paths (`zip`, `out`), the size or file counts, and for `summary` the applications with their main object types.

## Connection and source

- Every command takes `--conn NAME` from the stored connections (hyperion-connections skill). Without it, the default connection is used.
  - `--conn prod` / `--conn test` / `--conn dev` works when that environment has exactly one connection.
  - If the user names an environment ("in prod", "test data") or a connection, pass it.
- Start every answer with the `source` from `RESULT`, for example: "From DEV data (connection dev-admin): …". If the user compares environments, run once per `--conn` and name each source.
- If `RESULT` says no connection, a missing password, or the wrong role, stop. Show the `error` and its `choices`, and point the user to the hyperion-connections skill. The user sets passwords in their own terminal. Never ask for a password in chat, and never put one in a command.
- Only `download` uses a connection, and it needs `developer` or `admin`. `packages`, `summary` and `extract` read local files; their `source` says so.

## Rules

- **Read-only:** this skill never imports, uploads or creates packages. A new package is made with the Shared Services LCM console (`Utility.sh` has never been run here). If the user asks for a live export of a Planning application, use the `hyperion-planning-export` skill.
- **Sensitive files:** packages can contain security data (`Users.xml`, Native Directory CSV). Keep extracted files in the folder the user chose, and don't print their contents unless asked.
- **Unsafe ZIPs:** if `extract` reports an unsafe path, the ZIP contains entries that would escape the output folder. Report it and stop.

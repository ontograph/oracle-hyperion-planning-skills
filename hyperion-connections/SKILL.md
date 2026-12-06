---
name: hyperion-connections
description: Manage the stored Hyperion EPM connections (URL, release, user, encrypted password) per environment (dev, test, prod) and role (user, developer, admin) that every Hyperion skill uses. Lists, shows, adds, edits, renames, removes and tests connections, sets the default, and explores what a connection can see (applications, plan types, Essbase cubes, forms). Use it whenever the user mentions Hyperion/Planning/Essbase connections, environments, credentials, logins, "switch to prod", "which server", "test the connection", "add a test environment", or another Hyperion skill reports a missing connection, password or role. Passwords are typed by the user in their own terminal, never in chat.
allowed-tools: Bash, Read
---

# Hyperion connections (shared by all Hyperion skills)

One script manages the connections. Run it, read its last line (`RESULT {json}`), report.

## Running the scripts (Linux server, macOS, Windows)

Every command below has the form `PY "DIR/scripts/SCRIPT.py" ...`. Write `PY` and `DIR` out in full every time, because shell variables such as `$PY` may be blocked.

- `PY` is Python 3.9 or newer: on Linux and macOS `python3` (or the full path of a newer Python if `python3` is older than 3.9), on Windows `py -3`.
- `DIR` is this skill's base directory, shown above as "Base directory for this skill". Change `\` to `/` and keep the quotes, because Windows paths often contain spaces.
- Linux and macOS example: `python3 ~/.claude/skills/hyperion-connections/scripts/hyperion_conn.py list`
- Windows example: `py -3 "C:/Users/NAME/.claude/skills/hyperion-connections/scripts/hyperion_conn.py" list`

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

## Install on Windows, macOS or another Linux computer

If the user asks how to use these skills on their own computer, tell them:

1. Copy the whole Hyperion `_wrk` folder (it has `api/` and `skills/`) to the computer.
2. Run the checker in `_wrk/skills`. On Windows that is `check.cmd --install` (in cmd, or double-click `check.cmd` to check only). On macOS/Linux/Git Bash it is `sh check.sh --install`.
   - The checker finds Python 3.9+ and checks its modules (ssl, zlib, XML, tkinter for the window, curses for `ui`), the API clients, Git for Windows and Claude Code. For every missing piece it prints the fix for that OS (winget, brew, dnf/apt, python.org, the Store-alias trap on Windows, and EL7's too-old python3).
   - With `--install` it links or copies the `hyperion-*` skills into `~/.claude/skills`, records where `api/python` is, and installs third-party packages from `skills/wheels` (offline; `requirements.txt` lists them, none are needed today).
   - On Windows without Developer Mode it copies the skills, so run it again after updating `_wrk`.
   - The same checker is part of this skill: `sh "DIR/scripts/check.sh"` (or `DIR\scripts\check.cmd`). See *If Python fails, run the checker* above.
3. Add connections with the window: `py -3 "<home>/.claude/skills/hyperion-connections/scripts/hyperion_conn.py" gui`. On Windows they can also double-click `Hyperion Connections.pyw`. Each computer has its own encrypted store; passwords are never copied between computers.
4. The computer must reach the gate URL (e.g. `https://EPM-HOST:19000`), so VPN may be needed. `test NAME` shows which services answer.
5. Restart Claude Code.

## Pick the command

| The user wants | Command |
|---|---|
| see all connections | `PY "DIR/scripts/hyperion_conn.py" list` (optional `--env prod`) |
| details of one | `PY "DIR/scripts/hyperion_conn.py" show NAME` |
| add one | `PY "DIR/scripts/hyperion_conn.py" add NAME --env dev --role admin --url https://EPM-HOST:19000 --user admin` (optional `--release 11.2`, `--description "..."`, `--default`) |
| change one | `PY "DIR/scripts/hyperion_conn.py" edit NAME --url ... --user ... --role ... --env ... --release ...` (or `--rename NEW`) |
| make one the default | `PY "DIR/scripts/hyperion_conn.py" default NAME` |
| remove one (the user asked for it) | `PY "DIR/scripts/hyperion_conn.py" remove NAME --yes` |
| check that logins work | `PY "DIR/scripts/hyperion_conn.py" test NAME` (or `--all`) |
| what a connection can see | `PY "DIR/scripts/hyperion_conn.py" explore NAME` (optional `--app Vision`) |

- **Names:** use `ENV-ROLE`, for example `dev-admin`, `test-developer`, `prod-user`.
  - Environments: `dev`, `test`, `prod`. Roles: `user`, `developer`, `admin`. Release: `11.1.2.4` (default) or `11.2`.
  - `--url` is the web server gate, for example `https://EPM-HOST:19000`.
- **Roles decide what the other skills may do.** All of them are read-only.
  - `user`: read form data and run MDX.
  - `developer` and `admin`: also LCM exports and package downloads.
- **Choosing a connection:** other skills take `--conn NAME`. `--conn prod` also works when only one prod connection exists. Without `--conn`, they use the default (marked `*` in `list`).

## Passwords: the user types them, never you

- After `add`, `RESULT` says the password is missing. Tell the user to run one of these in **their own terminal**, not in chat and not through you:
  - `PY "DIR/scripts/hyperion_conn.py" password NAME` (prompts without echo).
  - `PY "DIR/scripts/hyperion_conn.py" ui` (the full-screen manager: create, view, edit, test, explore).
  - The window version for Windows, macOS or Linux with a display: `hyperion_conn.py gui`. On Windows it is `py -3 "DIR/scripts/hyperion_conn.py" gui`, or double-click `Hyperion Connections.pyw` in `DIR/scripts`; on macOS, `python3 "DIR/scripts/hyperion_conn.py" gui`. Each computer keeps its own store (Windows `%APPDATA%\Hyperion`, macOS `~/Library/Application Support/Hyperion`, Linux `~/.config/hyperion`).
- Never ask for a password in chat. Never put one in a command, and never read the store files to find one.
  - If the user pastes a password in chat anyway, don't use it. Tell them to set it in their terminal and to change it, because chat is logged.
- Passwords are stored encrypted, and `list`/`show` only say `stored` or `missing`.
- If `RESULT` mentions `HYPERION_VAULT_KEY`, a wrong vault key, or a file mode, stop and show the user the `error` text.

## Answer

Start every answer with the source: "From DEV data (connection dev-admin): …". `show`, `test` and `explore` return it as `source`. `test` and `explore` change nothing on the server.

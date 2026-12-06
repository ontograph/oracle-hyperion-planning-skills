# Installing the Hyperion skills for Claude Code

Step-by-step guide for Linux, macOS and Windows. For what the skills do, see [README.md](README.md).

## Conventions in this guide

- `PY` is Python 3.9 or newer:
  - Linux and macOS: `python3` (or the full path of a newer Python, for example `python3.12`);
  - Windows: `py -3` (if that is not found, `python`).
- `DIR` is the installed folder of a skill, for example `~/.claude/skills/hyperion-connections`
  (Windows: `C:/Users/NAME/.claude/skills/hyperion-connections`). Use `/` instead of `\` and keep the quotes, because
  Windows paths often contain spaces.
- Every script prints `RESULT {json}` as its last line.
- On Windows, Claude Code's shell is Git Bash. The `sh` commands below also work there; in `cmd`, use the `.cmd` files.

## 1. Requirements

- Python 3.9 or newer with the modules `ssl`, `zlib`, `pyexpat` and `sqlite3`.
  - Optional: `tkinter` for the `gui` window, `curses` for the terminal `ui` (not part of Python on Windows).
  - Standard library only. No third-party packages are needed today.
- Claude Code.
- Git for Windows on Windows (the checker looks for it).
- Network access from the computer to the EPM web server gate, for example `https://EPM-HOST:19000`. VPN may be needed.
- The `_wrk` folder with `api/` and `skills/` side by side. The skills import the API clients from `_wrk/api/python`.
- Supported operating systems: Linux, macOS, Windows. Windows and macOS behaviour is tested offline only.

## 2. Copy the files

Copy the whole `_wrk` folder (with `api/` and `skills/`) to the computer. Do not copy only `skills/`: without `api/python`
the skills cannot reach the server.

## 3. Run the checker

From the `_wrk/skills` folder:

| OS | Check only (writes nothing) | Check and install |
|---|---|---|
| Linux, macOS, Git Bash | `sh check.sh` | `sh check.sh --install` |
| Windows `cmd` | `check.cmd` (or double-click it) | `check.cmd --install` |

The checker finds a usable Python and checks its modules, the API clients, Git for Windows and Claude Code. For every
`MISSING` line it prints the fix for your OS (winget, brew, dnf/apt, python.org). `OPTIONAL` lines (tkinter, curses,
Claude Code on PATH) do not block the install.

Install missing software yourself, then run the checker again. Arguments after `--install` are passed to `install.py`,
for example `sh check.sh --install --copy`.

## 4. Install with install.py

`check.sh --install` and `check.cmd --install` run `install.py`. You can also run it directly from `_wrk/skills`:

```
PY install.py
```

What it does:

1. Runs the same checks. On a blocking problem it stops with exit code 2 and changes nothing.
2. Puts every `hyperion-*` skill folder into `~/.claude/skills` (or `--target`).
3. Writes `install.json` (`api_python`, `skills_source`) into the connection store folder, so copied skills find the API
   clients and the source folder.
4. Installs the packages listed in `requirements.txt` from `wheels/` (none today).
5. Prints the next steps. Exit code 0 is ok, 2 is a problem.

### Link mode and copy mode

- **Link (default):** each skill folder is a symlink to `_wrk/skills/hyperion-*`. Updates to `_wrk` take effect at once.
- **Copy:** used with `--copy`, or automatically where symlinks are not allowed (Windows without Developer Mode). Folders
  are copied without `tests/` and `__pycache__`, with a marker file `.hyperion-install`. Run the installer again after
  every update.
- The installer replaces only links and copies it made itself. If a folder with the same name exists and was not made
  by the installer, that skill is reported as `skipped` (remove or rename the folder, then run again).

### Options

| Option | What it does |
|---|---|
| `--check` | Checks only; writes nothing. |
| `--target DIR` | Install into `DIR` instead of `~/.claude/skills`. |
| `--copy` | Copy the skill folders instead of linking them. |
| `--api DIR` | Folder of the API clients (default: `../api/python` next to `skills/`). |
| `--daily-check` | Also add the daily freshness check hook (step 9). |
| `--no-daily-check` | Remove that hook. |
| `--settings PATH` | The Claude Code `settings.json` changed by `--daily-check` / `--no-daily-check` (default `~/.claude/settings.json`). |
| `--download-wheels` | On a computer with internet: fetch the wheels listed in `requirements.txt` into `wheels/`. |

### The wheels folder

`wheels/` holds `.whl` files for the packages in `requirements.txt`, so computers without internet can install them.
`requirements.txt` lists no packages today. If one is added:

1. Add a line `name` or `name==version` to `requirements.txt`.
2. On a computer with internet: `PY install.py --download-wheels`. For another computer add, for example,
   `--platform win_amd64 --python-version 3.12` or `--platform macosx_11_0_arm64 --python-version 3.12`.
3. Copy `skills/wheels/` with the rest of `_wrk` and run `check.sh --install` / `check.cmd --install` on each computer.

Packages are installed into `<store folder>/site-packages/pyXY`, which every skill puts on its import path.

### Restart Claude Code

Restart Claude Code after the install so it loads the skills.

### Routing note for hyperion-knowledge

The descriptions of `hyperion-mdx-query` and `hyperion-form-data` do not mention `hyperion-knowledge` at present; the
routing line was removed while `hyperion-knowledge` was not installed. After `hyperion-knowledge` is installed, the routing
sentence can be added back to those two descriptions, and the check
`test_siblings_do_not_mention_knowledge_until_installed` in `hyperion-knowledge/tests/test_skill_md.py` flipped.

## 5. Add a connection

Ask Claude ("add a dev connection"), or run in your terminal (`DIR` = the `hyperion-connections` folder):

```
PY "DIR/scripts/hyperion_conn.py" add dev-admin --env dev --role admin --url https://EPM-HOST:19000 --user USER
```

- Optional: `--release 11.2` (default `11.1.2.4`), `--description "..."`, `--default`.
- Names: `ENV-ROLE`, for example `dev-admin`, `test-developer`, `prod-user`. Environments: `dev`, `test`, `prod`.
- Roles: `user` reads form data and runs MDX; `developer` and `admin` can also run LCM exports and package downloads.
- Other commands: `list`, `show NAME`, `edit NAME ...` (or `--rename NEW`), `default NAME`, `remove NAME --yes`.

## 6. Set the password in your own terminal

Never type a password in the Claude chat, and never put it in a command line. Run one of these yourself:

```
PY "DIR/scripts/hyperion_conn.py" password dev-admin    # prompts without echo
PY "DIR/scripts/hyperion_conn.py" ui                    # full-screen manager: create, view, edit, test, explore
PY "DIR/scripts/hyperion_conn.py" gui                   # window (Windows, macOS, Linux with a display)
```

On Windows you can also double-click `Hyperion Connections.pyw` in `DIR/scripts`.

Passwords are stored encrypted. The store and key live in a per-user folder:

| OS | Folder |
|---|---|
| Linux | `~/.config/hyperion` |
| macOS | `~/Library/Application Support/Hyperion` |
| Windows | `%APPDATA%\Hyperion` |

`HYPERION_CONN_DIR` overrides the folder. Each computer has its own store; passwords are never copied between computers.
If you pasted a password in chat by mistake, change it, because chat is logged.

## 7. Test the connection

```
PY "DIR/scripts/hyperion_conn.py" test dev-admin
PY "DIR/scripts/hyperion_conn.py" explore dev-admin --app Vision
```

`test` shows which services answer (Smart View, XMLA, REST, LCM); `test --all` tests every connection. `explore` lists
applications, plan types, cubes and forms. Both change nothing on the server. Or ask Claude: "test my hyperion dev
connection".

## 8. First knowledge build

`DIR` is now the `hyperion-knowledge` folder:

```
PY "DIR/scripts/knowledge.py" build --conn dev-admin --app APP
```

- A build runs in steps of about one minute. Each step ends with `Build NN% done (stage S).` and a `next` command.
- Run the same command again until the result is `ok` ("Snapshot of APP built: ...").
- Or ask Claude ("Build the knowledge snapshot for Vision"): it repeats the step by itself, at most 20 times per request.
- A stopped build continues where it stopped. `--restart` drops an unfinished build and starts a new one.
- The build only reads: requests outside an allow-list are refused before they are sent.
- The first successful build of an application writes a proposed conventions file. Nothing in it is used as confirmed
  until the owner confirms it (see [RUNBOOK.md §3](hyperion-knowledge/docs/RUNBOOK.md)).

Check the snapshot at any time:

```
PY "DIR/scripts/knowledge.py" status --conn dev-admin --app APP
```

## 9. Optional: daily freshness check

From `_wrk/skills`:

```
PY install.py --daily-check       # add the hook
PY install.py --no-daily-check    # remove it again
```

- `--daily-check` adds one Claude Code `SessionStart` hook (matcher `startup`, timeout 20 s) that runs
  `knowledge.py daily`. It is added only when `hyperion-knowledge` is installed.
- It keeps a backup `settings.json.hyperion-bak-YYYYMMDDHHMMSS` and changes nothing else in `settings.json`.
- `--no-daily-check` removes only that entry, again with a backup.
- The check runs at most once a day, is limited to 15 seconds and prints one line (for example that a snapshot is fresh,
  or stale with the command to rebuild it). It never rebuilds by itself.

## 10. Upgrading

1. Replace the `_wrk` folder (`api/` and `skills/`) with the new version.
2. Link mode: nothing else to do. Copy mode: run `sh check.sh --install` / `check.cmd --install` (or `PY install.py`,
   with the same options as before, for example `--copy` or `--target DIR`) again.
3. Restart Claude Code.

Connections and passwords stay in the store folder and are not touched. If `hyperion-knowledge` reports a snapshot
"made by another version", run `build` again.

## 11. Uninstalling

`install.py` has no uninstall option. To remove the skills:

1. If the daily check was added: `PY install.py --no-daily-check`.
2. Delete the `hyperion-*` links or copies in `~/.claude/skills` (or your `--target` folder).
3. Optional, removes connections, encrypted passwords and snapshots:
   - the store folder (table in step 6);
   - the knowledge snapshot folder: Linux `~/.config/hyperion/knowledge`, macOS
     `~/Library/Application Support/Hyperion/knowledge`, Windows `%LOCALAPPDATA%\Hyperion\knowledge`
     (`HYPERION_KNOWLEDGE_DIR` overrides it).
4. Restart Claude Code.

## 12. Troubleshooting

| Symptom | What to do |
|---|---|
| `command not found`, `is not recognized`, "Python was not found", `SyntaxError`, "Python 3.9 or newer is needed", a missing module | Run the checker (step 3) and fix every `MISSING` line. |
| A skill says no connection, a missing password or the wrong role | Steps 5 and 6. |
| `test` fails or a skill exits with code 4 | Check network or VPN access to the gate URL; check the password. |
| A skill is `skipped` by the installer | A folder not made by the installer has the same name in the target; remove or rename it. |
| Skills not found in Claude Code | Restart Claude Code; check `~/.claude/skills`. |

For `hyperion-knowledge` (builds, locks, stale snapshots, conventions, exit codes) see
[hyperion-knowledge/docs/RUNBOOK.md](hyperion-knowledge/docs/RUNBOOK.md) §4.

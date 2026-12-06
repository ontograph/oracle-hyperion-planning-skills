# Hyperion knowledge: owner runbook

For the owner of the skill. `PY` below is Python 3.9 or newer (on Linux and macOS `python3` or the full path of a newer
Python, on Windows `py -3`). `K` is the installed script:
`~/.claude/skills/hyperion-knowledge/scripts/knowledge.py` (source: `<release>/skills/hyperion-knowledge/scripts/knowledge.py`).
Exact data shapes are in `contracts.md`.

**Status:** Accepted on DEV Vision 2026-12-06 (read-only build, golden check 16/16 cells, live Haiku eval 12/12).
Still open: G1, G2, admin password change, Q1, P1, A0 baseline, F1 (daily hook seen live). Until G1 is decided, use it on sample data (Vision) only.

## 1. Install

From the skills source folder (`<release>/skills`):

| Step | Command |
|---|---|
| check only, write nothing | `sh check.sh` (Windows: `check.cmd`), or `PY install.py --check` |
| install all `hyperion-*` skills | `sh check.sh --install`, or `PY install.py` |
| install and add the daily check | `PY install.py --daily-check` |
| remove the daily check again | `PY install.py --no-daily-check` |

- The installer links (or, with `--copy` or on Windows without symlinks, copies) every `hyperion-*` folder into
  `~/.claude/skills`. Run it again after an update when skills were copied.
- `--daily-check` adds one `SessionStart` hook to `~/.claude/settings.json` (other file: `--settings PATH`): the command
  `"<python>" "<...>/knowledge.py" daily`, matcher `startup` (new sessions only), timeout 20 s. A hook written by an older
  installer without the matcher is replaced by one with it. It keeps a backup `settings.json.hyperion-bak-YYYYMMDDHHMMSS` and changes
  nothing else. `--no-daily-check` removes only that entry (again with a backup).
- After the install, and only then, put the routing lines back into the descriptions of `hyperion-mdx-query` and
  `hyperion-form-data`. Restart Claude Code.

## 2. First build

```
PY K build --conn dev --app Vision
```

- A build runs in steps of at most about 60 seconds: no new unit of work starts in the last 30 seconds (one request
  timeout), and build requests are not retried (a failed step simply continues at the next run). Each step ends with `Build NN% done (stage S).` and a `next` command. Run the same
  command again until the result is `ok` ("Snapshot of Vision built: ..."). Claude does this by itself (at most 20 times per
  request). Stages: dims, members, aliases, props, smartlists, outline, rules, forms.
- The build only reads (allow-listed requests; writes and rule runs are refused before sending). Every session is logged out.
- A stopped build continues where it stopped. An unfinished build older than 12 hours is dropped and started again.
- `--restart` drops the unfinished build and starts a new one: `PY K build --restart --conn dev --app Vision`. It acts only
  when it holds the lock: while another build runs it gets "already running" and fails nothing.
- **Lock file:** `<snapshot folder>/<connection>/<app>.db.lock`, holding `<pid> <token>`. A second build at the same time gets
  "A build of Vision is already running" and changes nothing (no schema reset, no restart, no clean-up of an unfinished file).
  A lock not touched for 10 minutes is taken over (checked twice, then replaced atomically); a build removes the lock only
  while it still holds its own token.
- Composite forms are stored by name only ("Composite parts not read"): the only request that lists their parts
  (`GetCompositeForm`) also returns cell data and is refused, like `GetFormSlice` and `GetFormGridNoData`.
- Member descriptions are stored when the server sends them in the member list (the captured Vision answer has none).
- The finished snapshot becomes active only at the end; the last 3 finished builds are kept.

**Where the snapshot lives** (`HYPERION_KNOWLEDGE_DIR` overrides all of these):

| OS | Folder |
|---|---|
| Linux | `~/.config/hyperion/knowledge` (or `$HYPERION_CONN_DIR/knowledge`) |
| macOS | `~/Library/Application Support/Hyperion/knowledge` |
| Windows | `%LOCALAPPDATA%\Hyperion\knowledge` |

Inside: `<connection>/<app>.db` (mode 600), `knowledge.log` (one line per command, no values), `daily.json` and `daily.lock`
(daily check), `value-*.csv` (big `value` grids).

## 3. Conventions

File: `<folder>/<app>.json`, where the folder is `HYPERION_CONVENTIONS_DIR` if set, else `<release>/knowledge/conventions`
when the skill runs from the source folder (also through the install symlink), else `<snapshot folder>/conventions` (copied
installs). Format: `contracts.md` §4.

- **Proposed file.** The first successful `build` of an application without a conventions file writes one with proposed
  Scenario/Version/Year defaults and time words (`status: proposed` only) and says "Proposed conventions written to PATH;
  nothing is confirmed until the owner confirms it." An existing file is never changed by a build.
- `status` tells how many Scenario/Version/Year defaults are not confirmed yet.

- **Confirmable** sections: `glossary`, `defaults`, `time_words`. An entry is used as confirmed only when it has
  `status: confirmed`, `confirmed_by` and `confirmed_on`.
- Confirm one existing entry, with your name:
  `PY K conventions confirm --section defaults --key Version --by "Your Name" --conn dev --app Vision`
- What confirmation changes: Scenario, Version and Year defaults, and the time words "this year" / "last year" / "this month" /
  "last month", are used **only** when confirmed; otherwise the skill asks. Glossary entries are used only when confirmed.
  Other dimensions may use a proposed default; the answer then says "proposed convention, not yet confirmed".
- `exclude_dims` (dimensions not collected, e.g. personal data) takes effect at the next build. It is not confirmable.
- Overrides per environment go under `env.<env>` (e.g. `env.prod.defaults.Version`).

## 4. Troubleshooting

| Symptom | What to do |
|---|---|
| Python not found, `SyntaxError`, "Python 3.9 is needed", missing module | Run the checker: `sh <skills>/hyperion-connections/scripts/check.sh` (Windows: `check.cmd`). Fix every `MISSING` line it prints. |
| Exit code 2 | Setup or usage: bad command line, connection or password not set up, or an unexpected error. Read the `say` sentence. |
| Exit code 3 | Not found / nothing matched / no snapshot. Try other words, or build. |
| Exit code 4 | The server could not be read. Nothing was changed. Test the connection with the `hyperion-connections` skill, try later. |
| "A build of APP is already running" | Wait. If no build is running (e.g. a crash), the lock is taken over after 10 minutes, or delete `<app>.db.lock`. |
| "made by another version. Build it again." | The snapshot has an older schema. `build` deletes it and builds a new one. |
| Build stopped with a server error or "session expired" | Run `build` again: it continues from the last step. If it keeps failing, test the connection. |
| Build failed: "the unit ... failed 3 times" | The same step failed three times for a reason other than the network. Look at the error, then `build` (starts a new build). |
| Daily line says "unreachable" or "no stored password" | Set the password in the connection manager; the check runs again in the next session. |
| Snapshot stale | `PY K status --conn dev --app Vision`, then the build command it prints. |

## 5. Tests and evals

From the skill folder (`<release>/skills/hyperion-knowledge`), with `PY`:

| What | Command | Pass |
|---|---|---|
| all unit tests (offline, temp folders only) | `PY tests/run_tests.py` | ends with `OK` |
| Python 3.9 syntax gate | `PY tests/check_py39.py` | `OK` |
| offline eval (no model, no network) | `PY tests/run_haiku_eval.py --offline` | `OK` |
| live eval, step 1 | `PY tests/run_haiku_eval.py --live` | prints one prompt per case; run each in a fresh Haiku agent against DEV |
| live eval, step 2 | `PY tests/run_haiku_eval.py --score FILE` | FILE = `{"<id>": {"answer": "...", "calls": N}}`; gate: all but 2 cases pass, 0 forbidden words, median calls ≤ 2 |

The live eval needs a finished snapshot, G1 and your go.

## 6. Never

- Never paste a password in chat. Type it in the connection manager (`hyperion-connections`), in your own terminal.
- Never confirm a convention without your name in `--by`, and never on someone else's behalf.
- Never point the skill at PROD before G1 and G2 are settled.
- Never edit the `.db` files by hand; delete the file and build again instead.

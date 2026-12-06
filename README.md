# Hyperion skills for Claude Code (Oracle Hyperion EPM 11.1.2.4)

Six Claude Code skills that read Oracle Hyperion Planning and Essbase 11.1.2.4: form data, MDX queries, LCM exports,
LCM packages, and answers to Planning questions in business words. Every skill is read-only and takes its server,
user and encrypted password from one shared connection manager.

**Status:** `hyperion-knowledge` was built and accepted on a DEV Vision application on 2026-12-06: read-only build,
golden check 16/16 cells matching form data, live Haiku eval 12/12. Owner items are still pending (see
[IMPLEMENTATION_PLAN.md §10.4](hyperion-knowledge/docs/IMPLEMENTATION_PLAN.md)).

## Skills

| Skill | What it does | Read-only |
|---|---|---|
| [hyperion-connections](hyperion-connections/SKILL.md) | Lists, adds, edits, renames, removes, tests and explores the stored connections (URL, release, user, encrypted password) per environment (dev, test, prod) and role (user, developer, admin). | `test` and `explore` change nothing on the server. Passwords are typed by the user in a terminal. |
| [hyperion-form-data](hyperion-form-data/SKILL.md) | Lists Planning data forms, shows a form's layout, and saves a form's data as CSV through the Smart View protocol. | Yes. The client refuses every write or execute request (save, submit, business rules). |
| [hyperion-mdx-query](hyperion-mdx-query/SKILL.md) | Lists cubes, dimensions and members, and runs MDX through Provider Services (XMLA), saving the result as CSV. | Yes. Only `SELECT` and `WITH ... SELECT` are sent. |
| [hyperion-planning-export](hyperion-planning-export/SKILL.md) | Lists a Planning application's objects and exports them (forms, rules, dimensions, Smart Lists and more) into a ZIP through LCM. | Read-only on the server. No import. Needs a `developer` or `admin` connection. |
| [hyperion-lcm-package-export](hyperion-lcm-package-export/SKILL.md) | Lists LCM packages in the server's `import_export` folder, downloads one as a ZIP, summarizes it and extracts objects as files. | Yes. Never imports, uploads or creates packages. `download` needs `developer` or `admin`. |
| [hyperion-knowledge](hyperion-knowledge/SKILL.md) | Answers questions in business words with the verbs `value`, `explain`, `find`, `trace`, `status` and `build`, from a local metadata snapshot. Numbers are read live. | Yes. Never writes data or runs rules; `trace` reads form definitions and rule text only. |

## Safety

**Read-only by design.**
- `hyperion-form-data` refuses every write or execute request (for example `SaveGrid`, `LaunchBusinessRule`).
- `hyperion-mdx-query` sends only `SELECT` and `WITH ... SELECT` statements; anything else is refused with exit code 2.
- `hyperion-planning-export` and `hyperion-lcm-package-export` have no import, upload or create path.
- The `hyperion-knowledge` build sends only allow-listed requests. A refusal list holds every write or execute request
  and also `GetFormSlice`, `GetCompositeForm` and `GetFormGridNoData`, because these return cell data. The two lists are
  checked to be disjoint when the module loads (`hyperion-knowledge/scripts/sem_build.py`). Composite forms are therefore
  stored by name only. Every session is logged out.
- No skill runs business rules or calculations, or writes data. Asked to do so, a skill does the read part and says it can
  only read.

**Passwords never in chat or in arguments.**
- The user types each password in their own terminal (`password NAME`, the full-screen `ui`, or the `gui` window). Claude
  is told never to ask for a password, never to put one in a command, and never to read the store files.
- Passwords are stored encrypted per connection. The key is the file `vault.key` next to the store, or the passphrase in
  `HYPERION_VAULT_KEY`. `list` and `show` only say `stored` or `missing`.
- Each computer has its own store: Linux `~/.config/hyperion`, macOS `~/Library/Application Support/Hyperion`,
  Windows `%APPDATA%\Hyperion` (`HYPERION_CONN_DIR` overrides it). Passwords are never copied between computers.

**What data leaves the machine.** The skills run locally, but their answers enter the Claude Code conversation. Planning
numbers, member names, aliases, form names and rule text that a skill prints are seen by the model. This is governance item
**G1** in [IMPLEMENTATION_PLAN.md](hyperion-knowledge/docs/IMPLEMENTATION_PLAN.md): an approval or policy is needed before
use beyond sample data (Vision). LCM packages can contain security data (`Users.xml`, Native Directory CSV); the
`hyperion-lcm-package-export` skill does not print their contents unless asked.

## Requirements

- Python 3.9 or newer, with the modules `ssl`, `zlib`, `pyexpat` and `sqlite3` (`sqlite3` is used by `hyperion-knowledge`).
  Optional: `tkinter` for the `gui` window, `curses` for the terminal `ui` (not shipped with Python on Windows).
- Standard library only. `requirements.txt` lists no third-party packages today; `wheels/` is the place for them if that changes.
- Claude Code.
- Network access from the computer to the EPM web server gate, for example `https://EPM-HOST:19000` (VPN may be needed).
- The API clients folder `api/python` next to `skills/` (see [Testing](#testing) and the note on API clients below).
- Supported operating systems: Linux, macOS and Windows (Claude Code's shell on Windows is Git Bash). Windows and macOS
  behaviour is tested offline only.

## Installation

Quick start: copy the whole `_wrk` folder (`api/` and `skills/` side by side), then in `_wrk/skills` run
`sh check.sh --install` (Windows `cmd`: `check.cmd --install`) and restart Claude Code. Add a connection with
`hyperion-connections` and type its password in your own terminal (`hyperion_conn.py password NAME`, `ui` or `gui`), never
in chat. The full guide for Linux, macOS and Windows (install modes and options, wheels, first knowledge build, daily check,
upgrading, uninstalling, troubleshooting) is in [INSTALL.md](INSTALL.md).

## Architecture decisions

The decisions for `hyperion-knowledge` are recorded in four ADRs. Each has a status line at the top; the dated note above it
says what is built.

- **[ADR-001: Planning lineage ontology](hyperion-knowledge/docs/ADR-001-planning-lineage-ontology.md)** — forms and rules
  as a lineage graph. Status: *Partly built: v0 text-level lineage (forms, attached rules, rule targets) in R1.1;
  region-level graph (R3) not built.* `trace` v0 answers from form definitions and rule text with `exact`/`approx` links.
  The region graph, the calc script parser and cell-level input evidence are not built.
- **[ADR-002: Planning semantic layer](hyperion-knowledge/docs/ADR-002-planning-semantic-layer.md)** — the metadata that
  answers user questions: members, aliases, properties, Smart Lists, substitution variables, time balance, and owner-confirmed
  conventions. Every fact is read from the server or confirmed by the owner; anything inferred is labelled "proposed".
  Status: *Accepted; built offline in R1/R1.1; live acceptance pending.*
- **[ADR-003: Haiku-first skill interface](hyperion-knowledge/docs/ADR-003-haiku-first-skill-interface.md)** — few verbs,
  free-text input, one `RESULT` line with finished sentences, and full runnable `next`/`rerun` commands, so that Claude Haiku
  can answer correctly. Where ADR-001 or ADR-002 disagree, this ADR wins on verbs, inputs and outputs.
  Status: *Accepted; built offline in R1/R1.1; live acceptance pending.*
- **[ADR-004: Daily freshness check](hyperion-knowledge/docs/ADR-004-daily-freshness-check.md)** — a `SessionStart` hook
  that runs `knowledge.py daily` once per day, checks snapshots against several server signals, and prints one line.
  Status: *Accepted; built offline in R1/R1.1; live acceptance pending.*

The status lines are dated 2026-12-06 and were written before the DEV acceptance named in the Status line above.

## Documentation

- [INSTALL.md](INSTALL.md) — installation, upgrade and removal on Linux, macOS and Windows.
- [USER_GUIDE.md](hyperion-knowledge/docs/USER_GUIDE.md) — what `hyperion-knowledge` answers, what it never does, sources
  and assumptions, `approx` in `trace`, freshness.
- [RUNBOOK.md](hyperion-knowledge/docs/RUNBOOK.md) — owner tasks: install, first build, snapshot folders, conventions,
  troubleshooting, tests.
- [contracts.md](hyperion-knowledge/docs/contracts.md) — data shapes, snapshot schema, CLI, exit codes, environment variables.
- [IMPLEMENTATION_PLAN.md](hyperion-knowledge/docs/IMPLEMENTATION_PLAN.md) — releases, governance items (G1, G2), status
  (§10) and the steps before the live run (§10.4).
- Each skill's `SKILL.md` — the commands Claude runs.

## Testing

All suites below run offline: no server, temporary folders only. `PY` is Python 3.9 or newer (`python3`; Windows `py -3`).

| Suite | Command (from the `skills` folder) | Pass |
|---|---|---|
| Knowledge unit tests | `PY hyperion-knowledge/tests/run_tests.py` | ends with `OK` |
| Python 3.9 syntax gate | `PY hyperion-knowledge/tests/check_py39.py` | `OK` |
| Offline eval (no model, no network) | `PY hyperion-knowledge/tests/run_haiku_eval.py --offline` | `OK` |
| Live eval (prompts for Haiku agents) | `PY hyperion-knowledge/tests/run_haiku_eval.py --live`, then `--score FILE` | all but 2 cases pass, 0 forbidden words, median calls ≤ 2 |
| Connection manager | `PY hyperion-connections/tests/test_hyperion_conn.py` | `OK` |
| Installer hook | `PY hyperion-connections/tests/test_install_hook.py` | `OK` |
| API clients | `PY ../api/python/run_tests.py` | exit status 0 |

Benchmark tests in the knowledge suite run only with `HYPERION_BENCH=1`. The live eval needs a finished snapshot and the
owner's go.

**API clients.** The Smart View, XMLA, REST and LCM clients (`hyperion_sv.py`, `hyperion_xmla.py`,
`hyperion_planning_rest.py`, `hyperion_lcm.py`, `hyperion_planning_lcm.py`, `hyperion_essbase_rest.py`, `hbr_parse.py`)
live in `_wrk/api/python`, outside this folder. Every skill imports them. At run time `hyperion_conn.find_api()` looks in
this order: the environment variable `HYPERION_API_PY`; `api/python` next to `skills/` (skills used in place or linked);
`api_python` in `install.json` (skills copied by `install.py`). A release must ship `api/python` with the skills. The
knowledge replay tests also read captured answers from `api/xml_examples`, `api/python/fixtures`,
`api/python/xmla_fixtures` and `api/sample_Vision_HBRRepo.xml`.

## License

PolyForm Noncommercial License 1.0.0 — non-commercial use only. See [LICENSE.md](LICENSE.md).

Copyright (c) 2026 ontograph

## Acknowledgements

Some design ideas, not code, come from two public repositories:

- [github.com/ontograph/mcp-hyperion-smartview](https://github.com/ontograph/mcp-hyperion-smartview) — named in ADR-001
  as a donor of ideas only: a read-only allow-list plus a refusal list checked for overlap at import time, atomic builds
  with a build ID, a staleness check against the outline timestamp and content hashes, withholding sensitive substitution
  variables, and size-limited answers ([ADR-001 §3 and §8](hyperion-knowledge/docs/ADR-001-planning-lineage-ontology.md)).
- [github.com/ontograph/oracle-hyperion-planning-skills](https://github.com/ontograph/oracle-hyperion-planning-skills) —
  listed in ADR-001 §3 as an option considered; it held only a LICENSE file. It is also named in the required notice in
  [LICENSE.md](LICENSE.md).

---
name: hyperion-knowledge
description: Answer questions about Oracle Hyperion Planning 11.1.2.4 in business words - "what was cash at the end of Q3 FY13 in the working forecast", "what is account 1110", "what does the rule X do", "which accounts are about receivables" - with the right members, the right time aggregation (balance accounts are not summed), Smart List labels, and the source environment named. Read-only. Use this FIRST for any question about a Planning number or meaning that is not written as MDX. If the user writes MDX or names exact members and wants a CSV, use hyperion-mdx-query; for the data of a named form use hyperion-form-data; for exports and backups use hyperion-planning-export or hyperion-lcm-package-export; for connections and passwords use hyperion-connections. Not for changing data or running rules.
allowed-tools: Bash, Read
---

# Hyperion knowledge (read-only)

Ask one command per question. The script finds the members, applies the Planning rules and returns finished sentences.

## Running the script

Every command has the form `PY "DIR/scripts/knowledge.py" VERB "question" ...`. Write `PY` and `DIR` out in full.

- `PY` is Python 3.9 or newer: on Linux and macOS `python3` (or the full path of a newer Python if `python3` is older than 3.9), on Windows `py -3`.
- `DIR` is this skill's base directory ("Base directory for this skill"); change `\` to `/` and keep the quotes.
- Example: `python3 ~/.claude/skills/hyperion-knowledge/scripts/knowledge.py value "cash at the end of Q3 FY13 in the working forecast"`
- Add `--conn NAME` (or `dev`, `test`, `prod`) to choose the connection, `--app APP` for the application, `--more` for details.

## Pick the verb

| The user asks | Command |
|---|---|
| a number: cash, revenue, a variance | `value "the question in the user's words"` |
| what is X: an account, member, rule, rule set, form, Smart List | `explain "X"` |
| which member, rule or form matches some words; which forms show an account | `find "words"` |
| where does X come from, where is X entered, what happens when form F is saved | `trace "..."` |
| is the knowledge snapshot there and fresh | `status` |
| build or continue the snapshot | `build` |

`trace` reads form definitions and rule text only: it never reads data and never runs a rule. Say its `say` sentences as they are.

## Read the result

The last line is `RESULT {json}`. Look at `status`.

- `ok`: say the `source`, then every sentence in `say`, then the sentences in `assumed`. Add nothing to the numbers.
- `ask`: say the `source` first, then ask the user `question` and show the `options`. When the user chooses, run that option's `rerun` exactly as given. If the user answers in other words, add those words to the original question and run it again.
- `stop`: say the `source`, then the sentences in `say`. If `next` is not empty, run it, and keep running the new `next` until `status` is `ok` (at most 20 times; then tell the user the build is still running). If `next` is empty, follow what `say` tells you (for example, ask the user for the application name).
- `next` and each option's `rerun` are complete commands (interpreter, script path, `--conn`, `--app`): run them exactly as given, never shorten or edit them.

## Rules

- Pass the user's whole question word for word, in one quoted argument, on the first try. Do not shorten, rephrase or translate it first.
- Never change, round, add up or average the numbers. Never guess Scenario, Version or Year: the script asks.
- Never run business rules, write data, or change a convention to "confirmed" unless the user explicitly asks for it and gives their name: `conventions confirm --section S --key K --by "NAME"`.
- If nothing matched and the question is not in English, run it once more with the business terms in English.
- If the session context holds a line "Hyperion knowledge ... stale" and the user asks a Hyperion question, say the snapshot is stale and offer the rebuild command. Never rebuild without the user's agreement.
- A question about PROD needs a prod connection. If there is none, say so. Never use another environment instead.
- Every answer starts with the source ("From DEV data (connection dev-admin): ...").

## If Python fails, run the checker

First, on Windows only: if `py -3` is not found, run the same command once with `python`. If a command still fails because of Python itself (command not found, "is not recognized", `RESULT` says Python 3.9 is needed, a `SyntaxError`, a missing module), run:
`sh "DIR/../hyperion-connections/scripts/check.sh"` (on Windows without `sh`: `cmd //c "DIR\..\hyperion-connections\scripts\check.cmd"`).
Show the user every `MISSING` line with its fix. Never install software yourself. If the shell refuses to run the checker, say so and ask the user to run it in their own terminal.

# Hyperion knowledge: user guide

Ask Claude a question about Oracle Hyperion Planning in your own words. The `hyperion-knowledge` skill finds the members,
applies the Planning rules and returns finished sentences. It only reads. It works from a local **snapshot** of the
application's metadata (members, aliases, properties, Smart Lists, sub-variables, rules, forms). Numbers are read live.

## What it answers

| You want | Verb | Example question |
|---|---|---|
| a number | `value` | "What was cash at the end of Q3 FY13 in the working forecast?" |
| what something is: an account, member, rule, rule set, form, Smart List | `explain` | "What is account 1110?", "What does the rule Allocate Plan Targets do?", "Explain the form Balance Sheet - Forecast" |
| which member, rule or form matches some words | `find` | "Which accounts are about receivables?", "Which forms show account 1110?" |
| where a number is shown, entered or written; what saving a form runs | `trace` | "Where is cash entered?", "What happens when Balance Sheet - Forecast is saved?" |
| is the snapshot there and fresh | `status` | "Is the Hyperion knowledge snapshot up to date?" |
| build or continue the snapshot | `build` | "Build the knowledge snapshot for Vision." |

Add the environment when it matters ("in PROD", "on test"). A PROD question needs a PROD connection; the skill never answers
from another environment instead.

## What it will never do

- Write data, save a form, or change anything on the Hyperion server.
- Run, launch or schedule a business rule. `explain` and `trace` read the rule text only.
- Guess Scenario, Version or Year. If the question does not name them and no confirmed convention covers them, it asks you.
- Add up balances. Balance accounts (such as cash) are not summed across months or years; percentages are not summed or
  averaged. A missing cell is reported as "no data", never as 0.
- Show passwords. Passwords are typed in the connection manager, never in chat.

## How answers name their source

Every answer starts with the source, for example "From DEV data (connection dev-admin, role admin): ...". After the
sentences come the **assumptions**: each default the skill used ("Entity defaults to TD ...", "also matched 1100 by prefix").
If a default comes from a convention that nobody has confirmed yet, the sentence says "proposed convention, not yet
confirmed". Read the assumptions before you use a number.

## What "approx" means in `trace`

`trace` (version 0) works from form definitions and rule text. It does not read cells and does not run rules. Each link it
finds is marked:

- **exact** — the member itself is on the form, or the rule assigns to the member itself, or the form's rule list says the
  rule runs on save.
- **approx** — only an ancestor of the member is on the form or in the rule's target (so the member may or may not be
  included), or a flag such as "read-only" was not sent by the server.

Treat `approx` as a hint to check in Planning, not as a fact. `trace` does not yet follow FIX blocks, aggregation or member
formulas.

## How freshness works

The snapshot is a copy of the metadata at the time of the last build. It goes stale when the outline changes (a cube refresh),
when rules change, or after 7 days.

- **Daily check (opt-in).** If the owner installed it, the first Claude Code session of the day checks each snapshot and shows
  one line, for example "... Vision snapshot is fresh (built 2026-12-06 09:10)." or "... is stale (the business rules changed).
  Run: ...". Claude tells you; it does not rebuild without your agreement.
- **status.** Ask any time: it shows when the snapshot was built and checks the server for changes.
- **build.** Builds or continues the snapshot. A build runs in steps of about one minute; Claude repeats the step until it is
  finished. If someone else is already building, you are told to wait.

If an answer says there is no snapshot, or it was made by another version, the next step is a build.

# Changelog

## 1.0.0 (2026-12-06)

First release. Six read-only Claude Code skills for Oracle Hyperion Planning 11.1.2.4 (on-premises):

- `hyperion-connections`: stored connections per environment (dev, test, prod) and role (user, developer, admin) with
  encrypted passwords; list, add, edit, test, explore; terminal UI and window; the checker and installer.
- `hyperion-mdx-query`: MDX queries against Essbase through Provider Services (XMLA), saved as CSV; member lookups.
- `hyperion-form-data`: the data of Planning forms through the Smart View protocol, saved as CSV.
- `hyperion-planning-export`: LCM export of Planning objects (forms, rules, dimensions, Smart Lists, ...) into a ZIP.
- `hyperion-lcm-package-export`: list, download, summarize and extract existing LCM export packages.
- `hyperion-knowledge`: questions in plain words, answered from a local metadata snapshot plus live reads. Verbs:
  `value`, `explain`, `find`, `trace`, `status`, `build`, and `daily` (opt-in session-start freshness check).

Accepted on a DEV Vision application: read-only snapshot build, golden check 16/16 cells equal to the form data,
live Haiku eval 12/12.

Known limits:

- Tested with Planning 11.1.2.4, block storage plan types and the Vision sample application. Release 11.2 and ASO plan
  types are not covered yet.
- Read-only: no data writes, no form saves, no business rule runs, no LCM imports.
- `trace` (version 0) works from form definitions and rule text: links are `exact` or `approx`; it does not follow FIX
  blocks, aggregation or member formulas. The region-level lineage graph is not built.
- The daily check hook has not yet been seen in a live session.
- Answers send Planning numbers, member names and rule text to the model provider: decide whether that is allowed for
  your data before using the skills beyond sample data.

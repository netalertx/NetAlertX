---
name: phased-migration
description: 'Read before running any multi-step, multi-unit migration in this repo (a frontend rewrite, a multi-stage dependency upgrade, a schema migration touching several call sites) that spans more than one PR or more than a few days. Covers the tracking apparatus that catches "looks done" silently meaning "mostly done": a status tracker, one doc per migration unit, a cross-unit parity matrix, a three-stage Plan/Review/Acceptance gate where the reviewer is never the implementer, and a per-dimension review flow (Parity, Settings, DRY, Code standards, Readability) run by separate skill-loading agents and tracked in a Y/F/- grid.'
---

# Phased Migration Methodology

Use this whenever a migration can't land in one PR: a multi-page frontend rewrite, a multi-step dependency upgrade, a schema migration touching several call sites. The point is catching "I touched this" silently being recorded as "this is done," and making sure an independent reviewer, not the implementer, is the one checking for unexpected breakage, not just the plan's own test matrix.

## 1. One status tracker: phase table plus an append-only changelog

A single status doc with two parts: a phase table (Phase | Status | Evidence | Next step) and a dated changelog below it, one row per real change, each row naming exactly what was tested and how (e.g. "120 comparison cases before/after", "18/18 integrated views passed"). Append-only: don't rewrite history, add to it.

## 2. One doc per migration unit, same skeleton every time

For a multi-page/multi-component migration, one doc per unit (page, component, dependency) with: scope (what replaces what, what's explicitly out), a preserved-contracts section (what must still behave identically, a table if there's a clean function/endpoint mapping), what was actually verified and how (exact counts, not "tested"), and an honest open-limitations list naming real ambiguities rather than hiding them.

## 3. One cross-unit parity matrix, three-tier status vocabulary

A single matrix (rows = units, columns = source/precondition/contract/test-cases/status) separate from the per-unit docs. Status is three-valued, not a checkbox: cataloged (inventoried, not yet tested), partially tested (some sub-cases passed, not signed off), tested (verified, but still unit-local, not "the whole migration is done"). A trailing section records known pre-existing bugs discovered during the migration, explicitly separate from new regressions the migration itself introduced, otherwise every old quirk a characterization test surfaces gets mistaken for a new bug.

## 4. Plan, then independent Review, then Acceptance: three separate documents

For each discrete migration unit:

- **Plan** (implementer): current vs. target state, one named priority must-not-break criterion stated up front, then numbered steps ending in a release/rollback plan.
- **Review** (a different person or agent than the plan's author, not a re-read by the implementer): an adversarial, independent pass against what was actually executed, documenting any bug it finds that the plan's own test matrix missed, plus its own explicit limits (what wasn't checked).
- **Acceptance** (final record): shipped state with hashes/versions, repeats the bug-found-and-fixed narrative from the review so it stands alone, full pass-count tables, its own limits section.

Keep these three as separate documents or separate PR stages, not one combined "migration notes" file. Collapsing them is what lets a blind spot the plan's own author has go unchecked. In this repo, "independent review" maps onto `/code-review ultra` or a fresh subagent that did not write the plan, plus a genuinely separate acceptance pass; it does not map onto the same agent re-reading its own work.

## 5. Enumerated must-preserve contracts, split by layer, counted not estimated

Separate the server/API-contract obligations (every read/write endpoint that must keep working, session/auth rules, response-shape contracts for anything consumed by both the old and new implementation during a parallel-run period) from the client/DOM-contract obligations (selectors still referenced by not-yet-migrated code, global functions still called from inline handlers, storage keys that must not collide). Count the actual surface before claiming a unit's migration is complete (grep the real number of ids/handlers/keys affected) rather than estimating. A blanket rename or cleanup is only safe once the count is known.

## 6. A dedicated test-environment doc and a dedicated synthetic-data doc, kept separate

Test-environment doc: the exact fixture/wait protocol (what's checked, how long to wait, what counts as settled), a running pass-count log as units get added, so a reader can see progress without re-deriving it from CI. Synthetic-data doc: a fixture-generation mechanism with a hard safety boundary (never touches real data/config) and an anchor-date mechanism, so fixtures with relative timestamps ("2 hours ago") don't silently go stale and stop matching relative-time filters over time. Separate pre-existing bugs found while building the fixture from new findings, same reasoning as item 3.

## 7. Interrogate every "sugar"/"cosmetic"/"not needed" rationalization against its actual ground truth, in the Review step

When a plan explains away a skipped behavior as decorative or legacy-only, that explanation is itself an unverified claim - checked against how the behavior *reads*, not against the real thing it describes (the setting's actual definition, its real type/enum, the data it would see in production). A passing test suite only proves the code does what the plan says; it says nothing about whether the plan's premise for skipping something was true. The review step (item 4) must name the ground-truth source for each such claim - a config file, a schema, a setting's real constraints - and check it, not just re-run the plan's own tests. A real case: a React port of a page-size dropdown skipped a legacy mechanism with the comment "legacy-only UI sugar, not needed here", reasoned from what it looked like (a dynamic insert into a fixed menu) rather than from the setting's actual definition (a freeform integer input, no enum) - so any admin-configured value outside the hardcoded list silently vanished from the dropdown.

## 8. The index stays a pointer table - create each unit's stub file in the same edit that adds it to the index

A multi-unit migration's top-level index (the epic/overview file) is the first place "just a sentence of detail" accumulates: a one-line table cell grows into a paragraph, an open item restates a whole design, and the index stops being skimmable as a table. The fix is mechanical, not a writing-discipline reminder to apply harder next time: the moment a new unit is added to the index's own table or list, create that unit's own doc file in the same edit - even if it's only a short stub (a Problem and a Goals section, 20-40 lines) for a unit that genuinely won't be designed in full until it's picked up next. The index cell then only ever needs a few words plus a file pointer, because there's nowhere left for detail to accumulate - the real content already has its own home. Writing a stub is not the same as writing the full PRD early, and does not conflict with `prd-writing`'s "written just before it is started, not all up front" - a stub records scope and known constraints so nothing is lost before the full design happens, it is not the full design itself. The same discipline applies to the status doc's changelog (item 1): once a unit has its own file, new changelog rows for that unit should be a pointer plus what was verified (counts, pass/fail), not a second full restatement of design detail the unit's own file already carries - restating it in both places only guarantees the two copies drift apart the next time either one gets a correction.

## 9. Before building a new component against infrastructure a later phase will replace, weigh presentation against logic

If a later phase in the same migration will replace a shared layer new components are built on (a CSS framework, a design system, a rendering library), assess each new component against that upcoming replacement before building it: how much is logic (data fetching, state, interaction handling) that survives the replacement untouched, versus pure presentation (markup/CSS directly coupled to the layer being replaced) that gets thrown away and rebuilt the moment that phase lands. A component that is overwhelmingly presentational, with little logic to preserve, is a poor candidate to build against the soon-to-be-replaced layer now - nearly all the effort is redone, not partially reused - and should be deferred until after that phase, unless it closes a real functional gap users need today, not a cosmetic one. A real case: a first-load skeleton-loading placeholder was deferred until a later design-system-replacement phase specifically because it is almost entirely presentational (markup plus CSS classes, barely any logic) - unlike the same page's data-driven components (a status-aware table, filter dropdowns, a data-fed chart), which mix real logic with their current styling and so only need partial restyling once that phase lands, not a full rebuild.

This complements item 7 from the other direction: item 7 catches a skip justified by a false claim about what's actually skippable; this item catches building something now whose cost will mostly be thrown away later, because nobody weighed the upcoming replacement before starting.

## 10. Review each unit one dimension at a time, each pass by a separate agent that loads its own skills, tracked in a pure grid

Item 4 says the reviewer is never the implementer; this item says what the reviewer actually checks and how the result is recorded, so "reviewed" can't quietly mean "someone skimmed the diff." This is the top tier of the review scale in `CLAUDE.md`'s Code conventions (small change: self-check; non-trivial PR: one fresh subagent; migration unit: this full per-dimension flow) - use it for a migration unit or ported page, not for every change.

**Five dimensions, in this order** (highest-value first, so a pass that runs out of budget has still covered the ones that matter most):

1. **Parity** - does the new unit preserve every contract the unit's doc lists (item 5), including edge cases and persisted state, not just the happy path.
2. **Settings** - every setting/config value the unit reads: is the new code honoring its real definition (type, enum or freeform, default, scope), not a hardcoded subset (item 7).
3. **DRY** - duplicated logic/values, audited per whole concept, not per field (`dry-review` skill).
4. **Code standards** - the repo's own conventions (`CLAUDE.md`'s Code conventions, plus whichever domain skills apply to the files touched).
5. **Readability** - nested ternaries, dense blocks, unclear names, functions doing several jobs. A passing test suite says nothing about this one, so it needs its own pass rather than being assumed covered by the other four.

**One agent per dimension, and it loads its own skills.** A subagent does not inherit the implementer's context or the skills the implementer happened to have read, so the prompt must name the files to read first - otherwise the pass silently reviews against whatever the agent already believes. Give each pass: the unit's plan doc and the exact file list/diff, the single dimension it owns, and the skill files to read before starting:

| Dimension | Tell the agent to read first |
|---|---|
| Parity | This skill (items 3, 5), the unit's preserved-contracts section, the legacy source being replaced |
| Settings | This skill (item 7), the real `config.json`/schema definition of every setting the unit touches |
| DRY | `dry-review`, plus a grep sweep of the touched tree |
| Code standards | `CLAUDE.md` Code conventions, plus the domain skills that match the files touched (e.g. `ux-design-patterns` for UI, `plugin-development` for plugins, `database-patterns` for DB access, `testing-workflow` for tests) |
| Readability | `CLAUDE.md` (docstring, file-size and no-inline-style rules); the agent reads the code cold, which is the point |

Each agent reports findings with file/line and a severity, states its own limits (what it did not check), and does not fix anything - the implementer fixes, then the same dimension is re-run on the fixed code, not trusted from the fix's own description. For a unit large enough to justify it, `/code-review ultra` can stand in for running the five passes by hand, but the grid below still gets filled in per dimension.

**Record it in a pure grid, separate from the changelog prose.** Rows are dimensions, columns are units, one letter per cell, no narrative (the narrative goes in the changelog and the Acceptance doc):

| Dimension      | 01 | 02 | 03 |
|----------------|----|----|----|
| Parity         | Y  | Y  | -  |
| Settings       | Y  | F  | -  |
| DRY            | Y  | F  | -  |
| Code standards | Y  | F  | -  |
| Readability    | -  | Y  | -  |

`Y` = checked, clean. `F` = found an issue, fixed, re-verified. `-` = not checked yet. `.` = unit not started. `n/a` = dimension doesn't apply to this unit (consistent with CLAUDE.md's own review-grid legend). A `-` is not a `Y`, and `n/a` is not `-`: any dimension still `-` when a unit is accepted must be listed by name in the Acceptance doc's limits section, not silently counted as clean. A real case: one unit shipped with Parity and Settings still `-`, because the review rounds that did run were general code-quality passes - the grid made that gap visible, where a prose "reviewed" would have hidden it.

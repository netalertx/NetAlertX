---
name: phased-migration
description: 'Read before running any multi-step, multi-unit migration in this repo (a frontend rewrite, a multi-stage dependency upgrade, a schema migration touching several call sites) that spans more than one PR or more than a few days. Covers the tracking apparatus that catches "looks done" silently meaning "mostly done": a status tracker, one doc per migration unit, a cross-unit parity matrix, and a three-stage Plan/Review/Acceptance gate where the reviewer is never the implementer.'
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

When a plan explains away a skipped behavior as decorative or legacy-only, that explanation is itself an unverified claim - checked against how the behavior *reads*, not against the real thing it describes (the setting's actual definition, its real type/enum, the data it would see in production). A passing test suite only proves the code does what the plan says; it says nothing about whether the plan's premise for skipping something was true. The review step (item 4) must name the ground-truth source for each such claim - a config file, a schema, a setting's real constraints - and check it, not just re-run the plan's own tests. A real case: a React port of a page-size dropdown skipped a legacy mechanism with the comment "legacy-only UI sugar, not needed here", reasoned from what it looked like (a dynamic insert into a fixed menu) rather than from the setting's actual definition (a freeform integer input, no enum) - so any admin-configured value outside the hardcoded list silently vanished from the dropdown. Neither the implementer nor an independent review agent caught it, because grep-ing the setting's own config wasn't on either checklist; it surfaced only when the project owner asked a specific, pointed question instead of accepting the prose.


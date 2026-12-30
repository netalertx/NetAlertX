---
name: netalertx-dry-review
description: Read when deciding whether to extract a shared value/module between two pieces of code, or when running a dedicated DRY pass over a file/PR/directory. Covers auditing every field of a concept once any one field is confirmed shared (not just the field that prompted the check), when NOT to extract (single-consumer values, translated text that coincidentally matches in one locale), and how to keep a shared+bespoke mixed list readable without forcing a second parallel object.
---

# DRY Review

## The core check: audit the whole concept, not just the one field

Two pieces of code can each be a different *representation of the same real-world concept* - a per-item badge and a per-category summary card both represent "what does this status look like," for example, even though they live in different files for different purposes. When one field of such a concept turns out to be genuinely shared (say, its color), the other fields of that same concept - an icon, a canonical name, a translated label key - are now worth the identical check, in the same pass. Don't wait to be asked about each field separately: finding one shared field is the signal to enumerate every field of the concept and check each one before calling the extraction done.

A concrete shape this takes: a per-device status badge and a dashboard status-count tile might each independently define a background color, an icon class, a status name, and a label key for the same status. Confirming the color matches is not the end of the audit - check the icon, the name, and the label key too, in that same sitting, rather than treating each as an unrelated question that surfaces one at a time over several review rounds.

## When NOT to extract

- **A value used by exactly one consumer is not duplication.** Moving a single-use literal into a "shared" module relocates it; it doesn't remove any repetition, because there's nothing to deduplicate against. Extraction is justified by a second real occurrence, not by "this constant deserves its own file."
- **Translated/localized text that coincidentally matches in one locale is not automatically the same translation unit.** Before merging two label keys because their English (or any single-locale) text happens to be identical, check the other locale files. A tile heading and a per-item label can carry genuinely different grammatical requirements (a plural/count-aware phrasing for a dashboard count vs. a singular phrasing for one item) that only shows up once you read a locale where the two diverge. If they diverge anywhere, keep them separate - the apparent duplication was coincidental, not structural. If a shared key is deliberately adopted anyway (the two concepts should say the same thing from now on, by design), record that it's a content decision, not a found duplication.
- **Don't force a second parallel object just to make a list's syntax uniform.** When a list has some entries sourced from a shared concept and others that are legitimately bespoke (no second occurrence to dedupe), mixing inline literals with shared-source references in one ordered list is not messiness to fix with a second object - it's an accurate signal of which entries are which. Splitting into two objects only helps if the list's own order doesn't matter; if order is load-bearing (e.g. it matches an existing render sequence), forcing a second object means re-stitching the original order back together, which is more complex than the mixed list it was meant to simplify. If the repeated property-access syntax for the shared entries feels noisy, write a small local destructuring helper instead of a second data source - it cuts verbosity without inventing a parallel representation.

## Running a dedicated pass

When asked to review a file, PR, or directory for duplication rather than catching it opportunistically:

1. Grep for repeated string literals (CSS classes, status names, API paths) that appear in more than one file.
2. Grep for repeated conditional/switch structures with the same branch conditions in different files.
3. For each hit, identify what real-world concept both occurrences represent, then apply the whole-concept audit above - check every field of that concept, not just the one the grep happened to surface.
4. For any hit involving translated/localized content, check locale files before concluding two keys are mergeable.
5. For any hit with only one real consumer after checking, leave it - note it was checked and found not to qualify, rather than leaving it unexamined.

## Search-before-you-build applies across layers, not just within one file

Grepping the file (or module) you're about to edit is not enough when the logic in question is security/access-control-shaped (auth, CSRF, origin checks, rate limiting) - a second implementation can live in an entirely different layer of the same request path, one a narrow search skips by construction. A real case: checking whether NetAlertX already had a `Sec-Fetch-Site` CSRF check searched `api_server_start.py`'s login logic and the nginx config's `proxy_set_header` directives (header *forwarding* rules) - and still missed a `map`/`if`-based `Sec-Fetch-Site` *access-control* gate already live in the same nginx config file, one block earlier, because it's a different kind of directive (`if (...) { return 403; }`, not a header rule) that the search pattern never looked for. Before concluding a check "doesn't exist" or "needs to be added," grep every layer the request actually passes through - browser/client, reverse proxy (`if`/`map`/`return` blocks, not just `proxy_set_header`), application framework middleware, application code - not just the layer the task description names.

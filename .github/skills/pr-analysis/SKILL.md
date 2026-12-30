---
name: netalertx-pr-analysis
description: How to analyze and respond to GitHub PR review comments in NetAlertX. Use this whenever you are addressing PR feedback, review threads, or inline code comments.
---

# PR Analysis

## Standing Rule: A Repeated Comment Becomes a Skill Update

If a review comment corrects something a skill *should* already cover, don't just fix that one instance — update the relevant skill as part of addressing the comment, same PR, same turn. If no skill covers it yet, that's the signal to create one. Check the skill first, though — sometimes it already covers the point and just wasn't consulted; the fix is in *applying* it, not in the skill being incomplete.

## Required Lenses - Check Every One, Not Just Correctness

This now lives in `CLAUDE.md`'s Code conventions section (always loaded for Claude Code, no skill invocation needed) rather than duplicated here - it applies to every implementation task, not just PR comments, so keeping it PR-scoped meant it only fired when a PR comment happened to be the trigger. For a non-Claude agent where `CLAUDE.md` isn't auto-loaded, read it directly before finishing a PR-comment fix - and for Copilot specifically, the same check is also in `.github/copilot-instructions.md`'s Mandatory Behavioral Overrides. Short version: correctness, performance at scale (10,000+ devices), UX/translation (`getString()`/`lang()`), architecture/placement - run every PR-comment fix through all four, not just the one the comment raised.

## Code Style

- **Prefer explicit, readable logic over compact-but-opaque expressions.** When a built-in/clever expression (e.g. a `max()`-based one-liner) saves a line or two but a reader has to reverse-engineer *why* it produces the right answer, write it out as plain conditional logic instead.

## Before Writing Any Test Code — Non-Negotiable Checklist

Run through this before creating or editing any file under `test/`:

1. **Helpers first:** Check `test/db_test_helpers.py` for existing factories (`make_db`, `make_device_dict`, `insert_device_from_dict`, `DummyDB`). Use them. If what you need doesn't exist, add it there — never define it locally in the test file.
2. **MAC literals must be lowercase:** Every MAC string in fixtures, `parametrize`, assertions, docstrings, and comments must be lowercase hex (e.g. `aa:bb:cc:dd:ee:01`). No exceptions.
3. **Test file location:** Place *new* tests under a subdirectory of `test/` that mirrors the source path (e.g. `test/scan/` for `server/scan/`). Don't add new files directly in `test/` root - a handful of existing ones there (e.g. `test_plugin_helper.py`, `test_wol_validation.py`) predate this convention; that's not license to add more, but don't migrate them unprompted either.
4. **No inline imports:** All imports at the top of the file.

## Before Acting on Any PR Comment

1. Load the `code-standards` skill (Gemini/Copilot) - or, on Claude Code, `Read` `.github/skills/code-standards/SKILL.md` directly, since it isn't registered for the `Skill` tool to load by name. Also follow CLAUDE.md (already in context for Claude Code) for everything beyond that file's scope - architecture/DB-access-layer rules live in CLAUDE.md's Architecture section, not in `code-standards`. All code changes must comply with both before replying.
2. Load `testing-workflow` skill — any test additions or changes must follow it.
3. Load any domain-specific skill relevant to the files being changed (e.g. `database-patterns` for DB writes, `settings-management` for config).


## Fetching Unresolved PR Comments Without `gh` Auth

This environment typically has no `gh auth login` and no `GH_TOKEN` - `gh pr view`/`gh api` fail outright, and the GraphQL API (the only place a thread's `isResolved` flag lives) requires auth even for a public repo. The REST API's comments endpoint works unauthenticated for a public repo and is enough to work from:

```bash
curl -s "https://api.github.com/repos/<owner>/<repo>/pulls/<number>/comments?per_page=100&page=1" > /tmp/pr_comments_p1.json
```

`per_page=100` is the API's own max - a PR with more than 100 *inline review* comments needs additional requests with `page=2`, `page=3`, ... (stop once a page comes back empty) before merging the results; don't assume one call got everything just because the response parsed cleanly. This endpoint covers inline review comments only - a general PR/issue comment (posted on the conversation tab, not attached to a diff line) lives at `/issues/<number>/comments` instead, and a review's own summary comment lives at `/pulls/<number>/reviews`; fetch those too if the user's "actionable comments" could include either.

Group into threads by `in_reply_to_id` (a root comment has it `null`/absent). Treat a thread as still open if it has no reply at all, or if the last reply (bot or human) doesn't say the finding was addressed - but don't assume "zero replies" always means "untriaged": a thread resolved purely via the GitHub UI's own resolve-conversation button (no reply posted) looks identical to a never-touched one through this API. If the user says a thread is resolved, trust that over the absence of a reply.

To find only what's new since a previous fetch, diff the comment `id` sets between two fetches rather than re-triaging every thread from scratch each time.

## Verifying a Claim About Generated Code

A finding that claims a specific SQL/code expansion result (an alias collision, a macro substitution, an interpolation outcome) can't be verified by checking the caller's own internal consistency alone - the caller can be perfectly self-consistent and still collide with something the callee does internally that isn't visible at the call site. Open and read the callee's actual definition before accepting or rejecting the claim, and if it's a runtime-behavior claim (not just syntax), run a minimal repro to confirm rather than reasoning about it in the abstract. A real case: a finding claimed two same-named aliases collided across a caller/helper boundary; checking only that the caller used its alias consistently looked like it disproved the finding, but the helper had its own same-named internal alias that was never inspected - the finding was correct.

## Verifying a Finding Isn't Stale, Already Fixed, or a False Positive

A finding (from CodeRabbit or any automated reviewer) is a claim about the code as of whatever commit it was computed against - not necessarily the one currently checked out, and not necessarily correct even when the reviewer says it rechecked.

1. **Read the file at the line the finding cites, right now.** Not from memory of an earlier round, not from the finding's own quoted snippet (which can itself be stale). A finding worded "the current code does X" is still just a claim to verify.
2. **If a finding claims a test is too weak to catch a real bug** (a substring check a comment could satisfy, a mock that discards an argument it claims to pass through), prove it the way the reviewer would have to: make the described-as-undetectable change for real (revert the fix, comment out the real call, hardcode the ignored argument), rerun the test, and check which way it goes. If the test stays green despite the injected bug, the finding is confirmed - the test really is too weak and needs strengthening. If the test goes red, the finding is refuted - restore the real version and move on without "fixing" a test that was already sufficient. A real case: a finding claimed a session-fixation test could be fooled by commenting out `session_regenerate_id(true)`; doing exactly that and rerunning showed the test correctly failing (going red) - the finding was wrong.
3. **A reviewer's "I rechecked and it still applies" is a repeated claim, not new evidence.** Re-verify against current code every time, especially on a second or third round of the same thread - don't let persistence substitute for a fresh check.
4. **A finding from an earlier round is routinely already fixed by a later one**, especially across several commits in one session - check whether the exact mechanism it describes still exists before spending effort on it again.

## Comment Classification

For each comment, determine:

| Type | Action |
|------|--------|
| Request for code change | Make the change, validate it, then reply with the short commit hash |
| Question about code | Reply with a concise answer (no restatement of the question) |
| Suggestion / feedback | Decide if it is actionable. If yes, act and reply. If not, do not reply. |
| General / praise | Do not reply. |

## Acting on Comments — Step by Step

1. **Identify all actionable comments** before touching any file - inline review comments (see the Fetching recipe above), but also general PR-conversation comments and review-summary comments if the user's request could include either; don't assume the inline-comments fetch alone is a complete picture.
2. **Load relevant skills** to understand conventions that apply.
3. **Prepare a plan** — list each file and the exact change required. If a comment calls for new logic (a new check, helper, or condition), search for an existing equivalent first - the whole file being edited, not just the section in question, plus sibling pages/the Python backend - and extract/reuse it rather than planning a parallel implementation (see `code-standards`' DRY Principle section, or CLAUDE.md's "Search before you build" bullet on Claude Code).
4. **Make changes one comment at a time** — keep commits focused. For a comment claiming a bug: write the test that should catch it first, run it against the current (unfixed) code, and confirm it fails for the right reason before writing the fix - see `prd-writing`'s test-first step for why (a test that never failed red can't be trusted to have caught anything).
5. **Rerun tests after each change** (`testing-workflow` skill) - confirm the new/updated test now passes, not just that nothing else broke.
6. **Reply** only after the commit is pushed (via `report_progress` on Copilot). Include the short SHA.

## Reply Guidelines

- Be concise. Do not summarize or restate the original comment.
- State what was done and (optionally) why.
- Include the short commit hash when relevant.
- Do not thank or compliment the reviewer.

## What to Check After Every Batch of Changes

- **MAC literals lowercase** — grep for uppercase hex in every changed test file: `grep -Pn '[0-9A-F]{2}:[0-9A-F]' test/` must be empty.
- **No local DB helpers** — no `DummyDB`, `make_db`, or inline DDL defined outside `test/db_test_helpers.py`.
- No inline imports — all imports at the top of the file.
- Tests live under a subdirectory of `test/` matching the source path, not in `test/` root.
- **New user-facing JS/PHP strings go through `getString()`/`lang()` + `en_us.json`, not a literal** — grep the diff for a new hardcoded string passed to anything the user actually reads (`.text(...)`, `.html(...)` with plain text, an `echo`/`alert()` of a literal) that isn't `console.*`. The one exception: a string on a code path that can run before the app's string cache is guaranteed loaded (e.g. an early bootstrap-failure message) may stay a plain-English literal, since `getString()` can return `undefined` there instead of the real text - still flag it if there's no comment explaining why it's a deliberate fallback, not an oversight. See `ux-design-patterns`' "Every user-facing string goes through translation" section — a real PR shipped six new hardcoded error strings this way, uncaught.
- **No ad-hoc regex for a commonly-validated shape** (MAC, IP, email, etc.) — grep for an existing pattern for that shape before accepting a new or changed regex literal; a parallel copy is easy to get subtly wrong (e.g. a MAC regex missing the separator-consistency check another copy already had) without looking different enough to catch by eye. See `code-standards`' DRY Principle section.
- Secret scan (`runtime-tools-secret_scanning` on Copilot/Gemini) before committing.

## Stacked / Base-Branch Issues

When a PR targets a non-default branch (e.g. `next_release`):
- Do **not** retarget the branch yourself; note it in a reply so the author can do it from the GitHub UI.
- Check CI failures on the **base branch** first before checking your branch.

---
name: skills-overview
description: Index of all available skills across GitHub Copilot (.github/skills/), Gemini CLI (.gemini/skills/), and Claude Code (.claude/skills/). Load this to find the right skill for a task, or to locate the counterpart skill in another assistant's tree.
---

# Skills Index — Cross-Reference

Three AI assistants are configured for this project, each with their own skill directory:

- **GitHub Copilot** → `.github/skills/`
- **Gemini CLI** → `.gemini/skills/`
- **Claude Code** → `.claude/skills/` (mirrors most, not all, of the shared skills below — see the table's Claude Skill column for which)

Skills with the same purpose exist in more than one, sometimes under different names and with different depth. This index maps them so you can find the richer version when needed. A CI check (`scripts/check_skill_pairs.py`, run as `check-skill-pairs` in `.github/workflows/code-checks.yml`) flags PRs that touch some but not all files in a mirrored group - non-blocking, since some divergence is intentional.

---

## Shared Skills (exist in more than one tree)

| Topic | Copilot Skill | Gemini Skill | Claude Skill | Notes |
|-------|--------------|--------------|--------------|-------|
| Testing | `testing-workflow` | `testing-workflow` | `testing-workflow` | All three cover the full-suite-by-default rule, PYTHONPATH, auth/token retrieval, and the `sys.modules` stubbing pitfall |
| Settings & config | `settings-management` | `settings-management` | `settings-management` | All three identical (same name, same body). Covers the full setting-authoring lifecycle plus `get_setting_value_fresh()`/`get_setting_values_fresh()` (`server/helper.py`) - when `use_cache=False` alone isn't fresh enough, the TOCTOU gap of reading several related settings independently, the `fallback_to_cache=False` option for security-critical comparisons, and the `APP_CONF_OVERRIDE`-vs-`CORS_ORIGINS`-env-var precedence a direct `app.conf` read can silently miss (the env var is checked separately by `cors_utils.py`, not by the fresh-read helpers themselves). |
| Authentication | `authentication` | `authentication` | `authentication` | All three identical. API tokens (`API_TOKEN`) and 401/403 debugging for the Bearer path; the session-cookie path (`/api/auth/login`/`server/auth/session.py`), including that a session is bound to the SETPWD_enable_password/LDAP_enabled policy in effect at issuance - toggling either invalidates a session issued under the old policy almost immediately (reported as a routine expiry, not tampering), with two documented edge cases (a pre-existing session with no fingerprint; a policy changed back to its original combination before the session expires). |
| Security review | `security-review` | `security-review` | `security-review` | All three identical. Adversarial-review brief for auth/session/CORS/settings-gating changes: 9 concrete bug classes mined from real findings in this codebase (TOCTOU on combined settings, `use_cache=False` not being fresh, override/env-var precedence dropped by a naive direct read, untyped raw override values, sessions not bound to their issuing policy, asymmetric checks between sibling endpoints, one credential reachable through another's trusted surface, shared-bucket rate limiting, comment-satisfiable tests), plus a live-verification/CONFIRMED-vs-SUSPECTED discipline. |
| MCP activation | `mcp-activation` | `mcp-activation` | — | Copilot version covers VS Code window reload; Gemini version covers Gemini CLI session restart |
| Project navigation | `project-navigation` | `project-navigation` | — | Copilot version has full path tables and env vars; Gemini version is a brief reference |
| Plugin dev | `plugin-run-development` | `plugin-development` | `plugin-development` | All three cover data contract, phases, formats, the `RUN_TIMEOUT` kill-timer gotcha (`timeoutMultiplier`/`per_item_timeout()`), and a pre-PR pointer to the Conventions Checklist in `docs/PLUGINS_DEV.md` |
| Plugin README docs | `plugin-readme` | `plugin-readme` | `plugin-readme` | All three cover README structure, the "don't re-document settings" rule, the `docs.netalertx.com` cross-linking convention, and common defects (template leftovers, copy-paste errors) found during a full-repo audit |
| Devcontainer | `devcontainer-services` + `devcontainer-setup` + `devcontainer-configs` | `devcontainer-management` | — | Copilot splits into 3 focused skills; Gemini combines into one (uses `docker exec`). `devcontainer-configs` also covers Dockerfile generation (root `Dockerfile` → `generate-dockerfile.sh` → `.devcontainer/Dockerfile`, source files not present at build time) - mined from real review comments on PR #1184/#1230. |
| Install scripts | `install-scripts` | `install-scripts` | `install-scripts` | `install/*` conventions mined from real review comments (#1214/#1230/#1235): uninstall must only remove NetAlertX's own files, never system packages; `check-*.sh` scripts intentionally differ on fail-fast vs. warning-only; `/back` is legacy, not the active code path. |
| PR review | `pr-analysis` | `pr-analysis` | `pr-analysis` | How to classify and respond to PR comments; pre-flight skill loading checklist; the standing rule that a repeated review comment becomes a skill update (sourced from jokob's own real PR comments, #1739/#1744); a readability-over-cleverness code-style note from the same source. |
| Logging | `logging-standards` | `logging-standards` | — | `mylog` levels, message format, what not to log |
| Scan pipeline internals | `scan-pipeline` | `scan-pipeline` | `scan-pipeline` | `process_scan()` call order and why it's load-bearing, `CurrentScan`/`Events`/`Sessions`/`DevicesView` relationships, how a session actually closes (no `close_session()` exists), and the `FIELD_SPECS` field-write authority mechanism. Complements `database-patterns` (Devices write-path/`*Source` attribution) rather than duplicating it. |
| Plugin event reconciliation | `plugin-reconciliation` | `plugin-reconciliation` | `plugin-reconciliation` | The step upstream of `CurrentScan`: `process_plugin_events()`/`execute_plugin()` (`server/plugin.py`). `idsHash`/`watchedHash`, the status state machine, identity-collision resolution (`resolve_duplicate_identities()` - local-vs-sync precedence, same-node SYNC backlog duplicates, two-different-nodes duplicates), and how SYNC's incrementing backlog filenames interact with it. Complements `scan-pipeline` (what happens after a row reaches `CurrentScan`) rather than duplicating it. |
| Database patterns | `database-patterns` | `database-patterns` | `database-patterns` | Devices table write-path inventory, the `FIELD_SOURCE_MAP`/`*Source` attribution system in `server/db/authoritative_handler.py`, SQLite trigger vs. Python-hook tradeoffs, and event-sourced vs. snapshot audit logging. |
| PRD writing | `prd-writing` | `prd-writing` | `prd-writing` | Methodology for writing a design doc: challenge the idea, verify every claim against actual code, trace every downstream consumer of a new mechanism, evaluate performance impact against the real schema/indexes, record rejected alternatives and open-issue decisions explicitly, final-check pass before done. |
| UX/frontend design | `ux-design-patterns` | `ux-design-patterns` | `ux-design-patterns` | Don't invent new UX behavior/visual patterns unless a PRD calls for it - search `front/` for an existing pattern first and reuse it. Priority order for design tradeoffs when several options are reasonable: existing behavior > intuitiveness > information density > usability > utility > uniqueness > industry practices > generic UI. |
| Skill hygiene | `skill-hygiene` | `skill-hygiene` | `skill-hygiene` | Read before writing/editing any SKILL.md, or any research/audit doc in `.gemini/internal-docs/research/`. Two standing rules: state current behavior only (no "Correction:", no "as of <date>", no "caught in review" narration - that trail belongs in PRDs), and prefer plain, short wording. Includes the grep sweep to run before calling a doc clean. |
| Plugin review | `plugin-review` | `plugin-review` | `plugin-review` | Reviewer-facing complement to Plugin dev above: no raw SQL in a plugin script - use an existing/new `server/models/*.py` method, not GraphQL (which no plugin reaches). Named exception list for 5 pre-existing core/infra plugins with legitimate direct DB access, a collation-checking step, and a worked example from a real PR (#1788, DOCKERDISC). |
| Phased migration methodology | `phased-migration` | `phased-migration` | `phased-migration` | Read before running any multi-step, multi-unit migration (frontend rewrite, multi-stage dependency upgrade, schema migration). Status-tracker/per-unit-doc/parity-matrix structure, and a Plan/independent-Review/Acceptance three-document gate where the reviewer is never the implementer. |
| DRY review | `dry-review` | `dry-review` | `dry-review` | Read when deciding whether to extract a shared value/module, or running a dedicated DRY pass. Once one field of a shared concept (e.g. a status's color) is confirmed duplicated, audit every other field of that concept (icon, name, label key) in the same pass rather than one at a time. When not to extract: single-consumer values, and translated text that only coincidentally matches in one locale (check other locale files before merging two label keys). Keeping a shared+bespoke mixed list readable without forcing a second parallel object that breaks load-bearing order. |

---

## Copilot-Only Skills

No Gemini equivalent yet:

| Skill | Purpose |
|-------|---------|
| `api-development` | Creating REST API endpoints |
| `code-standards` | Coding conventions and style rules |
| `database-reset` | Wipe and regenerate the database and config |
| `docker-build` | Build Docker images for testing or production |
| `docker-prune` | Clean unused Docker resources (destructive — requires confirmation) |
| `sample-data` | Load synthetic device data into the devcontainer |

---

## Gemini-Only Skills

No Copilot equivalent yet:

| Skill | Purpose |
|-------|---------|
| `initiative-start` | Research methodology and structured approach for new tasks |

---

## Adding a New Skill

When adding a skill, create it in **both** directories to keep both AI systems current:

- `.github/skills/<name>/SKILL.md` — add an entry to the skills table in `.github/copilot-instructions.md`
- `.gemini/skills/<name>/SKILL.md` — auto-discovered by Gemini CLI via YAML frontmatter

Keep the body content identical between both files. Only the frontmatter `name`/`description` may differ slightly to match each system's discovery heuristics.

If the skill is high-value enough to also mirror to Claude Code, add `.claude/skills/<name>/SKILL.md` too, and add the group to `GROUPS` in `scripts/check_skill_pairs.py` so drift gets flagged. Claude Code has no `activate_skill()`/`testFailure`/`runTests`/`report_progress` equivalents - adapt any such tool references to plain `Bash` commands instead of copying them verbatim.

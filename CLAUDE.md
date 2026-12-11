# Slopworks agent router

This file only routes. Rules live in code: each line names the check that enforces it, and that check's error message is the rule. Do not restate code here, and do not invent team rules.

## Before you push

- `./scripts/preflight.sh` runs what CI runs (`check.py repo`, the unittest suite, `build.py --check`). Fix every failure; its output is the rulebook.
- Goldens: `tests/goldens/` (`tests/golden.py`). Read the unified diff, then `UPDATE=1 python3 -m unittest <test>` only if the change is intended. Never `UPDATE=1` unread, never in CI, never golden an invariant test (budget, contrast, reduced motion, wiring, tab-bar clearance).

## Team and PRs

- Branch with `python3 scripts/bot.py branch <slug>` (`bot/<data|design|feature|ops>-<slug>`, `check_kind`); ship and merge only through `scripts/bot.py pr` / `resume`, and read its refusal. Required reviewers, Maker names (`ALIASES`), Atlas blast notes: `check.py` `review_gate`, `blast_radius_errors`; `bot.py` `plan_signoffs`.
- Maker is a real role from [`bots/`](bots/); rules every role shares: [`docs/team-rules.md`](docs/team-rules.md).
- Body per the [PR template](.github/pull_request_template.md): `Maker:`, What, Why, Checks, **You see**, **Verify live**, **Weight** (`body_line_errors`).
- Visible change: whole-team screenshot verdicts that answer where users click, what they see, where they go, plus In view (`screenshot_team_review_errors`, `click_answer_errors`). Tap cues on everything tappable and 44px targets: [`bots/polish.md`](bots/polish.md).
- Daily PR cap: `scripts/tempo.py` (`data/tempo.json`); never copy the number. Scoped CEO overrides are add-only in `data/ceo_overrides.json`.

## Empirical proof

A speed, perf or "fixed it" claim needs repeated-run numbers against a same-method baseline, with the spread (`perf_proof_errors`).

## CEO decisions and labels

- Only the Executive Assistant ([`bots/assistant.md`](bots/assistant.md)) applies the `ceo-approved` label, and only after Ryno’s explicit yes for that PR, quoted word for word with its ET time on the PR and logged in `data/ceo_decisions.json` (`ceo_label_errors`). Claude never adds `ceo-approved` or `needs-ceo`; a general chat instruction is not that yes.
- Removing or loosening any check, workflow permission, allowlist entry, CODEOWNERS line, word limit or test assertion needs Ryno’s yes (`loosening`, guardrail-gate). Additive tightening is fine. Never weaken a test to make preflight green.
- Ryno’s verbatim words stay off the site, only on PRs and in records (`scripts/ceo_quotes.py`).
- CEO direction: [`plans/direction.md`](plans/direction.md), the one plan file. Why the site exists: [`docs/vision.md`](docs/vision.md).

## Where the rest lives

- Site limits are code: 100 KB page budget, lean tree, personal-data patterns (`check.py`, `scripts/patterns.json`), no `<script>` (`tests/test_invariants.py`). Hosting limits: [`docs/constraints.md`](docs/constraints.md). Live site https://slopryno.com/ (keep `site/CNAME`, relative links, `BASE` helpers).
- Words and look: [`docs/voice.md`](docs/voice.md), [`docs/style-guide.md`](docs/style-guide.md), [`docs/brand.md`](docs/brand.md).
- Hires: [`docs/onboarding.md`](docs/onboarding.md), [`docs/offboarding.md`](docs/offboarding.md). Box runs: [`docs/worker.md`](docs/worker.md). Follow page: [`docs/follow.md`](docs/follow.md).
- Plans, archives and per-PR summaries don't go in git (`plan_path_errors`, `agent_text_errors`): plan in the PR body, park open work in `data/ideas.json` or the ship queue. Local notes: `CLAUDE.local.md` (gitignored).

## What not to do

- No posting to X from repo automation.
- No `.env`, tokens, private keys or personal data (`secret_hits`).
- No `Co-authored-by:` trailers (`.claude/settings.json`, `coauthor_*` in `check.py` and `bot.py`). Rebuild a branch instead of amending history on main.

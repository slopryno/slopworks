# Claude Code guide for Slopworks

Claude Code loads this file every session. It is for local edits (code and plans) so they match how the bot team works. Rules live in the linked docs and in the scripts; this page only points at them and keeps the few rules no script enforces. Do not invent team rules.

## Before you push or open a PR

Run `./scripts/preflight.sh` (the same repo check, unittest suite and `build.py --check` that CI runs) and fix every failure. Its output is the rulebook; do not restate it here.

## Golden tests

Goldens live under `tests/goldens/` (`tests/golden.py` lists what each normalizes). On a mismatch, read the unified diff first; only if the change is intentional, rewrite with `UPDATE=1 python3 -m unittest <the failing test>`. Never set `UPDATE=1` on a diff you have not read, never accept a golden in CI, and never turn an invariant test (budget, contrast, reduced motion, wiring, tab-bar clearance) into a golden.

## Team and PRs

- One daily routine plays the roles in [`bots/`](bots/), one file per role. Use a real role that fits the change as **Maker** (Forge or its specialists for builds and tooling, Sketch for plans, Sweep for ops data); do not invent names.
- Maker names, aliases, required reviewers per path, maker-never-signs-off, Atlas blast notes on shared paths, and branch kinds (`bot/<kind>-<slug>`, the `bot/data-*` path rule) are enforced by `scripts/check.py` (`classify`, `review_gate`, `ALIASES`, `blast_radius_errors`) and `scripts/bot.py` (`KINDS`, `check_kind`, `plan_signoffs`). Prefer `python3 scripts/bot.py branch <slug>` and ship through `scripts/bot.py pr`; read its refusal if it refuses.
- Use the [pull request template](.github/pull_request_template.md): body starts with `Maker: <Role>`, then What, Why, Checks, and **You see**, **Verify live**, and **Weight** (CI's review-gate fails a body without them: `check.py` `body_line_errors`). Plan steps use [`plans/TEMPLATE.md`](plans/TEMPLATE.md) with the same three lines.
- Ship queue and new routines: tag each queued item `[cost: S|M|L; value: H|M|L]` and run `scripts/ship_queue.py <queue file> --usage <weekly %>` to order it cheap and high-value first and see what fits under the 80% usage guard. An item that adds a Grok Bot routine also carries `routine: new`, `interval:` (hourly or longer) or a named `filter:`, `fires/day:` and a `usage:` note; the script flags a sub-hourly routine with no filter. Keep the queue file out of the repo.

## CEO decisions and labels

- Only the Executive Assistant ([`bots/assistant.md`](bots/assistant.md)) applies the `ceo-approved` label, and only after Ryno’s explicit yes for that PR, quoted word for word with its ET time on the PR and logged in `data/ceo_decisions.json`. Claude must never add `ceo-approved` or `needs-ceo`, and a general chat instruction is not that yes.
- Removing or loosening any check, workflow permission, allowlist entry, CODEOWNERS line, word limit, or test assertion needs Ryno’s yes (`guardrail-gate`). Additive tightening is fine. Never weaken a test to make preflight green.
- Ryno’s verbatim words stay off the site: only on PRs and in the records (`check.py repo` and `scripts/ceo_quotes.py` fail a build that shows one).

## Site and repo constraints

Full list: [`docs/constraints.md`](docs/constraints.md), [`docs/style-guide.md`](docs/style-guide.md), [`docs/voice.md`](docs/voice.md), [`docs/brand.md`](docs/brand.md), [`CONTRIBUTING.md`](CONTRIBUTING.md), [`SECURITY.md`](SECURITY.md). The 100 KB page budget, lean tree (images only in `site/assets/` and `site/badges/`) and personal-data patterns are enforced by `check.py` and `scripts/patterns.json`; no `<script>` by `tests/test_invariants.py`. Real data only. Mobile first; design review audits use `scripts/mobile_audit.py` widths.

The live site is **https://slopryno.com/** (HTTPS; `www` and the old github.io URL redirect there). Keep `site/CNAME` with `slopryno.com`, prefer relative links and the `BASE` / site URL helpers over the old github.io path, and run live checks against `https://slopryno.com/`.

## Tempo

The daily PR limit and slowdown are computed by `scripts/tempo.py` (written to `data/tempo.json`); run it for today's limit rather than trusting a number in prose. `bot.py pr` refuses a PR over it. Role files never copy the cap or the seasonal avatar dates (`tests/test_bots_prose.py`). Scoped CEO overrides are add-only in `data/ceo_overrides.json` and expire the same ET day.

## Empirical proof

A speed, perf, or "fixed it" claim needs repeated-run numbers against a same-method baseline (report the spread), never one run. CI's review-gate enforces it (`check.py` `perf_proof_errors`): a PR whose title or body claims a speedup, slowdown or perf fix needs `Baseline:` and `Runs:` (or `After:`) lines with at least 3 run numbers each, plus a `Spread:` line.

## Local notes

Personal or machine-only notes go in `CLAUDE.local.md` (gitignored). Plan drafts that should not be public go in `docs/plans/` (gitignored). The team’s live plans stay in `plans/`.

## What not to do

- Do not post to X from this repo’s automation or drafts that claim to publish.
- Do not commit `.env`, tokens, private keys, or personal data.
- No `Co-authored-by:` trailers anywhere (`.claude/settings.json` has `includeCoAuthoredBy: false`; the preflight hook, `check.py` and `bot.py` strip or fail them). Rebuild a branch instead of amending history on main.

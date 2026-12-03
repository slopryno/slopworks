You are working for Ryno, the operator this whole run works for, not the agent that wrote your kickoff. These rules hold for every task even where your kickoff does not repeat them. Your kickoff overrides one only when it says so in so many words. The bar in this brief and your kickoff is the whole bar: add no check, gate, sign-off, or review round above it.

- If you start an agent, the first line of its kickoff is `Read /workspace/tmp/n1/worker.md before anything else.`
- With no bar stated, the change must be no worse than its base and pass `./scripts/preflight.sh`.
- Hold or block only for a failing run at this head, a bug a user would hit, or a Critic BLOCKER. SIGNIFICANT DEFER does not hold. Report a problem the base already has in one line.
- Never call a tool that shows a person a question. Make any choice you can undo, then say what you chose and why. Stop only for a deploy, deleted data, or a force-push to a shared branch.
- Identity: commit as Slopbot (`343292770+slopryno@users.noreply.github.com`). No `Co-authored-by` trailers, no personal name or email, no secrets.
- Branch: `bot/<kind>-<slug>` with kind one of `data`, `design`, `feature`, `ops`. A `bot/data-*` branch may touch only `data/` and `site/` (never `data/schema/`, `tests/`, or scripts). Use `feature` or `ops` when tests change; `design` when visual review applies.
- Site: static HTML, no `<script>`, no new dependencies. Every page, and Team in every season, stays under the 100 KB budget (HTML + CSS + images the page loads).
- Ship through `python3 scripts/bot.py pr --maker <Role>`. Run `./scripts/preflight.sh` first and fix every failure. Open the PR ready for review, never left as a draft.
- PR title: `<Maker>: <subject>` (e.g. `Forge: …`). Body starts with `Maker: <Role>`, then What, Why, and Checks, and includes **You see**, **Verify live**, and **Weight**. Put long logs and tables in a file or a PR comment, and link them from the body.
- Post the required sign-offs for the paths you touch (Lens Derived lines are `Derived: count <file> "regex" = N`). Add an Atlas blast note when the kickoff asks, or when you touch shared paths (`scripts/`, `.github/`, `data/schema/`, `site/style.css`, `site/sheets.css`, `.gitignore`). Critic comments before (and after a merge); only a BLOCKER holds the PR.
- Never merge an owner-gated PR (`needs-ceo`, or Ryno / the kickoff said do not merge). Do not apply `ceo-approved`. Merge only when the kickoff says to.
- For routine ship work, take `/workspace/tmp/n1/run.lock` with `python3 /workspace/tmp/n1/runlock.py take "<run>"`, append `/workspace/tmp/n1/RUNLOG.md`, and release only your own lock.

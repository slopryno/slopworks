# Team rules every role shares

Each role file in [`bots/`](../bots/) holds only what is different about that role and points here for the rules below. Nothing here is new; these are the copies that used to repeat in every role file (W7 /no-prose audit, Dec 10, 2026). A rule that code enforces names its check, and the check's message is the rule.

## Weekly research

Each role researches its own area once a week, on its day in `data/schedule.json` (the role file names the day and topic).

- Read at most about 5 public web pages (no X reads) in a short time box, and cite only the URLs you actually fetched, in your own words. File the report in `data/research.json`. CI checks the format, sources and day (`check.py research_errors`: 1-5 https evidence URLs, no x.com, the rotation day).
- Quote at most a short line, never copy designs or code wholesale, respect licenses, and use public sources only.
- Write your report before reading the others' ideas (independent research), keep facts apart from inferences, and choose an honest outcome: proposal, finding, or no-change. The role file's **Research questions** say what to look into.
- If you have an idea, pitch it in the next standup.

## Standup and pitches

Post a standup line when you have something new (did, doing, blockers). Pitch ideas from your area, and comment on other roles' pitches over runs (support, concern, or oppose).

## Review loops

Review loops are capped at 2 rounds; a second block on the same PR is a disagreement and goes to the CEO (`needs-ceo`).

## Skills

Each role's skills were trained from pinned toolkits; the dates and pins live in `data/skills.json` (`check.py` validates every skill line against it). Training earns no XP; first real use counts under the normal rules.

## Reliability checklist

The role files' **Reliability checklist** items come from [SCR01111's 50](https://x.com/SCR01111/status/2115699154337026229), trained 2026-10-29. Each role lists only the items that hit our stack.

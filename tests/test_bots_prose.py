"""Trial's drift test (W7 /no-prose audit, 2026-12-10): bots/*.md must not hard-code a number that code owns.
Seasonal avatar dates live in data/calendar.json and scripts/avatars.py SEASONS; the daily PR cap lives in
scripts/tempo.py (data/tempo.json). A role file points at those instead of copying them, so a cap or window
change can't leave a role file wrong. Offline."""
import datetime, re, sys, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import avatars  # noqa: E402

MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_MON = r"(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
# "Oct 1-31", "Nov 14-Dec 31", "Jan 1"; not a timestamp ("Nov 14 11:49 PM ET", "Dec 3, 2026").
DATE = re.compile(rf"\b{_MON}\.?\s+(\d{{1,2}})(?:\s*[-\u2013]\s*(?:{_MON}\.?\s+)?(\d{{1,2}}))?\b(?!,?\s*\d{{4}}|\s+\d{{1,2}}:\d{{2}})")
SEASON_WORDS = re.compile(r"avatar|season|halloween|winter|holiday|swap", re.I)
CAP = re.compile(r"\b\d+\s+(?:merged\s+)?PRs?\s+(?:a|per|each)\s+day\b|\b\d+\s*/\s*day\b", re.I)

# Drift the W7 audit found, fixed by the bots/ cleanup PR (CODEOWNERS). Delete an entry when its line is fixed;
# test_known_drift_is_still_there fails once an entry is stale, so this list can only shrink.
KNOWN_DRIFT = {
    ("bots/sweep.md", "3 merged PRs a day"), ("bots/sweep.md", "3/day"),
    ("bots/sweep.md", "Oct 1-31"), ("bots/sweep.md", "Nov 14-Dec 31"), ("bots/sweep.md", "Oct 1"),
    ("bots/sweep.md", "Nov 1"), ("bots/sweep.md", "Nov 14"), ("bots/sweep.md", "Jan 1"),
    ("bots/polish.md", "Oct 1-31"), ("bots/polish.md", "Nov 14-Dec 31"),
}


def _md(mon):
    return MONTHS.index(mon[:3].title()) + 1


def season_days():
    """Every first day, last day and switch-back day of each avatar season."""
    days = set()
    for a, b in avatars.SEASONS.values():
        after = datetime.date(2001, *b) + datetime.timedelta(days=1)
        days |= {a, b, (after.month, after.day)}
    return days


def drift_hits(name, text):
    hits, owned = [], season_days()
    for line in text.splitlines():
        hits += [(name, m.group(0)) for m in CAP.finditer(line)]
        if not SEASON_WORDS.search(line):
            continue
        for m in DATE.finditer(line):
            ends = {(_md(m.group(1)), int(m.group(2)))}
            if m.group(4):
                ends.add((_md(m.group(3) or m.group(1)), int(m.group(4))))
            if ends & owned:
                hits.append((name, m.group(0)))
    return hits


def all_hits():
    out = []
    for f in sorted((ROOT / "bots").glob("*.md")):
        out += drift_hits(f"bots/{f.name}", f.read_text())
    return out


class Detector(unittest.TestCase):
    def test_seeded_cap_and_season_dates_flagged(self):
        line = "Tempo is 3 merged PRs a day (5/day on weekends); the winter avatar set runs Nov 14-Dec 31 and swaps on Jan 1."
        got = {h for _, h in drift_hits("x", line)}
        self.assertEqual(got, {"3 merged PRs a day", "5/day", "Nov 14-Dec 31", "Jan 1"})

    def test_timestamps_and_unowned_dates_ignored(self):
        line = "Seasonal avatars (Ryno, Nov 14 11:49 PM ET; decided Oct 1, 2026): run avatars.py; the sprint started Nov 3."
        self.assertEqual(drift_hits("x", line), [])

    def test_dates_outside_a_season_line_ignored(self):
        self.assertEqual(drift_hits("x", "The Monday release on Jan 1 is tagged weekly-YYYY-MM-DD."), [])

    def test_pointer_wording_passes(self):
        line = "Seasonal avatars: the set and its window come from data/calendar.json; tempo.py has today's PR limit."
        self.assertEqual(drift_hits("x", line), [])


class BotsProse(unittest.TestCase):
    def test_no_new_hard_coded_dates_or_caps(self):
        new = [h for h in all_hits() if h not in KNOWN_DRIFT]
        self.assertEqual(new, [], "bots/*.md hard-codes a number code owns; point at data/calendar.json "
                                  "(cal.active_set) or scripts/tempo.py instead")

    def test_known_drift_is_still_there(self):
        stale = sorted(KNOWN_DRIFT - set(all_hits()))
        self.assertEqual(stale, [], "fixed drift: delete these entries from KNOWN_DRIFT")


if __name__ == "__main__":
    unittest.main()

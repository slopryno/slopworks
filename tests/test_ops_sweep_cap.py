"""Trial's tests for two Dec 16 morning-scan gotchas (ops PR, Forge).
1. Sweep's card back hit Comms's 250-word <details> cap, so the scan had to drop Sweep's standup row. The standup list
   now keeps the newest lines that fit, oldest dropped first, and says how many it shows.
2. scripts/wins.py rewrote #175's title back to its GitHub title ("summary_large_image" breaks mid-word at 360px on
   timeline/archive/2026-10-9). A hand-kept title now survives every refresh."""
import json, re, sys, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import sheets, wins  # noqa: E402

CAP = json.loads((ROOT / "data/word_limits.json").read_text())["details_limit"]


def words(s):
    return len(re.sub(r"<[^>]+>", " ", s).split())


class StandupCap(unittest.TestCase):
    def card(self, n):
        return {"n": "Sweep", "claimed": [{"date": f"2026-{10 + i // 28:02d}-{i % 28 + 1:02d}", "role": "Sweep",
                                            "did": f"Row {i}: recorded the morning scan, standup lines and chat for the day"} for i in range(n)]}

    def test_short_list_is_unchanged(self):
        out = sheets.claimed(self.card(3))
        self.assertIn("Claimed in standups (3)", out)
        self.assertEqual(out.count("<li>"), 3)

    def test_a_new_row_never_pushes_it_over_the_cap(self):
        for n in range(1, 60):
            out = sheets.claimed(self.card(n))
            self.assertLessEqual(words(out), CAP, n)

    def test_keeps_the_newest_and_says_so(self):
        out = sheets.claimed(self.card(40))
        shown = out.count("<li>")
        self.assertLess(shown, 40)
        self.assertIn(f"newest {shown} of 40", out)
        self.assertIn("Row 39:", out)  # newest kept
        self.assertNotIn("Row 0:", out)  # oldest dropped first

    def test_uses_the_comms_limit_from_the_config(self):
        self.assertEqual(sheets.DETAILS_LIMIT, CAP)


class WinsTitle(unittest.TestCase):
    def pr(self, n, title):
        return {"number": n, "title": title, "body": "Maker: Pixel\nWhat: x", "url": f"https://github.com/slopryno/slopworks/pull/{n}",
                "mergedAt": "2026-10-30T09:55:00Z", "createdAt": "2026-10-30T09:42:00Z"}

    def test_175_keeps_the_readable_title(self):
        w = wins.wins_from([self.pr(175, "Pixel: social preview image (d2) — og.png + summary_large_image")])
        self.assertEqual(w[0]["title"], "Pixel: social preview image (d2) — og.png + large share cards")
        self.assertNotIn("summary_large_image", w[0]["title"])

    def test_committed_record_matches_the_override(self):
        rec = {w["id"]: w for w in json.loads((ROOT / "data/wins.json").read_text())}
        for wid, t in wins.TITLES.items():
            self.assertEqual(rec[wid]["title"], t, wid)

    def test_other_titles_still_come_from_github(self):
        w = wins.wins_from([self.pr(300, "Forge: something new (#300)")])
        self.assertEqual(w[0]["title"], "Forge: something new")
        self.assertEqual((w[0]["role"], w[0]["date"]), ("Forge", "2026-10-30"))

    def test_importing_runs_nothing(self):
        self.assertTrue(callable(wins.main))


if __name__ == "__main__":
    unittest.main()

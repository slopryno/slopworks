"""Implicit invariants, written down and checked (Ryno, 2026-11-28 4:35 PM ET: find the rules the code assumes, then prove
them or find counterexamples). Each test states one rule other code relies on but nothing checked across the whole repo.
Rules already enforced elsewhere are listed at the bottom so this file is the one index."""
import collections, datetime as dt, json, re, sys, unittest
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import check  # noqa: E402

SITE = ROOT / "site"
load = lambda n: json.loads((ROOT / f"data/{n}.json").read_text())
PAGES = sorted(SITE.rglob("*.html"))
SCHEMES = re.compile(r"^(https?:|mailto:|data:|webcal:|//)")


def target(page, href):
    p = page.parent / href.split("#")[0].split("?")[0]
    return p / "index.html" if href.split("#")[0].endswith("/") or p.is_dir() else p


class SiteInvariants(unittest.TestCase):
    def test_every_internal_link_and_image_resolves(self):
        """Pages link to each other by relative path; a renamed or rolled-over page must not leave a dead link anywhere."""
        dead = []
        for page in PAGES:
            doc = page.read_text()
            ids = set(re.findall(r'\sid="([^"]+)"', doc))
            for href in re.findall(r'(?:href|src)="([^"#?][^"]*)"', doc):
                if not SCHEMES.match(href) and not target(page, href).exists():
                    dead.append((str(page.relative_to(SITE)), href))
            dead += [(str(page.relative_to(SITE)), f"#{f}") for f in re.findall(r'href="#([^"]+)"', doc) if f not in ids]
        self.assertEqual(dead, [])

    def test_ids_are_unique_on_every_page(self):
        """Anchors (#aar-..., #c123) and label/for pairs assume one element per id."""
        for page in PAGES:
            dup = [k for k, v in collections.Counter(re.findall(r'\sid="([^"]+)"', page.read_text())).items() if v > 1]
            self.assertEqual(dup, [], page)

    def test_no_script_on_any_page(self):
        """The site is static: no <script> on any page, not just the ones a test opens."""
        self.assertEqual([str(p) for p in PAGES if "<script" in p.read_text().lower()], [])

    def test_the_link_check_fires(self):
        page = SITE / "index.html"
        self.assertFalse(target(page, "no-such-page/").exists())
        self.assertTrue(target(page, "team/").exists())


class RecordInvariants(unittest.TestCase):
    def setUp(self):
        self.wins = load("wins")
        self.merged = {int(w["id"][2:]) for w in self.wins}

    def test_each_win_is_its_own_pr_and_opened_before_it_merged(self):
        ids = [w["id"] for w in self.wins]
        self.assertEqual(len(ids), len(set(ids)))
        for w in self.wins:
            self.assertTrue(w["pr"].endswith(f"/pull/{w['id'][2:]}"), w["id"])
            self.assertLessEqual(dt.datetime.fromisoformat(w["opened"]), dt.datetime.fromisoformat(w["merged"]), w["id"])

    def test_aar_change_and_fix_prs_merged(self):
        """An AAR's change_pr and fix_pr are the PRs that shipped the rule, so they must be merged."""
        for a in load("aars"):
            self.assertIn(a["change_pr"], self.merged, a["id"])
            if a.get("fix_pr"):
                self.assertIn(a["fix_pr"], self.merged, a["id"])

    def test_aar_xp_is_paid_exactly_when_the_review_closes(self):
        """XP for writing and fixing an AAR is paid at close: every closed AAR has both entries, and no open one has either."""
        xp = {x["id"] for x in load("xp_ledger")}
        for a in load("aars"):
            has = {k for k in ("aar_written", "aar_fix") if f"{k}-{a['id']}" in xp}
            self.assertEqual(has, {"aar_written", "aar_fix"} if a["status"] == "closed" else set(), a["id"])

    def test_xp_evidence_prs_are_merged(self):
        """XP never comes from simulated work: every PR an XP entry cites is a real merged PR."""
        for x in load("xp_ledger"):
            m = re.search(r"github\.com/slopryno/slopworks/pull/(\d+)$", x["evidence"])
            if m and x["status"] == "approved":
                self.assertIn(int(m.group(1)), self.merged, x["id"])

    def test_every_record_date_is_a_real_day_not_in_the_future(self):
        """Dates are compared as strings everywhere (closed < date, roadmap overdue). That only works for real YYYY-MM-DD days."""
        today = dt.datetime.now(ZoneInfo("America/New_York")).date()
        bad = []

        def walk(v, where):
            if isinstance(v, dict):
                for k, x in v.items():
                    if k in ("date", "closed", "decided") and isinstance(x, str):
                        try:
                            d = dt.date.fromisoformat(x)
                        except ValueError:
                            bad.append((where, k, x))
                            continue
                        if d > today + dt.timedelta(days=1) and where not in FUTURE_OK:
                            bad.append((where, k, x))
                    walk(x, where)
            elif isinstance(v, list):
                for x in v:
                    walk(x, where)
        for f in sorted((ROOT / "data").glob("*.json")):
            walk(json.loads(f.read_text()), f.name)
        self.assertEqual(bad, [])


FUTURE_OK = {"calendar.json", "schedule.json", "goals.json", "roadmap.json", "objectives.json", "tempo_windows.json", "challenges.json", "drills.json"}


class GateInvariants(unittest.TestCase):
    def test_every_path_needs_a_reviewer_and_shared_paths_need_atlas(self):
        """Exhaustive over the path classes classify() knows: nothing merges with zero required reviewers, and every path
        bot.py treats as shared-by-everything needs Atlas's blast note or Shield and Atlas sign-offs."""
        heads = ["", "site/", "site/assets/avatars/", "scripts/", "tests/", "data/", "data/schema/", "bots/", "plans/", "docs/", ".github/workflows/", ".github/"]
        tails = ["x.json", "x.py", "x.html", "x.css", "x.md", "x.yml", "check.py", "patterns.json", "allowed_handles.json", "README.md", "LICENSE"]
        for h in heads:
            for t in tails:
                p = h + t
                self.assertTrue(check.classify(p), p)
                if p.startswith(".github/") or p in ("scripts/check.py", "scripts/patterns.json"):
                    self.assertEqual(check.classify(p), {"Shield", "Atlas"}, p)


# Already enforced elsewhere (index): tap targets >= 44px (test_mobile.MobileAudit), page weight budget (check.run_repo,
# test_page_weight), dark/light contrast 4.5:1 (test_contrast), chat reply_to is an earlier root (check.chat_errors),
# XP from the table / no self-review / Game Master never awards (test_xp), sign-off cap and no future times (test_xp),
# tempo derived from records (test_tempo), review-gate trust and sign-offs (test_aar_regressions), lock atomicity (test_run_lock).

if __name__ == "__main__":
    unittest.main()

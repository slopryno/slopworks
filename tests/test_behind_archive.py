"""Trial's tests for the Behind the scenes archive rollover (Dec 15): behind/ keeps headroom under the page budget,
every run is on exactly one page, older runs are reachable from behind/, and run-log links follow the run."""
import json, re, sys, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import build  # noqa: E402
import check  # noqa: E402

RUNS = json.loads((ROOT / "data/runs.json").read_text())
BUDGET = json.loads((ROOT / "scripts/patterns.json").read_text())["max_page_bytes"]
HEADROOM = 20_000  # at ~1.2 KB a run, about two weeks of daily runs before the next rollover would even matter


class BehindArchive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files = build.build()
        cls.pages = {k: v for k, v in cls.files.items() if k == "behind/index.html" or k.startswith("behind/archive/")}

    def test_behind_keeps_headroom_under_the_page_budget(self):
        doc = self.pages["behind/index.html"]
        site = ROOT / "site"
        weight, _ = check.page_weight("behind/index.html", doc, check.css_weight(check.page_css("behind/index.html", doc, site), site))
        self.assertLessEqual(weight, BUDGET - HEADROOM, weight)

    def test_every_run_is_on_exactly_one_page_newest_on_behind(self):
        for r in RUNS:
            self.assertEqual(sum(f'id="run-{r["id"]}"' in v for v in self.pages.values()), 1, r["id"])
        newest = max(RUNS, key=lambda r: r["date"])
        self.assertIn(f'id="run-{newest["id"]}"', self.pages["behind/index.html"])

    def test_archive_pages_are_linked_from_behind_and_link_back(self):
        archives = [k for k in self.pages if k.startswith("behind/archive/")]
        self.assertTrue(archives, "runs.json is past the target, so older runs should roll to archive pages")
        main = self.pages["behind/index.html"]
        self.assertIn('href="#archive"', main)
        for k in archives:
            self.assertIn(f'href="archive/{k.rsplit("/", 1)[1]}"', main)
            self.assertIn('href="../">Behind the scenes (latest)</a>', self.pages[k])
            self.assertIn(k, self.files["sitemap.xml"])

    def test_run_log_links_point_at_the_page_holding_the_run(self):
        pat = re.compile(r'href="((?:\.\./)+)(behind/(?:archive/[\w-]+\.html)?)#run-([\w-]+)"')
        seen = 0
        for k, v in self.files.items():
            if not k.endswith(".html"):
                continue
            for _, target, rid in pat.findall(v):
                seen += 1
                page = target + "index.html" if target.endswith("/") else target
                self.assertIn(f'id="run-{rid}"', self.files[page], f"{k} links {target}#run-{rid}")
        self.assertGreater(seen, 0)


if __name__ == "__main__":
    unittest.main()

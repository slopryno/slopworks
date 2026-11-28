"""Every after-action review ships with a test (Ryno, 2026-11-28 4:34 PM ET: "Have the team implement it").

Each AAR in data/aars.json names, in its "regression" field, the tests that would have caught its failure, or a
recorded exemption saying why no test can. AarCoverage fails when an AAR has neither, or names a test that doesn't
exist. The property tests below are new: seeded random inputs (stdlib only), so a failure is reproducible."""
import ast, datetime as dt, json, os, random, re, sys, unittest
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import bot, check  # noqa: E402

AARS = json.loads((ROOT / "data/aars.json").read_text())
ET = ZoneInfo("America/New_York")
SEED, N = 20261128, 300
ROLES = sorted({"Lens", "Trial", "Shield", "Atlas", "Coordinator", "Polish"})
DIRS = ["data/", "data/schema/", "site/", "site/assets/avatars/", "scripts/", "tests/", "bots/", "plans/", "docs/", ".github/workflows/", ""]
ASSOC = ["OWNER", "MEMBER", "COLLABORATOR", "CONTRIBUTOR", "FIRST_TIME_CONTRIBUTOR", "NONE"]
TEST_REF = re.compile(r"^tests/(test_[a-z0-9_]+)\.py::([A-Za-z_][A-Za-z0-9_]*)\.(test_[a-z0-9_]+)$")


def rand_path(r):
    return r.choice(DIRS) + r.choice(["a", "b", "x_y", "index"]) + r.choice([".json", ".py", ".html", ".md", ".css", ".yml"])


def defined_tests(module):
    tree = ast.parse((ROOT / f"tests/{module}.py").read_text())
    return {(c.name, f.name) for c in tree.body if isinstance(c, ast.ClassDef)
            for f in c.body if isinstance(f, ast.FunctionDef)}


class AarCoverage(unittest.TestCase):
    def test_every_aar_has_a_test_or_a_recorded_exemption(self):
        for a in AARS:
            reg = a.get("regression")
            self.assertIsInstance(reg, dict, f"{a['id']}: add a regression field (tests or exempt)")
            self.assertTrue(reg.get("tests") or reg.get("exempt"), f"{a['id']}: regression needs tests or an exempt reason")
            if reg.get("exempt"):
                self.assertGreaterEqual(len(reg["exempt"]), 40, f"{a['id']}: say why no test can catch it")

    def test_every_named_test_exists(self):
        for a in AARS:
            for ref in a.get("regression", {}).get("tests", []):
                m = TEST_REF.match(ref)
                self.assertTrue(m, f"{a['id']}: {ref} must look like tests/test_x.py::Class.test_y")
                self.assertTrue((ROOT / f"tests/{m.group(1)}.py").exists(), f"{a['id']}: {ref}")
                self.assertIn((m.group(2), m.group(3)), defined_tests(m.group(1)), f"{a['id']}: {ref} is not defined")

    def test_the_coverage_check_fires(self):
        with mock.patch.object(sys.modules[__name__], "AARS", [{"id": "aar-x", "regression": {}}]):
            self.assertRaises(AssertionError, self.test_every_aar_has_a_test_or_a_recorded_exemption)
        with mock.patch.object(sys.modules[__name__], "AARS", [{"id": "aar-x", "regression": {"tests": ["tests/test_aar_regressions.py::Nope.test_no"]}}]):
            self.assertRaises(AssertionError, self.test_every_named_test_exists)


class ReviewGateProperties(unittest.TestCase):
    def comments(self, r, roles, assoc=None):
        return [{"body": f"{r.choice(['Sign-off', 'Block'])}: {x}\nok", "author_association": assoc or r.choice(ASSOC[:3])} for x in roles]

    def test_outside_comments_never_change_the_gate(self):
        """aar-2026-10-15-review-gate-trust: a comment from someone without write access can't sign off or block."""
        r = random.Random(SEED)
        for _ in range(N):
            paths = [rand_path(r) for _ in range(r.randint(1, 4))]
            body = f"Maker: {r.choice(['Forge', 'Sweep', 'Lens'])}"
            inside = self.comments(r, r.sample(ROLES, r.randint(0, len(ROLES))))
            outside = [{"body": f"{r.choice(['Sign-off', 'Block'])}: {x}", "author_association": r.choice(ASSOC[3:])}
                       for x in r.sample(ROLES + ["Critic"], r.randint(1, 4))]
            mixed = inside + outside
            r.shuffle(mixed)
            self.assertEqual(check.review_gate(paths, body, mixed), check.review_gate(paths, body, inside), (paths, outside))

    def test_exactly_the_required_roles_pass_and_any_missing_one_fails(self):
        """aar-2026-10-17-missing-signoffs: the sign-offs a PR needs come from classify(), and missing one is named."""
        r = random.Random(SEED + 1)
        for _ in range(N):
            paths = [rand_path(r) for _ in range(r.randint(1, 4))]
            need = check.required_roles(paths)
            sign = [{"body": f"Sign-off: {x}\nok", "author_association": "OWNER"} for x in sorted(need)]
            errs = check.review_gate(paths, "Maker: Forge", sign)
            self.assertFalse([e for e in errs if e.startswith("missing sign-off")], (paths, errs))
            drop = r.choice(sorted(need))
            errs = check.review_gate(paths, "Maker: Forge", [c for c in sign if not c["body"].startswith(f"Sign-off: {drop}\n")])
            self.assertIn(f"missing sign-off from {drop}", errs, paths)


class BranchProperties(unittest.TestCase):
    def test_data_branch_kind_matches_the_ci_path_rule(self):
        """aar-2026-10-17-data-branch-paths: bot.py only offers bot/data-* when CI's path rule would pass it."""
        r = random.Random(SEED + 2)
        for _ in range(N):
            paths = [rand_path(r) for _ in range(r.randint(1, 5))]
            ci_ok = all(p.startswith(("data/", "site/")) and not p.startswith("data/schema/") for p in paths)
            self.assertEqual(bot.branch_kind(paths) == "data", ci_ok, paths)
            with mock.patch.object(check, "changed", return_value=paths), mock.patch.object(check, "pr_context", return_value=("b", "h")), \
                    mock.patch.dict(os.environ, {"BRANCH": "bot/data-x", "BASE": ""}):
                self.assertEqual(check.run_paths() == [], ci_ok, paths)
            if not ci_ok:
                self.assertRaises(bot.Refused, bot.check_kind, "data", paths)


class ChatTimeProperties(unittest.TestCase):
    def test_a_chat_time_is_flagged_exactly_when_it_is_past_now_plus_grace(self):
        """aar-2026-10-17-chat-times: c79 to c82 carried times later than they were published."""
        r = random.Random(SEED + 3)
        for _ in range(N):
            now = dt.datetime(2026, r.randint(1, 12), r.randint(1, 28), r.randint(0, 23), r.randint(0, 59), tzinfo=ET)
            when = now + dt.timedelta(minutes=r.randint(-600, 600))
            c = [{"id": "c1", "date": when.strftime("%Y-%m-%d"), "time": when.strftime("%H:%M")}]
            # A wall time in the repeated fall-back hour is read as its first instance, so compare in the same way.
            seen = dt.datetime.fromisoformat(f"{c[0]['date']}T{c[0]['time']}").replace(tzinfo=ET)
            self.assertEqual(bool(check.chat_future_errors(c, now)), seen > now + dt.timedelta(minutes=10), (now, when))


class DateProperties(unittest.TestCase):
    def test_every_win_date_is_the_et_date_of_its_merge(self):
        """aar-2026-10-17-wins-utc-dates: dates were cut from the UTC timestamp. Offsets must be ET's for that instant."""
        for w in json.loads((ROOT / "data/wins.json").read_text()):
            merged = dt.datetime.fromisoformat(w["merged"])
            self.assertEqual(merged.utcoffset(), merged.astimezone(ET).utcoffset(), w["id"])
            self.assertEqual(w["date"], merged.astimezone(ET).strftime("%Y-%m-%d"), w["id"])

    def test_utc_to_et_conversion_keeps_the_et_day_around_midnight_and_dst(self):
        """The same conversion wins.py and bot.merged_now use, on random UTC instants: the ET date is never the UTC date
        when the ET clock is still on the previous day (the 15 late wins were merges after 8 PM ET)."""
        r = random.Random(SEED + 4)
        for _ in range(N):
            utc = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc) + dt.timedelta(minutes=r.randint(0, 365 * 24 * 60))
            et = dt.datetime.fromisoformat(utc.strftime("%Y-%m-%dT%H:%M:%SZ").replace("Z", "+00:00")).astimezone(ET)
            self.assertIn(et.utcoffset(), (dt.timedelta(hours=-4), dt.timedelta(hours=-5)))
            self.assertEqual(et.strftime("%Y-%m-%d") == utc.strftime("%Y-%m-%d"), utc.hour >= -et.utcoffset().total_seconds() / 3600)


class CountProperties(unittest.TestCase):
    def test_a_derived_count_matches_the_file_or_is_named(self):
        """aar-2026-10-17-signoff-count, aar-2026-10-18-signoff-doubles, aar-2026-10-18-tempo-split: counts typed from
        memory or by eye were off by one. A Derived: line re-runs the count, so any wrong number is caught."""
        r = random.Random(SEED + 5)
        files = ["data/ci.json", "data/aars.json", "data/wins.json"]
        for _ in range(60):
            f = r.choice(files)
            real = check.derived_count(f)
            claim = max(0, real + r.choice([0, 0, -1, 1, r.randint(-50, 50)]))  # DERIVED takes digits only
            errs = check.derived_errors(f"Derived: count {f} = {claim}")
            self.assertEqual(bool(errs), claim != real, (f, claim, real))


class ResumeProperties(unittest.TestCase):
    def test_resume_never_posts_a_comment_twice(self):
        """aar-2026-10-18-signoff-doubles, aar-2026-10-20-run-interrupted, aar-2026-10-21-morning-run-interrupted: a
        resumed run posts only what is missing, however often it is resumed and in whatever order comments landed."""
        r = random.Random(SEED + 6)
        heads = ["Sign-off: Lens", "Sign-off: Trial", "Sign-off: Shield", "Blast radius: Atlas", "Whole-screen: Polish"]
        for _ in range(N):
            planned = [f"{h}\n{r.choice(['ok', 'looked at 1280', 'Derived: x'])}" for h in r.sample(heads, r.randint(1, len(heads)))]
            posted = [f"{h}\nearlier text" for h in heads if r.random() < 0.4]
            for _ in range(r.randint(1, 3)):  # interrupted and resumed again
                todo = bot.missing_comments(planned, posted)
                posted += todo[: r.randint(0, len(todo))]
            posted += bot.missing_comments(planned, posted)
            firsts = [p.splitlines()[0].lower() for p in posted]
            self.assertEqual(len(firsts), len(set(firsts)), posted)
            self.assertEqual(bot.missing_comments(planned, posted), [])


class WordLimitProperties(unittest.TestCase):
    def test_creating_the_file_never_reads_as_loosening(self):
        """aar-2026-10-19-word-limits-new-file: creating data/word_limits.json was labeled needs-ceo, because every key in a
        new file, exemptions included, looked newly added."""
        r = random.Random(SEED + 7)
        for _ in range(N):
            cfg = {f"site/p{i}/index.html": r.randint(50, 900) for i in range(r.randint(0, 6))}
            if r.random() < 0.5:
                cfg["banned"] = [f"phrase {i}" for i in range(r.randint(0, 3))]
            if r.random() < 0.5:
                cfg[r.choice(["exempt", "exempt_selectors"])] = [f".q{i}" for i in range(r.randint(1, 3))]
            items = [f"  {json.dumps(k)}: {json.dumps(v)}" for k, v in cfg.items()]  # one key per line, as the file keeps it
            lines = ["{"] + [x + ("," if i < len(items) - 1 else "") for i, x in enumerate(items)] + ["}"]
            self.assertEqual(json.loads("\n".join(lines)), cfg)
            self.assertFalse(check.words_loosened(lines, []), lines)


class DeployProperties(unittest.TestCase):
    def test_pages_uploads_and_deploys_in_separate_jobs_with_one_retry(self):
        """aar-2026-11-25-failed-deploy: deploy-pages looked the artifact up under a second after upload, in the same job."""
        y = (ROOT / ".github/workflows/pages.yml").read_text()
        jobs = dict(re.findall(r"^  ([a-z-]+):\n((?:    .*\n|\s*\n|  #.*\n)*)", y, re.M))
        self.assertIn("build", jobs)
        self.assertIn("deploy", jobs)
        self.assertIn("upload-pages-artifact", jobs["build"])
        self.assertNotIn("deploy-pages", jobs["build"])
        self.assertRegex(jobs["deploy"], r"needs:\s*build")
        self.assertEqual(jobs["deploy"].count("actions/deploy-pages@"), 2)
        self.assertRegex(jobs["deploy"], r"continue-on-error:\s*true")
        self.assertRegex(jobs["deploy"], r"sleep\s+[1-9]\d")


if __name__ == "__main__":
    unittest.main()

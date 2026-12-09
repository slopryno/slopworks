"""Trial's tests for the empirical-proof check: a PR that claims a speedup, slowdown or perf fix needs repeated-run numbers. Offline."""
import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import check  # noqa: E402

# #242's real title and Why line: one number per PR, no repeated runs, no spread.
T242 = "Forge: one Chrome per 4 cores in the mobile audit, so CI keeps a single Chrome (fixes #241's CI slowdown)"
B242 = ("Maker: Forge\n\n**Why:** after #241 merged, the CI test step got slower, not faster: `Ran N tests in` "
        "was 75.6 s on #239, 84.9 s on #240 and 100.5 s on #241.\n")
PROOF = ("Maker: Forge\n\n**What:** speeds up the mobile audit.\n\n"
         "**Proof (box, 8 cores, same command each run):**\n"
         "- Baseline: 49.1 s, 48.7 s, 49.6 s\n"
         "- Runs: 38.5 s, 38.9 s, 38.2 s\n"
         "- Spread: baseline 0.9 s, after 0.7 s (max - min)\n")


class PerfClaims(unittest.TestCase):
    def test_speedup_words_are_claims(self):
        for text in ("Speeds up the build", "a 2x speedup", "sped up preflight", "perf fix for /chat/",
                     "performance regression in build.py", "the audit is 30% faster", "1.5x slower"):
            self.assertTrue(check.perf_claims(text), text)

    def test_faster_needs_a_timing_context(self):
        self.assertTrue(check.perf_claims("the CI test step got slower"))
        self.assertTrue(check.perf_claims("page loads are faster"))
        self.assertFalse(check.perf_claims("makes the team better, faster and stronger"))

    def test_tempo_slowdown_is_not_a_perf_claim(self):
        self.assertFalse(check.perf_claims("Forge: standing tempo with an automatic slowdown (i44)"))
        self.assertFalse(check.perf_claims("a revert or CI failure on main stops the run, and the slowdown and AAR rules apply"))
        self.assertFalse(check.perf_claims('Ryno: "Im lifting the slowdown for this work only." Shipped 5 PRs in 3 steps.'))

    def test_no_claim_no_error(self):
        self.assertEqual(check.perf_proof_errors("Sweep: record the Dec 9 morning scan", "Maker: Sweep\n\nData only."), [])


class PerfProof(unittest.TestCase):
    def test_242_single_numbers_fail(self):
        errs = check.perf_proof_errors(T242, B242, "PR 242")
        self.assertEqual(len(errs), 1)
        self.assertIn("PR 242: claims", errs[0])
        for need in ("Baseline:", "Runs:", "Spread:"):
            self.assertIn(need, errs[0])

    def test_claim_in_title_only_still_needs_proof(self):
        self.assertTrue(check.perf_proof_errors("Forge: 2x speedup for build.py", "Maker: Forge\n\nSee title."))

    def test_three_runs_each_with_spread_pass(self):
        self.assertEqual(check.perf_proof_errors("Forge: speed up the mobile audit", PROOF), [])

    def test_two_runs_fail(self):
        body = PROOF.replace("Runs: 38.5 s, 38.9 s, 38.2 s", "Runs: 38.5 s, 38.9 s")
        errs = check.perf_proof_errors("Forge: speed up the mobile audit", body)
        self.assertEqual(len(errs), 1)
        self.assertIn("'Runs:'", errs[0])
        self.assertNotIn("'Baseline:'", errs[0])

    def test_missing_baseline_or_spread_fail(self):
        no_base = PROOF.replace("- Baseline: 49.1 s, 48.7 s, 49.6 s\n", "")
        self.assertIn("'Baseline:'", check.perf_proof_errors("Forge: speed up the audit", no_base)[0])
        no_spread = PROOF.replace("- Spread: baseline 0.9 s, after 0.7 s (max - min)\n", "")
        self.assertIn("'Spread:'", check.perf_proof_errors("Forge: speed up the audit", no_spread)[0])

    def test_after_label_and_bold_labels_count(self):
        body = ("**Baseline:** 10.2, 10.4, 10.1 s\n**After:** 7.9, 8.1, 8.0 s\n**Spread:** 0.3 s / 0.2 s\n")
        self.assertEqual(check.perf_proof_errors("Forge: perf fix for build.py", body), [])

    def test_review_gate_wires_the_check(self):
        src = (Path(check.__file__)).read_text()
        gate = src[src.index("def run_review_gate"):src.index("def run_guardrail_gate")]
        self.assertIn("perf_proof_errors(", gate)


if __name__ == "__main__":
    unittest.main()

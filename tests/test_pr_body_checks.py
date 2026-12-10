"""Trial's tests for the PR-body line check and Shield's brand line (W7 /no-prose audit, 2026-12-10). Offline."""
import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import check  # noqa: E402

NEW = "2026-12-10T16:00:00Z"   # opened after RULES_SINCE
OLD = "2026-12-01T15:43:26Z"   # #249's created_at, before the rule
GOOD = ("Maker: Forge\n\n**What:** a check.\n\n"
        "- **You see:** nothing visible.\n- **Verify live:** https://slopryno.com/ returns 200.\n- **Weight:** no page change.\n")
# #249's real lines: You see and Verify live, no Weight line.
B249 = ("Maker: Forge\n\n**You see:** nothing on the site. Test and golden files only.\n"
        "**Verify live:** no site change; the Pages deploy for this squash is the check.\n")
SHIELD_138 = ("Sign-off: Shield\nBrand checked: site/assets/favicon.svg against the Grok, xAI, X and SpaceX marks and "
              "Pokémon and Nintendo characters (shape, colour, layout): no likeness.")


class BodyLines(unittest.TestCase):
    def test_template_body_passes(self):
        self.assertEqual(check.body_line_errors(GOOD, NEW), [])

    def test_seeded_missing_weight_fails_and_names_it(self):
        errs = check.body_line_errors(B249, NEW, "PR 999")
        self.assertEqual(len(errs), 1)
        self.assertIn("PR 999", errs[0])
        self.assertIn("'Weight:'", errs[0])
        self.assertNotIn("'You see:'", errs[0])

    def test_all_three_missing_named(self):
        errs = check.body_line_errors("Maker: Sweep\n\nData only.", NEW)
        for k in ("'You see:'", "'Verify live:'", "'Weight:'"):
            self.assertIn(k, errs[0])

    def test_empty_line_does_not_count(self):
        self.assertTrue(check.body_line_errors(GOOD.replace("**Weight:** no page change.", "**Weight:**"), NEW))

    def test_plain_and_bold_outside_colon_forms_pass(self):
        body = "Maker: Sweep\nYou see: the Dec 10 scan.\n**Verify live**: /behind/ shows it.\n> Weight: +1 KB on /behind/.\n"
        self.assertEqual(check.body_line_errors(body, NEW), [])

    def test_mention_in_prose_is_not_a_line(self):
        body = "Maker: Forge\nThe You see, Verify live and Weight lines come later.\n"
        self.assertEqual(len(check.body_line_errors(body, NEW)), 1)

    def test_prs_before_the_rule_stay_legal(self):
        self.assertEqual(check.body_line_errors(B249, OLD), [])

    def test_missing_created_at_is_checked(self):
        self.assertTrue(check.body_line_errors(B249, None))


class BrandCheck(unittest.TestCase):
    def test_no_brand_path_no_error(self):
        self.assertEqual(check.brand_check_errors(["scripts/check.py"], [], NEW), [])

    def test_seeded_favicon_change_without_line_fails(self):
        errs = check.brand_check_errors(["site/assets/favicon.svg"], [{"body": "Sign-off: Shield\nLooks fine."}], NEW)
        self.assertEqual(len(errs), 1)
        self.assertIn("Brand checked:", errs[0])
        self.assertIn("site/assets/favicon.svg", errs[0])

    def test_brand_doc_counts_too(self):
        self.assertTrue(check.brand_check_errors(["docs/brand.md"], [], NEW))

    def test_shield_sign_off_with_line_passes(self):
        self.assertEqual(check.brand_check_errors(["site/assets/favicon.svg"], [{"body": SHIELD_138}], NEW), [])

    def test_line_from_another_role_does_not_count(self):
        body = SHIELD_138.replace("Sign-off: Shield", "Sign-off: Polish")
        self.assertTrue(check.brand_check_errors(["site/assets/favicon.svg"], [{"body": body}], NEW))

    def test_outsider_comment_ignored(self):
        c = {"body": SHIELD_138, "author_association": "NONE"}
        self.assertTrue(check.brand_check_errors(["site/assets/favicon.svg"], [c], NEW))

    def test_prs_before_the_rule_stay_legal(self):
        self.assertEqual(check.brand_check_errors(["site/assets/favicon.svg"], [], OLD), [])


if __name__ == "__main__":
    unittest.main()

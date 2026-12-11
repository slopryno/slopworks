"""Trial's tests for the agent-text ratchets (agent-text audit, 2026-12-10): no plans or archives in git, no
instructions to keep living plans or per-PR summaries, every doc reachable from the router, a router and total
byte budget, and an AST rule against tests that assert on prose docs. Each check gets a seeded violation. Offline."""
import sys, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import check  # noqa: E402


class PlanPaths(unittest.TestCase):
    def test_seeded_plan_and_archive_paths_fail(self):
        for f in ("plans/new-feature.md", "docs/plans/x.md", "docs/archive/old.md", "archives/2026.md",
                  "docs/launch-plan.md", "TODO.md", "SHIP.md", "docs/history/pr-270.md", "notes/tracker.md"):
            self.assertTrue(check.plan_path_errors([f]), f)

    def test_product_data_site_archives_and_code_pass(self):
        for f in ("data/roadmap.json", "site/chat/archive/2026-12.html", "site/timeline/archive/2026-10-5.html",
                  "scripts/plan_check.py", "docs/brand.md", "tests/test_bot.py"):
            self.assertEqual(check.plan_path_errors([f]), [], f)


class AgentText(unittest.TestCase):
    def ok_texts(self):
        return {"CLAUDE.md": "See [brand](docs/brand.md).", "docs/brand.md": "Gold mark.", "README.md": "Hi"}

    def test_clean_tree_passes(self):
        self.assertEqual(check.agent_text_errors(self.ok_texts()), [])

    def test_seeded_living_plan_instructions_fail(self):
        for line in ("Append a per-PR summary to docs/history.md.", "Write the plan in plans/next.md first.",
                     "Update plans/tracker.md after every merge.", "Keep a wins doc page updated."):
            t = self.ok_texts() | {"bots/x.md": line}
            self.assertTrue([e for e in check.agent_text_errors(t) if "living plans" in e], line)

    def test_seeded_unlinked_doc_fails_and_transitive_link_passes(self):
        t = self.ok_texts() | {"docs/orphan.md": "x"}
        self.assertTrue([e for e in check.agent_text_errors(t) if "docs/orphan.md: not linked" in e])
        t = self.ok_texts() | {"docs/brand.md": "See \x60docs/voice.md\x60.", "docs/voice.md": "x"}
        self.assertEqual(check.agent_text_errors(t), [])

    def test_seeded_router_and_total_bloat_fail(self):
        t = self.ok_texts() | {"CLAUDE.md": "x" * (check.ROUTER_MAX_BYTES + 1) + " [b](docs/brand.md)"}
        self.assertTrue([e for e in check.agent_text_errors(t) if "router budget" in e])
        t = self.ok_texts() | {"bots/big.md": "x" * (check.AGENT_TEXT_MAX_BYTES + 1)}
        self.assertTrue([e for e in check.agent_text_errors(t) if "agent text:" in e])


class ProseReads(unittest.TestCase):
    def test_seeded_prose_reads_fail(self):
        for src in ('t = (ROOT / "docs/voice.md").read_text()', 'open("plans/tracker.md")', 'Path("docs/x.md")'):
            self.assertTrue(check.prose_read_errors({"tests/test_seed.py": src}), src)

    def test_pointers_in_messages_and_docstrings_pass(self):
        src = '"""Follows docs/onboarding.md."""\nmsg = f"hype word (see docs/style-guide.md)"\nkind(["plans/x.md"])\n'
        self.assertEqual(check.prose_read_errors({"tests/test_seed.py": src}), [])


class Ratchets(unittest.TestCase):
    """The known-debt sets and budgets can only shrink: a stale entry fails here, so delete it with the debt."""
    files = check.tracked_files()

    def test_repo_is_clean(self):
        self.assertEqual(check.agent_text_repo_errors(self.files), [])

    def test_plan_legacy_entries_still_exist(self):
        self.assertEqual(sorted(check.PLAN_LEGACY - set(self.files)), [])

    def test_unlinked_known_entries_are_still_unlinked(self):
        texts = {f: (ROOT / f).read_text() for f in self.files if check.is_agent_text(f) or f == "README.md"}
        linked = check.linked_docs(texts)
        self.assertEqual(sorted(f for f in check.UNLINKED_DOCS_KNOWN if f in linked or f not in texts), [])

    def test_living_doc_known_entries_still_match(self):
        texts = {f: (ROOT / f).read_text() for f in self.files if check.is_agent_text(f)}
        live = {(f, m.group(0)) for f, t in texts.items() for m in check.LIVING_DOC.finditer(t)}
        self.assertEqual(sorted(check.LIVING_DOC_KNOWN - live), [])

    def test_prose_read_known_entries_still_match(self):
        src = {f: (ROOT / f).read_text() for f in self.files if f.endswith(".py") and f.startswith(("scripts/", "tests/"))}
        live = {(p, h) for p, s in src.items() for h in check.prose_reads(p, s)}
        self.assertEqual(sorted(check.PROSE_READ_KNOWN - live), [])


    def test_budgets_have_no_slack(self):
        """Lock in each cut: lower the ceilings in the same PR that shrinks the text."""
        texts = {f: (ROOT / f).read_text() for f in self.files if check.is_agent_text(f)}
        total = sum(len(t.encode()) for t in texts.values())
        self.assertLessEqual(check.AGENT_TEXT_MAX_BYTES - total, 4096, "lower AGENT_TEXT_MAX_BYTES to lock in the cut")
        router = len((ROOT / check.ROUTER_FILE).read_text().encode())
        self.assertLessEqual(check.ROUTER_MAX_BYTES - router, 1024, "lower ROUTER_MAX_BYTES to lock in the cut")

if __name__ == "__main__":
    unittest.main()

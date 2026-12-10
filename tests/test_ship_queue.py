"""scripts/ship_queue.py: order a ship queue cheap and high-value first, say what fits under the usage guard,
and flag a new routine that misses the cost bar (interval hourly or longer, or a named filter; fires/day; usage note)."""
import sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import ship_queue as q  # noqa: E402  (not queue.py: that would shadow the stdlib module)

SAMPLE = """# Queue
1. [cost: L; value: M] **Big thing** — long text
2. [cost: S; value: H] **Small win** — text
3. **Untagged** — no tags
4. [cost: S; value: L] **Small meh**
5. [cost: M; value: H] **Medium win**
"""


class ParseAndOrder(unittest.TestCase):
    def test_parse_reads_number_title_and_tags(self):
        items = q.parse(SAMPLE)
        self.assertEqual([i["n"] for i in items], ["1", "2", "3", "4", "5"])
        self.assertEqual(items[1]["cost"], "S")
        self.assertEqual(items[1]["value"], "H")
        self.assertIsNone(items[2]["cost"])

    def test_cheap_high_value_first_untagged_last(self):
        order = [i["n"] for i in q.order(q.parse(SAMPLE))]
        self.assertEqual(order[0], "2")  # S + H beats everything
        self.assertLess(order.index("5"), order.index("1"))  # M+H beats L+M
        self.assertEqual(order[-1], "3")  # untagged goes last

    def test_equal_ratio_keeps_file_order(self):
        text = "1. [cost: S; value: M] **A**\n2. [cost: S; value: M] **B**\n"
        self.assertEqual([i["n"] for i in q.order(q.parse(text))], ["1", "2"])


class Fit(unittest.TestCase):
    def test_everything_fits_with_headroom(self):
        res = q.plan(q.parse(SAMPLE), usage=10.0, guard=80.0)
        self.assertEqual(res["fits"][0]["n"], "2")
        self.assertTrue(res["fits"])

    def test_nothing_fits_at_or_over_the_guard(self):
        res = q.plan(q.parse(SAMPLE), usage=80.0, guard=80.0)
        self.assertEqual(res["fits"], [])
        res = q.plan(q.parse(SAMPLE), usage=85.0, guard=80.0)
        self.assertEqual(res["fits"], [])

    def test_only_cheap_items_fit_near_the_guard(self):
        res = q.plan(q.parse(SAMPLE), usage=q.COST_PCT["S"] * 0 + 80.0 - q.COST_PCT["S"], guard=80.0)
        costs = {i["cost"] for i in res["fits"]}
        self.assertEqual(costs, {"S"})
        self.assertIn("1", [i["n"] for i in res["waits"]])

    def test_untagged_item_is_reported_not_fitted(self):
        res = q.plan(q.parse(SAMPLE), usage=10.0, guard=80.0)
        self.assertIn("3", [i["n"] for i in res["untagged"]])
        self.assertNotIn("3", [i["n"] for i in res["fits"]])


class RoutineCostBar(unittest.TestCase):
    def one(self, tags):
        return q.parse(f"1. [cost: S; value: M; {tags}] **New routine**\n")[0]

    def test_not_a_routine_has_no_flags(self):
        self.assertEqual(q.routine_errors(q.parse("1. [cost: S; value: M] **x**\n")[0]), [])

    def test_hourly_with_fires_and_usage_passes(self):
        it = self.one("routine: new; interval: 1h; fires/day: 24; usage: about 0.2% of weekly a day")
        self.assertEqual(q.routine_errors(it), [])

    def test_sub_hourly_without_filter_is_flagged(self):
        it = self.one("routine: new; interval: 15m; fires/day: 96; usage: heavy")
        errs = q.routine_errors(it)
        self.assertTrue(any("sub-hourly" in e for e in errs), errs)

    def test_sub_hourly_with_named_filter_passes(self):
        it = self.one("routine: new; interval: 15m; filter: pr-opened events; fires/day: 6; usage: small")
        self.assertEqual(q.routine_errors(it), [])

    def test_missing_fires_and_usage_are_named(self):
        errs = q.routine_errors(self.one("routine: new; interval: daily"))
        self.assertTrue(any("fires/day" in e for e in errs))
        self.assertTrue(any("usage" in e for e in errs))

    def test_missing_interval_and_filter_is_flagged(self):
        errs = q.routine_errors(self.one("routine: new; fires/day: 1; usage: small"))
        self.assertTrue(any("interval" in e for e in errs), errs)

    def test_interval_forms(self):
        self.assertEqual(q.interval_minutes("hourly"), 60)
        self.assertEqual(q.interval_minutes("30m"), 30)
        self.assertEqual(q.interval_minutes("6h"), 360)
        self.assertEqual(q.interval_minutes("daily"), 1440)
        self.assertEqual(q.interval_minutes("2d"), 2880)
        self.assertIsNone(q.interval_minutes("whenever"))


class Cli(unittest.TestCase):
    def test_main_exit_code_follows_routine_flags(self):
        import tempfile, io, contextlib
        with tempfile.TemporaryDirectory() as d:
            ok = Path(d) / "ok.md"; ok.write_text(SAMPLE)
            bad = Path(d) / "bad.md"; bad.write_text("1. [cost: S; value: H; routine: new; interval: 5m] **x**\n")
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(q.main([str(ok), "--usage", "50"]), 0)
                self.assertEqual(q.main([str(bad), "--usage", "50"]), 1)


if __name__ == "__main__":
    unittest.main()

"""Trial's tests for the standing tempo and its automatic slowdown (i44, Ryno 2026-10-18 8:35 AM ET)."""
import json, sys, tempfile, unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import bot, check, tempo  # noqa: E402

ET = ZoneInfo("America/New_York")
pr = lambda n, t: {"number": n, "merged": f"2026-10-{t}-04:00"}
aar = lambda trig, cpr: {"id": f"aar-{cpr}", "trigger": trig, "change_pr": cpr}


class Rules(unittest.TestCase):
    def test_normal_without_trips(self):
        t = tempo.derive([pr(1, "19T09:00")], [aar("ci-pr", 1), aar("block-upheld", 1)])
        self.assertEqual((t["mode"], t["clean_prs"]), ("normal", None))

    def test_trip_slows_until_ten_clean_prs(self):
        wins = [pr(1, "19T09:00")] + [pr(n, f"{19 + (n - 2) // 3}T1{(n - 2) % 3}:00") for n in range(2, 12)]
        t = tempo.derive(wins[:10], [aar("data-correction", 1)])
        self.assertEqual((t["mode"], t["clean_prs"]), ("slowed", 9))
        t = tempo.derive(wins, [aar("data-correction", 1)])
        self.assertEqual((t["mode"], t["clean_prs"]), ("normal", 10))

    def test_a_new_trip_resets_the_count(self):
        wins = [pr(n, f"19T{8 + n:02d}:00") for n in range(1, 6)]
        t = tempo.derive(wins, [aar("incident", 1), aar("revert", 4)])
        self.assertEqual((t["mode"], t["clean_prs"], t["trip_pr"]), ("slowed", 1, 4))

    def test_unmerged_change_pr_trips_now(self):
        mode, used, limit = tempo.today([pr(1, "18T09:00")], [aar("ci-main", 2)], datetime(2026, 10, 18, 10, tzinfo=ET))
        self.assertEqual((mode, used, limit), ("slowed", 0, 3))  # through Oct 18 a pending trip started the count at 0
        mode, used, limit = tempo.today([pr(1, "20T09:00")], [aar("ci-main", 2)], datetime(2026, 10, 20, 10, tzinfo=ET))
        self.assertEqual((mode, used, limit), ("slowed", 1, 3))  # from Oct 19 the day's earlier PR still counts

    def test_slowed_day_counts_only_after_the_trip_through_oct_18(self):
        wins = [pr(n, f"18T0{n}:00") for n in range(1, 6)]  # trip at #5, 05:00; #1-#4 don't count (old rule)
        self.assertEqual(tempo.today(wins, [aar("incident", 5)], datetime(2026, 10, 18, 9, tzinfo=ET)), ("slowed", 0, 3))
        more = wins + [pr(6, "18T06:00"), pr(7, "18T07:00"), pr(8, "18T08:00")]
        self.assertEqual(tempo.today(more, [aar("incident", 5)], datetime(2026, 10, 18, 9, tzinfo=ET)), ("slowed", 3, 3))

    def test_a_trip_cannot_reopen_the_day_from_oct_19(self):
        """The loophole (Ryno 2026-10-19 7:27 AM ET): 3 PRs, then a trip, used to allow 3 more the same day."""
        wins = [pr(n, f"20T0{n}:00") for n in range(1, 4)]
        self.assertEqual(tempo.today(wins, [aar("data-correction", 3)], datetime(2026, 10, 20, 9, tzinfo=ET)), ("slowed", 3, 3))
        self.assertEqual(tempo.today(wins, [aar("data-correction", 4)], datetime(2026, 10, 20, 9, tzinfo=ET)), ("slowed", 3, 3))  # pending
        with self.assertRaises(bot.Refused):
            bot.tempo_gate(wins, [aar("data-correction", 3)], datetime(2026, 10, 20, 9, tzinfo=ET))
        late = wins + [pr(4, "20T10:00")]
        self.assertTrue(tempo.violations(late, [aar("data-correction", 3)]))

    def test_violations_after_the_decision_only(self):
        wins = [pr(n, f"18T{9 + n:02d}:00") for n in range(1, 6)]
        self.assertEqual(len(tempo.violations(wins, [aar("incident", 1)])), 1)  # Oct 18 rule: #2, #3, #4 ok; #5 is the 4th after the trip
        wins = [pr(n, f"20T{9 + n:02d}:00") for n in range(1, 6)]
        self.assertEqual(len(tempo.violations(wins, [aar("incident", 1)], [])), 2)  # no CEO overrides; from Oct 19 the trip PR counts too: #4 and #5 are over
        self.assertEqual(tempo.violations([pr(n, "17T10:00") for n in range(1, 31)], []), [])  # before 2026-10-18 08:35


class Enforced(unittest.TestCase):
    def test_bot_refuses_over_the_limit(self):
        wins = [pr(n, f"18T0{n}:00") for n in range(1, 9)]
        with self.assertRaisesRegex(bot.Refused, "slowed mode allows 3"):
            bot.tempo_gate(wins, [aar("incident", 5)], datetime(2026, 10, 18, 9, tzinfo=ET))
        self.assertEqual(bot.tempo_gate(wins[:6], [aar("incident", 5)], datetime(2026, 10, 18, 9, tzinfo=ET))[1], 1)
        with self.assertRaisesRegex(bot.Refused, "slowed mode allows 3"):  # from Oct 19, every PR that day counts
            bot.tempo_gate([pr(n, f"20T0{n}:00") for n in range(1, 7)], [aar("incident", 5)], datetime(2026, 10, 20, 9, tzinfo=ET))

    def test_bot_refuses_while_main_is_red(self):
        runs = [{"name": "Pages", "status": "completed", "conclusion": "failure"}, {"name": "CI", "status": "completed", "conclusion": "success"}]
        self.assertRaisesRegex(bot.Refused, "main is red", bot.main_red, runs)
        bot.main_red([{"name": "CI", "status": "in_progress", "conclusion": ""}] + runs[1:])

    def test_refusals_are_logged_and_redacted(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "refusals.json"
            now = datetime(2026, 10, 19, 9, tzinfo=ET)
            bot.log_refusal(f, "bot/feature-x", "tempo: slowed mode allows 3\nmore", now)
            bot.log_refusal(f, "bot/feature-x", "data/a.json: possible secret (github_token: ghp_abc)", now)
            log = json.loads(f.read_text())
            self.assertEqual(log[0], {"at": "2026-10-19T09:00-04:00", "branch": "bot/feature-x", "reason": "tempo: slowed mode allows 3"})
            self.assertNotIn("ghp_", log[1]["reason"])
            self.assertEqual(check.validate(log, check.load_schema("refusals")), [])

    def test_check_catches_a_hand_edited_mode(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "data").mkdir()
            for n in ("wins", "aars", "refusals", "tempo"):
                (Path(d) / f"data/{n}.json").write_text((ROOT / f"data/{n}.json").read_text())
            self.assertEqual(check.tempo_errors(Path(d)), [])
            t = json.loads((ROOT / "data/tempo.json").read_text())
            (Path(d) / "data/tempo.json").write_text(json.dumps(dict(t, mode="normal" if t["mode"] == "slowed" else "slowed")))
            self.assertTrue(check.tempo_errors(Path(d)))


class Records(unittest.TestCase):
    def test_tempo_json_is_derived_and_shown(self):
        t = json.loads((ROOT / "data/tempo.json").read_text())
        load = lambda n: json.loads((ROOT / f"data/{n}.json").read_text())
        self.assertEqual(t, tempo.derive(load("wins"), load("aars")))
        self.assertEqual(t["violations"], [])
        import build
        hood = build.build()["hood/index.html"]
        self.assertIn(f"<strong>Pace: {t['mode']}</strong>", hood)


class BackToThreeADay(unittest.TestCase):
    """Ryno 2026-12-03 9:10 AM ET: "Back to 3/day"; confirmed 2026-12-08 7:46 AM ET: "Yes, set tempo.json to 3/day".
    From that time Normal is 3 merged PRs an ET day too. Earlier PRs keep the caps in force when they merged."""
    at = lambda self, *a: datetime(*a, tzinfo=ET)
    dec = staticmethod(lambda n, hhmm: {"number": n, "merged": f"2026-12-08T{hhmm}-05:00"})

    def test_the_committed_tempo_record_says_3_in_both_modes(self):
        t = json.loads((ROOT / "data/tempo.json").read_text())
        self.assertEqual(t["limits"]["normal"], {"prs_per_day": 3, "sprints_per_day": 1, "prs_per_sprint": 3})
        self.assertEqual(t["limits"]["slowed"]["prs_per_day"], 3)

    def test_todays_limit_is_3_from_the_pick_on(self):
        self.assertEqual(tempo.today([], [], self.at(2026, 12, 8, 8), None, [], [])[::2], ("normal", 3))
        self.assertEqual(tempo.today([], [], self.at(2026, 12, 3, 9, 10), None, [], [])[2], 3)
        self.assertEqual(tempo.today([], [], self.at(2026, 12, 3, 9, 9), None, [], [])[2], 18)  # before the pick: i44

    def test_bot_refuses_the_4th_pr_of_the_day(self):
        wins = [self.dec(n, f"0{n}:00") for n in (1, 2, 3)]
        self.assertEqual(bot.tempo_gate(wins[:2], [], self.at(2026, 12, 8, 8))[1:], (2, 3))
        with self.assertRaisesRegex(bot.Refused, "normal mode allows 3 merged PRs today and 3 already count"):
            bot.tempo_gate(wins, [], self.at(2026, 12, 8, 8))

    def test_earlier_days_keep_the_i44_caps(self):
        wins = [pr(n, f"28T{n:02d}:00") for n in range(1, 9)]  # 8 merged Oct 28, normal mode, under i44's 18
        self.assertEqual(tempo.violations(wins, [], [], None, []), [])
        later = wins + [self.dec(100 + n, f"0{n}:00") for n in (1, 2, 3, 4)]  # 4 merged Dec 8 (#101-#104): #104 is over 3
        self.assertEqual([v.split()[0] for v in tempo.violations(later, [], [], None, [])], ["#104"])


if __name__ == "__main__":
    unittest.main()


class CeoOverride(unittest.TestCase):
    """Ryno 2026-10-19 4:31 PM ET: "Im lifting the slowdown for this work only." Scoped, expiring, add-only."""
    O = {"id": "ovr-2026-10-19-t", "kind": "lift-slowdown", "by": "Ryno (CEO)", "quote": "Im lifting the slowdown for this work only.",
         "source": "test", "at": "2026-10-19T16:31-04:00", "expires": "2026-10-19T23:59-04:00",
         "branches": ["bot/design-a", "bot/design-b"], "max_prs": 2}
    TRIP = [aar("data-correction", 1)]
    WINS = [pr(1, "18T09:00"), pr(2, "19T09:00"), pr(3, "19T10:00"), pr(4, "19T11:00")]  # slowed, 3 of 3 used on the 19th
    at = lambda self, h, m=0: datetime(2026, 10, 19, h, m, tzinfo=ET)

    def test_lifts_only_named_branches_inside_the_window(self):
        o = [self.O]
        self.assertEqual(tempo.today(self.WINS, self.TRIP, self.at(17), "bot/design-a", o)[2], 18)
        self.assertEqual(tempo.today(self.WINS, self.TRIP, self.at(17), "bot/data-daily", o), ("slowed", 3, 3))
        self.assertEqual(tempo.today(self.WINS, self.TRIP, self.at(17), None, o), ("slowed", 3, 3))
        self.assertEqual(tempo.today(self.WINS, self.TRIP, self.at(16, 30), "bot/design-a", o), ("slowed", 3, 3))
        self.assertEqual(tempo.today(self.WINS, self.TRIP, datetime(2026, 10, 20, 0, 1, tzinfo=ET), "bot/design-a", o)[2], 3)

    def test_capped_at_max_prs(self):
        wins = self.WINS + [pr(5, "19T16:40"), pr(6, "19T16:50")]
        self.assertEqual(tempo.today(wins, self.TRIP, self.at(17), "bot/design-b", [self.O]), ("slowed", 5, 3))

    def test_tripwires_stay(self):
        self.assertEqual(tempo.today(self.WINS, self.TRIP + [aar("revert", 99)], self.at(17), "bot/design-a", [self.O])[::2], ("slowed", 3))
        wins = self.WINS + [pr(5, "19T16:40")]  # a new trip merged after the override started ends it
        self.assertEqual(tempo.today(wins, self.TRIP + [aar("ci-main", 5)], self.at(17), "bot/design-a", [self.O])[::2], ("slowed", 3))

    def test_violations_excused_only_inside_the_cap(self):
        wins = self.WINS + [pr(5, "19T16:40"), pr(6, "19T16:50"), pr(7, "19T17:00")]
        t = tempo.derive(wins, self.TRIP, [self.O])
        self.assertEqual(len(t["excused"]), 2)
        self.assertEqual([v.split()[0] for v in t["violations"]], ["#7"])
        self.assertEqual(len(tempo.derive(wins, self.TRIP, [])["violations"]), 3)
        self.assertEqual(t["ceo_overrides"][0]["quote"], self.O["quote"])

    def test_records_are_strict(self):
        for bad in ({"expires": "2026-10-20T09:00-04:00"}, {"expires": "2026-10-19T16:00-04:00"}, {"by": "Advisor"},
                    {"quote": " "}, {"branches": ["main"]}, {"branches": []}, {"max_prs": 3}, {"kind": "bypass"}):
            with tempfile.TemporaryDirectory() as d:
                (Path(d) / "data").mkdir()
                (Path(d) / tempo.OVERRIDES).write_text(json.dumps([{**self.O, **bad}]))
                with self.assertRaises(ValueError, msg=bad):
                    tempo.load_overrides(Path(d))

    def test_override_file_is_add_only(self):
        self.assertTrue(check.loosening("data/ceo_overrides.json", [], ['    "expires": "2026-10-19T23:59-04:00",']))
        self.assertFalse(check.loosening("data/ceo_overrides.json", ['  {"id": "ovr-2026-10-20-x"}'], []))

    def test_the_repo_record_is_valid_and_expires_tonight(self):
        self.assertEqual(check.override_errors(), [])
        for o in tempo.load_overrides():
            self.assertLessEqual(o["expires"][:10], o["at"][:10])


class TempoWindow(unittest.TestCase):
    """Ryno 2026-11-25 7:24 PM ET: "Pause on the 3 merge a day restriction"; 7:49 PM ET: "No ceiling, gates only".
    A throughput week with no daily ceiling, fail-closed on any trip, then i44 decides again."""
    W = {"id": "win-2026-10-20-t", "kind": "lift-cap", "by": "Ryno (CEO)", "quote": "No ceiling, gates only",
         "source": "test", "at": "2026-10-20T00:00-04:00", "expires": "2026-10-22T23:59-04:00", "after": "i44"}
    TRIP = [aar("data-correction", 1)]
    WINS = [pr(1, "19T09:00")] + [pr(n, f"20T{8 + n:02d}:00") for n in range(2, 7)]  # 5 merged on the 20th, slowed
    at = lambda self, d, h=17: datetime(2026, 10, d, h, tzinfo=ET)

    def test_no_ceiling_inside_the_window(self):
        mode, used, limit = tempo.today(self.WINS, self.TRIP, self.at(20), None, [], [self.W])
        self.assertEqual((used, limit), (5, tempo.NO_CEILING))
        self.assertIn(self.W["id"], mode)
        self.assertFalse(used >= limit)  # bot.py's tempo_gate refuses only when used >= limit

    def test_closed_outside_the_window(self):
        self.assertEqual(tempo.today(self.WINS, self.TRIP, self.at(19), None, [], [self.W])[2], 3)
        self.assertEqual(tempo.today(self.WINS, self.TRIP, self.at(23, 0), None, [], [self.W])[::2], ("slowed", 3))

    def test_after_expiry_i44_decides(self):
        wins = self.WINS + [pr(n, f"21T{n - 2:02d}:00") for n in range(7, 13)]  # 11 clean PRs since the trip
        self.assertEqual(tempo.today(wins, self.TRIP, self.at(23, 9), None, [], [self.W])[::2], ("normal", 18))

    def test_a_pending_aar_beats_the_window(self):
        self.assertEqual(tempo.today(self.WINS, self.TRIP + [aar("revert", 99)], self.at(20), None, [], [self.W])[::2], ("slowed", 3))

    def test_a_trip_after_it_opens_ends_it_for_good(self):
        wins = self.WINS + [pr(7, "20T15:00")]
        for trig in ("revert", "failed-deploy", "ci-main", "incident"):
            self.assertEqual(tempo.today(wins, self.TRIP + [aar(trig, 7)], self.at(20), None, [], [self.W])[::2], ("slowed", 3), trig)
            self.assertEqual(tempo.today(wins, self.TRIP + [aar(trig, 7)], self.at(21), None, [], [self.W])[2], 3, trig)

    def test_an_oath_miss_does_not_end_the_window_or_slow_the_day(self):
        wins = self.WINS + [pr(7, "20T15:00")]
        aars = self.TRIP + [aar("oath-miss", 7)]
        mode, used, limit = tempo.today(wins, aars, self.at(20), None, [], [self.W])
        self.assertIn(self.W["id"], mode)
        self.assertEqual((used, limit), (6, tempo.NO_CEILING))
        self.assertNotIn("oath-miss", tempo.TRIPS)
        # a pending oath-miss (unmerged change_pr) also leaves the window open
        pending = self.TRIP + [aar("oath-miss", 99)]
        mode, used, limit = tempo.today(self.WINS, pending, self.at(20), None, [], [self.W])
        self.assertIn(self.W["id"], mode)
        self.assertEqual(limit, tempo.NO_CEILING)

    def test_violations_excused_only_inside_the_window(self):
        t = tempo.derive(self.WINS, self.TRIP, [], [self.W])
        self.assertEqual(t["violations"], [])
        self.assertEqual(len([e for e in t["excused"] if self.W["id"] in e]), 2)
        self.assertEqual(len(tempo.derive(self.WINS, self.TRIP, [], [])["violations"]), 2)
        self.assertEqual(t["tempo_windows"][0]["quote"], self.W["quote"])
        wins = self.WINS + [pr(7, "20T15:00"), pr(8, "20T16:00")]  # a trip at #7 ends the window: #8 is over the limit again
        self.assertEqual([v.split()[0] for v in tempo.derive(wins, self.TRIP + [aar("revert", 7)], [], [self.W])["violations"]][-1:], ["#8"])

    def test_records_are_strict(self):
        for bad in ({"expires": "2026-10-29T00:01-04:00"}, {"expires": "2026-10-19T16:00-04:00"}, {"by": "Advisor"},
                    {"quote": " "}, {"after": "never"}, {"kind": "bypass"}, {"at": "2026-10-20T00:00"}):
            with tempfile.TemporaryDirectory() as d:
                (Path(d) / "data").mkdir()
                (Path(d) / tempo.WINDOWS).write_text(json.dumps([{**self.W, **bad}]))
                with self.assertRaises(ValueError, msg=bad):
                    tempo.load_windows(Path(d))

    def test_window_file_is_add_only_and_checked(self):
        self.assertTrue(check.loosening("data/tempo_windows.json", [], ['    "expires": "2026-12-02T23:59-05:00",']))
        self.assertFalse(check.loosening("data/tempo_windows.json", ['  {"id": "win-2026-12-09-x"}'], []))
        self.assertEqual(check.window_errors(), [])
        self.assertEqual(len(tempo.load_windows()), len(json.loads((ROOT / tempo.WINDOWS).read_text())))

    def test_the_quote_is_in_the_site_registry(self):
        import ceo_quotes
        for w in tempo.load_windows():
            self.assertIn(w["quote"], ceo_quotes.registry())

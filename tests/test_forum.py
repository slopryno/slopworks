"""Trial's tests for the forum.cursor.com source host and Verify's staff-reply check (forum-host ops PR). Offline."""
import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import check, forum  # noqa: E402

THREAD = "https://forum.cursor.com/t/grok-bot-routines-dont-auto-run-on-schedule/170358"
ISSUE = {"id": "f1", "status": "reported", "source": THREAD, "staff_reply": True}


class ForumHost(unittest.TestCase):
    def test_thread_url_is_an_allowed_source(self):
        self.assertIn("forum.cursor.com", check.SOURCE_HOSTS)
        self.assertFalse(check.bad_source(THREAD))
        self.assertFalse(check.bad_source("https://forum.cursor.com/t/170358"))

    def test_other_forum_pages_and_tracking_fail(self):
        self.assertTrue(check.bad_source("https://forum.cursor.com/latest"))
        self.assertTrue(check.bad_source("https://forum.cursor.com/tag/grok-bot.rss"))
        self.assertTrue(check.bad_source(THREAD + "/5"))
        self.assertTrue(check.bad_source(THREAD + "?u=someone"))
        self.assertTrue(check.bad_source("http://forum.cursor.com/t/x/170358"))
        self.assertTrue(check.bad_source("https://forum.cursor.com.evil.example/t/x/1"))

    def test_older_hosts_unchanged(self):
        for h in ("x.com", "github.com", "grokbot.com", "grok.com", "x.ai"):
            self.assertIn(h, check.SOURCE_HOSTS)

    def test_reported_issue_with_staff_reply_passes(self):
        self.assertEqual(check.forum_source_errors("issues", ISSUE, "source"), [])

    def test_needs_recorded_staff_reply(self):
        for e in (dict(ISSUE, staff_reply=False), {k: v for k, v in ISSUE.items() if k != "staff_reply"}):
            self.assertTrue(check.forum_source_errors("issues", e, "source"))

    def test_only_reported_known_issues(self):
        self.assertTrue(check.forum_source_errors("issues", dict(ISSUE, status="confirmed"), "source"))
        self.assertTrue(check.forum_source_errors("updates", ISSUE, "source"))
        self.assertTrue(check.forum_source_errors("issues", dict(ISSUE, fixed_source=THREAD), "fixed_source"))

    def test_non_forum_sources_untouched(self):
        self.assertEqual(check.forum_source_errors("updates", {"source": "https://x.com/i/status/1"}, "source"), [])

    def test_schema_takes_staff_reply(self):
        e = {"id": "f1", "date": "2026-12-01", "added": "2026-12-08", "added_by": "Scout", "status": "reported",
             "area": "app", "title": "T", "summary": "S", "source": THREAD, "state": "open", "staff_reply": True}
        self.assertEqual(check.validate([e], check.load_schema("issues")), [])
        self.assertTrue(check.validate([dict(e, staff_reply="yes")], check.load_schema("issues")))


def fake_forum(staff_at, total=31, first=20):
    """A thread of `total` posts; the first response loads `first`; posts in staff_at carry the staff flag."""
    posts = {n: {"id": 1000 + n, "post_number": n, "staff": n in staff_at, "moderator": False, "admin": False}
             for n in range(1, total + 1)}
    calls = []

    def fetch(url):
        calls.append(url)
        if url.endswith("/t/170358.json"):
            return {"post_stream": {"posts": [posts[n] for n in range(1, first + 1)],
                                    "stream": [p["id"] for p in posts.values()]}}
        if "/t/170358/posts.json?" in url:
            ids = {int(v) for v in re.findall(r"post_ids%5B%5D=(\d+)", url)}
            return {"post_stream": {"posts": [p for p in posts.values() if p["id"] in ids]}}
        raise AssertionError(url)
    return fetch, calls


import re  # noqa: E402


class StaffCheck(unittest.TestCase):
    def test_reads_every_post_and_finds_a_late_staff_reply(self):
        fetch, calls = fake_forum({25, 30})  # like 171324: no staff in the first 20
        r = forum.staff_reply(THREAD, fetch)
        self.assertTrue(r["staff_reply"])
        self.assertEqual((r["posts_read"], r["posts_total"]), (31, 31))
        self.assertTrue(any("/posts.json?" in c for c in calls))

    def test_no_staff_reply(self):
        fetch, _ = fake_forum(set())
        self.assertFalse(forum.staff_reply(THREAD, fetch)["staff_reply"])

    def test_staff_opening_post_is_not_a_reply(self):
        fetch, _ = fake_forum({1})
        self.assertFalse(forum.staff_reply(THREAD, fetch)["staff_reply"])

    def test_moderator_or_admin_flag_counts(self):
        self.assertTrue(forum.is_staff({"moderator": True}))
        self.assertTrue(forum.is_staff({"admin": True}))
        self.assertFalse(forum.is_staff({"staff": False}))

    def test_short_thread_needs_one_request(self):
        fetch, calls = fake_forum({3}, total=5, first=5)
        self.assertTrue(forum.staff_reply(THREAD, fetch)["staff_reply"])
        self.assertEqual(len(calls), 1)

    def test_rejects_non_thread_urls(self):
        for url in ("https://forum.cursor.com/latest", "https://example.com/t/x/1", "http://forum.cursor.com/t/x/1"):
            with self.assertRaises(ValueError):
                forum.thread_id(url)


class Feed(unittest.TestCase):
    def test_feed_lists_topics_as_thread_links(self):
        data = {"topic_list": {"topics": [{"id": 179533, "slug": "computer-not-answering",
                                           "created_at": "2026-11-29T10:00:00Z", "title": "Computer not answering"}]}}
        got = forum.feed(lambda url: data if url == forum.FEED else None)
        self.assertEqual(got, [{"id": 179533, "created": "2026-11-29", "title": "Computer not answering",
                                "url": "https://forum.cursor.com/t/computer-not-answering/179533"}])
        self.assertFalse(check.bad_source(got[0]["url"]))


def dated_forum(days, staff_at=()):
    """A short thread; post n is dated days[n-1] (UTC day); posts in staff_at carry the staff flag."""
    posts = [{"id": 2000 + n, "post_number": n, "created_at": f"{d}T12:00:00Z", "staff": n in staff_at}
             for n, d in enumerate(days, 1)]
    return lambda url: {"post_stream": {"posts": posts, "stream": [p["id"] for p in posts]}}


FIXED = {"id": "forum-1", "state": "fixed", "fixed_date": "2026-12-10", "source": THREAD}


class Recheck48h(unittest.TestCase):
    """Verify's 48 h recheck of forum-sourced fixed entries (forum-180338: fixed Dec 10 in #270, open again in #274)."""

    def test_replays_forum_180338(self):
        # staff said fixed (post 3, Dec 10); users reported more that day; staff said not fixed late Dec 10.
        fetch = dated_forum(["2026-12-09", "2026-12-09", "2026-12-10", "2026-12-10", "2026-12-10", "2026-12-11"], {3, 6})
        res, ok = forum.recheck([FIXED], forum.dt.date(2026, 12, 11), fetch)
        self.assertFalse(ok)
        self.assertEqual((res[0]["fix_post"], res[0]["user_posts"], res[0]["staff_posts"]), (3, [4, 5], [6]))

    def test_quiet_thread_stays_fixed(self):
        fetch = dated_forum(["2026-12-09", "2026-12-09", "2026-12-10"], {3})
        res, ok = forum.recheck([FIXED], forum.dt.date(2026, 12, 12), fetch)
        self.assertTrue(ok)
        self.assertEqual(len(res), 1)

    def test_no_fix_post_counts_replies_from_fixed_date(self):
        fetch = dated_forum(["2026-12-08", "2026-12-09", "2026-12-10"])
        res, ok = forum.recheck([FIXED], forum.dt.date(2026, 12, 10), fetch)
        self.assertFalse(ok)
        self.assertEqual(res[0]["user_posts"], [3])

    def test_only_recent_forum_fixed_entries_are_due(self):
        today = forum.dt.date(2026, 12, 12)
        x_src = dict(FIXED, id="x", source="https://x.com/i/status/1")
        old = dict(FIXED, id="old", fixed_date="2026-12-09")
        still_open = dict(FIXED, id="open", state="open")
        no_date = {k: v for k, v in dict(FIXED, id="nodate").items() if k != "fixed_date"}
        got = [x["id"] for x in forum.due([FIXED, x_src, old, still_open, no_date], today)]
        self.assertEqual(got, ["forum-1", "nodate"])

    def test_unread_posts_fail_the_recheck(self):
        posts = [{"id": 1, "post_number": 1, "created_at": "2026-12-09T00:00:00Z"}]
        fetch = lambda url: {"post_stream": {"posts": posts, "stream": [1, 2]}} if url.endswith(".json") and "posts.json" not in url \
            else {"post_stream": {"posts": []}}
        res, ok = forum.recheck([FIXED], forum.dt.date(2026, 12, 11), fetch)
        self.assertFalse(ok)
        self.assertEqual((res[0]["posts_read"], res[0]["posts_total"]), (1, 2))

    def test_live_data_has_none_due_without_a_read(self):
        self.assertEqual(forum.recheck([], forum.dt.date(2026, 12, 15), None), ([], True))


if __name__ == "__main__":
    unittest.main()

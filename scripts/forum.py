#!/usr/bin/env python3
"""Forum helper for known-issue sources. Standard library only; reads public JSON, no login.

Usage:
  forum.py staff <thread-url> [...]   does any reply carry the forum's staff flag? reads every post (exit 1 if not)
  forum.py feed                       the grok-bot tag feed: newest topics, one per line (the morning scan reads it)
  forum.py recheck [YYYY-MM-DD]       48 h recheck: forum-sourced fixed entries in data/issues.json fixed within the
                                      last 2 days; lists posts after the staff fix post (exit 1 if any: Verify reads
                                      the thread before the entry stays fixed). The morning scan runs it before the feed.

forum.cursor.com runs Discourse. /t/<id>.json returns the first 20 posts plus a stream of every post id;
/t/<id>/posts.json?post_ids[]=... fetches the rest. Each post has staff, moderator and admin flags the forum
sets, not the poster (r-verify-2026-12-03-forum-staff-flag). Only the link and the flag are kept, no usernames.

The recheck exists because forum-180338 went out as fixed on Dec 10 (#270) on one staff post and was back to
open on Dec 11 (#274): users kept reporting it and staff said it was not fixed yet.
"""
import datetime as dt, json, re, sys, urllib.parse, urllib.request
from pathlib import Path

ISSUES = Path(__file__).resolve().parent.parent / "data" / "issues.json"
RECHECK_DAYS = 2

BASE = "https://forum.cursor.com"
FEED = BASE + "/tag/grok-bot/l/latest.json"
CHUNK = 20


def fetch_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "slopworks-forumcheck", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def thread_id(url):
    u = urllib.parse.urlparse(url)
    m = re.fullmatch(r"/t/(?:[a-z0-9-]+/)?(\d+)", u.path)
    if u.scheme != "https" or (u.hostname or "").lower() != "forum.cursor.com" or not m:
        raise ValueError(f"not a forum.cursor.com thread URL: {url}")
    return m.group(1)


def is_staff(post):
    return bool(post.get("staff") or post.get("moderator") or post.get("admin"))


def thread_posts(url, fetch=fetch_json):
    """Every post of the thread (first 20 from /t/<id>.json, the rest in chunks), plus the stream length."""
    tid = thread_id(url)
    topic = fetch(f"{BASE}/t/{tid}.json")
    stream = topic.get("post_stream", {})
    posts = list(stream.get("posts", []))
    seen = {p.get("id") for p in posts}
    rest = [i for i in stream.get("stream", []) if i not in seen]
    for n in range(0, len(rest), CHUNK):
        q = urllib.parse.urlencode([("post_ids[]", i) for i in rest[n:n + CHUNK]])
        posts += fetch(f"{BASE}/t/{tid}/posts.json?{q}").get("post_stream", {}).get("posts", [])
    total = len(stream.get("stream", [])) or len(posts)
    return posts, total


def staff_reply(url, fetch=fetch_json):
    """Read every post of the thread; a staff reply is any post after the first with a forum-set staff flag."""
    posts, total = thread_posts(url, fetch)
    replies = [p for p in posts if p.get("post_number", 0) > 1 and is_staff(p)]
    return {"url": url, "staff_reply": bool(replies), "posts_read": len(posts), "posts_total": total}


def is_forum(url):
    try:
        thread_id(url or "")
        return True
    except ValueError:
        return False


def due(issues, today):
    """Fixed entries with a forum thread source whose fixed_date is within RECHECK_DAYS of today."""
    out = []
    for x in issues:
        if x.get("state") != "fixed" or not is_forum(x.get("source")):
            continue
        try:
            fixed = dt.date.fromisoformat(x.get("fixed_date") or "")
        except ValueError:
            out.append(x)  # fixed with no readable date: always recheck
            continue
        if 0 <= (today - fixed).days <= RECHECK_DAYS:
            out.append(x)
    return out


def after_fix(entry, fetch=fetch_json):
    """Posts after the staff fix post: the last staff reply on or before fixed_date (by its UTC day). With no
    such post, every reply from fixed_date on counts. Returns counts and post numbers only, no usernames."""
    posts, total = thread_posts(entry["source"], fetch)
    read = len(posts)
    posts = sorted((p for p in posts if p.get("post_number", 0) > 1), key=lambda p: p["post_number"])
    fixed = entry.get("fixed_date") or ""
    base = 1
    for p in posts:
        if is_staff(p) and fixed and (p.get("created_at") or "")[:10] <= fixed:
            base = p["post_number"]
    if base == 1 and fixed:
        new = [p for p in posts if (p.get("created_at") or "")[:10] >= fixed]
    else:
        new = [p for p in posts if p["post_number"] > base]
    return {"id": entry.get("id"), "url": entry["source"], "fix_post": base,
            "user_posts": [p["post_number"] for p in new if not is_staff(p)],
            "staff_posts": [p["post_number"] for p in new if is_staff(p)],
            "posts_read": read, "posts_total": total}


def recheck(issues, today, fetch=fetch_json):
    """Returns (results, ok). ok is False when any due entry has posts after its fix post or was not read in full."""
    res = [after_fix(x, fetch) for x in due(issues, today)]
    ok = all(not r["user_posts"] and not r["staff_posts"] and r["posts_read"] >= r["posts_total"] for r in res)
    return res, ok


def feed(fetch=fetch_json):
    topics = fetch(FEED).get("topic_list", {}).get("topics", [])
    return [{"id": t["id"], "created": (t.get("created_at") or "")[:10], "title": t.get("title", ""),
             "url": f"{BASE}/t/{t.get('slug', 'topic')}/{t['id']}"} for t in topics]


def main(argv):
    if argv[:1] == ["staff"] and argv[1:]:
        ok = True
        for url in argv[1:]:
            r = staff_reply(url)
            ok &= r["staff_reply"] and r["posts_read"] >= r["posts_total"]
            print(f"{url}: staff reply {'yes' if r['staff_reply'] else 'no'} ({r['posts_read']} of {r['posts_total']} posts read)")
        return 0 if ok else 1
    if argv == ["feed"]:
        for t in feed():
            print(f"{t['created']}  {t['url']}  {t['title']}")
        return 0
    if argv[:1] == ["recheck"] and len(argv) <= 2:
        today = dt.date.fromisoformat(argv[1]) if argv[1:] else dt.date.today()
        res, ok = recheck(json.loads(ISSUES.read_text()), today)
        for r in res:
            print(f"{r['id']} {r['url']}: after fix post #{r['fix_post']}: {len(r['user_posts'])} user, "
                  f"{len(r['staff_posts'])} staff posts ({r['posts_read']} of {r['posts_total']} read)")
        print(f"recheck: {len(res)} fixed forum entr{'y' if len(res) == 1 else 'ies'} due; "
              + ("nothing new" if ok else "read the thread before it stays fixed"))
        return 0 if ok else 1
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

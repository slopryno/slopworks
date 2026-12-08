#!/usr/bin/env python3
"""Forum helper for known-issue sources. Standard library only; reads public JSON, no login.

Usage:
  forum.py staff <thread-url> [...]   does any reply carry the forum's staff flag? reads every post (exit 1 if not)
  forum.py feed                       the grok-bot tag feed: newest topics, one per line (the morning scan reads it)

forum.cursor.com runs Discourse. /t/<id>.json returns the first 20 posts plus a stream of every post id;
/t/<id>/posts.json?post_ids[]=... fetches the rest. Each post has staff, moderator and admin flags the forum
sets, not the poster (r-verify-2026-12-03-forum-staff-flag). Only the link and the flag are kept, no usernames.
"""
import json, re, sys, urllib.parse, urllib.request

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


def staff_reply(url, fetch=fetch_json):
    """Read every post of the thread; a staff reply is any post after the first with a forum-set staff flag."""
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
    replies = [p for p in posts if p.get("post_number", 0) > 1 and is_staff(p)]
    return {"url": url, "staff_reply": bool(replies), "posts_read": len(posts), "posts_total": total}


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
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

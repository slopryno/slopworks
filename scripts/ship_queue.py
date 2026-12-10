#!/usr/bin/env python3
"""Order a ship queue cheap and high-value first and say what fits under the weekly usage guard.

Usage: python3 scripts/ship_queue.py QUEUE_FILE --usage 75.3 [--guard 80]

QUEUE_FILE is any text file with numbered items ("6. ..."); keep it outside the repo. Each item carries
one tag group in square brackets, fields split by ";":

    6. [cost: S; value: H] **Usage-aware queue** - text

cost S/M/L (rough weekly-usage share, COST_PCT), value H/M/L. An item that adds a Grok Bot routine
also carries "routine: new" and the routine cost bar: "interval: <30m|1h|hourly|daily|2d>" or
"filter: <named subscription filter>", plus "fires/day: <n>" and "usage: <short note>". A sub-hourly
interval with no filter is flagged: redesign or drop it. Stdlib only; exit 1 when a routine is flagged.
"""
import argparse
import re
import sys

COST_PCT = {"S": 1.0, "M": 2.5, "L": 5.0}   # rough weekly-usage points one item spends
VALUE_PTS = {"H": 3, "M": 2, "L": 1}
ITEM = re.compile(r"^\s*(\d+[a-z]?)\.\s+(.*)$")
TAGS = re.compile(r"\[([^\]]*\bcost\s*:[^\]]*)\]", re.I)
TITLE = re.compile(r"\*\*(.+?)\*\*")


def parse(text):
    """Numbered items in file order: {n, title, cost, value, tags, line}."""
    items = []
    for line in text.splitlines():
        m = ITEM.match(line)
        if not m:
            continue
        n, rest = m.groups()
        tags = {}
        t = TAGS.search(rest)
        if t:
            for part in t.group(1).split(";"):
                k, _, v = part.partition(":")
                if k.strip():
                    tags[k.strip().lower()] = v.strip()
        cost = tags.get("cost", "").upper() or None
        value = tags.get("value", "").upper() or None
        title = TITLE.search(rest)
        items.append({"n": n, "title": title.group(1) if title else rest[:60], "line": rest, "tags": tags,
                      "cost": cost if cost in COST_PCT else None, "value": value if value in VALUE_PTS else None})
    return items


def order(items):
    """Tagged items by value per cost, best first (ties keep file order); untagged items last."""
    tagged = [i for i in items if i["cost"] and i["value"]]
    rest = [i for i in items if not (i["cost"] and i["value"])]
    tagged.sort(key=lambda i: -VALUE_PTS[i["value"]] / COST_PCT[i["cost"]])  # stable sort
    return tagged + rest


def plan(items, usage, guard=80.0):
    """Walk the ordered queue spending headroom (guard - usage); an item fits if its cost leaves usage at or under the guard."""
    left = guard - usage
    out = {"fits": [], "waits": [], "untagged": [], "headroom": max(left, 0.0)}
    for i in order(items):
        if not (i["cost"] and i["value"]):
            out["untagged"].append(i)
        elif COST_PCT[i["cost"]] <= left:
            out["fits"].append(i)
            left -= COST_PCT[i["cost"]]
        else:
            out["waits"].append(i)
    return out


def interval_minutes(text):
    """'30m', '1h', 'hourly', 'daily', '2d' to minutes; None when it is not an interval."""
    s = (text or "").strip().lower()
    named = {"hourly": 60, "daily": 1440, "weekly": 10080}
    if s in named:
        return named[s]
    m = re.fullmatch(r"(\d+)\s*(m|min|h|hr|d)", s)
    return int(m.group(1)) * {"m": 1, "min": 1, "h": 60, "hr": 60, "d": 1440}[m.group(2)] if m else None


def routine_errors(item):
    """The routine cost bar: a new routine needs interval (hourly or longer) or a named filter, fires/day and a usage note."""
    t = item["tags"]
    if t.get("routine", "").lower() != "new":
        return []
    errs = []
    mins = interval_minutes(t.get("interval"))
    if t.get("filter"):
        pass
    elif mins is None:
        errs.append("needs 'interval:' (hourly or longer) or a named 'filter:'")
    elif mins < 60:
        errs.append(f"sub-hourly interval ({t['interval']}) with no named filter: redesign or drop")
    if not re.search(r"\d", t.get("fires/day", "")):
        errs.append("needs 'fires/day:' (expected fires per day)")
    if not t.get("usage"):
        errs.append("needs a short 'usage:' note")
    return [f"item {item['n']} ({item['title']}): {e}" for e in errs]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("file")
    ap.add_argument("--usage", type=float, required=True, help="current weekly usage, percent")
    ap.add_argument("--guard", type=float, default=80.0, help="usage guard, percent (default 80)")
    a = ap.parse_args(argv)
    with open(a.file) as f:
        items = parse(f.read())
    res = plan(items, a.usage, a.guard)
    print(f"usage {a.usage:g}% of guard {a.guard:g}%: headroom {res['headroom']:g} points")
    for label, key in (("fits", "fits"), ("waits (over the guard)", "waits"), ("untagged (add cost and value)", "untagged")):
        for i in res[key]:
            print(f"{label}: {i['n']}. {i['title']} [cost {i['cost'] or '?'}, value {i['value'] or '?'}]")
    errs = [e for i in items for e in routine_errors(i)]
    for e in errs:
        print(f"FLAG: {e}")
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())

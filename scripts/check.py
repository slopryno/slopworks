#!/usr/bin/env python3
"""Slopworks CI checks. Standard library only (free tier, fast, no dependencies).

Usage:
  check.py repo              schema, IDs, sources, secrets, PII, files, a11y, page weight, schedule
  check.py paths             bot/data-* branches may only touch data/ and site/
  check.py review-gate       role sign-offs on the PR (needs PR context in env)
  check.py guardrail-gate    flags changes that loosen safety checks (needs PR context in env)
  check.py ceo-label         ceo-approved only with Ryno's quoted yes (EA rule; needs PR or push context in env)
"""
import html.parser, json, os, re, subprocess, sys, urllib.parse, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PATTERNS = json.loads((ROOT / "scripts/patterns.json").read_text())
ALLOW = json.loads((ROOT / "data/schema/allowed_handles.json").read_text())
ALLOWED_HANDLES = {h.lower() for h in ALLOW["handles"]}
ALLOWED_EMAILS = {e.lower() for e in ALLOW["emails"]}
CSS_AT_RULES = {"media", "font", "keyframes", "import", "supports", "charset", "page", "layer", "container", "namespace"}
CSS_AT_RULES |= {"view-transition"}
SOURCE_HOSTS = ("x.com", "github.com", "grokbot.com", "grok.com", "x.ai")
# Forum threads count only for reported known issues with a staff reply (Ryno's yes, Dec 2 2026 7:00 AM ET; data PRs
# record staff_reply after scripts/forum.py reads every post). Added on its own line so the original list stays untouched.
SOURCE_HOSTS += ("forum.cursor.com",)
FORUM_HOST = "forum.cursor.com"
FORUM_THREAD = re.compile(r"/t/(?:[a-z0-9-]+/)?\d+")
DATA_FILES = ["updates", "issues", "runs", "chat", "design_backlog", "state", "schedule"]
DATA_FILES += ["standup", "ideas"]
DATA_FILES += ["wins"]
DATA_FILES += ["research"]
DATA_FILES += ["alumni"]
DATA_FILES += ["arena", "cases", "challenges"]  # showcase data (i22), added in sprint PR 8
DATA_FILES += ["aars"]  # same-day after-action reviews (Ryno, 2026-10-17)
DATA_FILES += ["usage"]  # usage ledger (#148 item 2): one row per run, written by bot.py usage
ALIASES = {"verify": "Lens", "scout": "Sketch", "publish": "Forge", "privacy": "Shield"}
ALIASES["ea"] = "Assistant"  # the Executive Assistant (Ryno 2026-10-19 5:28 PM ET)


# ---------- schema ----------
def load_schema(name):
    return json.loads((ROOT / f"data/schema/{name}.schema.json").read_text())


def validate(value, schema, path="$"):
    errs = []
    t = schema.get("type")
    types = {"object": dict, "array": list, "string": str, "integer": int, "boolean": bool, "null": type(None)}
    if t:
        allowed = t if isinstance(t, list) else [t]
        if not any(isinstance(value, types[x]) and not (x == "integer" and isinstance(value, bool)) for x in allowed):
            return [f"{path}: expected {t}"]
    if "enum" in schema and value not in schema["enum"]:
        errs.append(f"{path}: {value!r} not in {schema['enum']}")
    if isinstance(value, str):
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errs.append(f"{path}: {value!r} does not match {schema['pattern']}")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            errs.append(f"{path}: longer than {schema['maxLength']}")
    if isinstance(value, dict):
        props = schema.get("properties", {})
        for k in schema.get("required", []):
            if k not in value:
                errs.append(f"{path}: missing {k}")
        for k, v in value.items():
            if k in props:
                errs += validate(v, props[k], f"{path}.{k}")
            elif schema.get("additionalProperties") is False:
                errs.append(f"{path}: unexpected field {k}")
    if isinstance(value, list) and "items" in schema:
        for i, v in enumerate(value):
            errs += validate(v, schema["items"], f"{path}[{i}]")
    return errs


def duplicate_ids(entries):
    seen, dups = set(), []
    for e in entries:
        if e.get("id") in seen:
            dups.append(e.get("id"))
        seen.add(e.get("id"))
    return dups


def bad_source(url):
    u = urllib.parse.urlparse(url)
    if u.scheme != "https":
        return "must be https"
    if u.query or u.fragment:
        return "no query strings or fragments (tracking)"
    host = (u.hostname or "").lower()
    if not any(host == h or host.endswith("." + h) for h in SOURCE_HOSTS):
        return f"host {host} is not an allowed public source"
    if host == "x.com" and not re.fullmatch(r"/[A-Za-z0-9_]{1,15}/status/\d+", u.path):
        return "x.com source must be a post URL"
    if host == FORUM_HOST and not FORUM_THREAD.fullmatch(u.path):
        return "forum.cursor.com source must be a thread URL (/t/<slug>/<id>)"
    return ""


def forum_source_errors(name, entry, key):
    """A forum thread is a source only for a reported known issue whose staff reply scripts/forum.py has confirmed."""
    url = entry.get(key) or ""
    if (urllib.parse.urlparse(url).hostname or "").lower() != FORUM_HOST:
        return []
    where = f"data/{name}.json {entry.get('id')}: {key}"
    if name != "issues" or key != "source":
        return [f"{where} forum threads only source a known issue's source, not {name} {key}"]
    if entry.get("status") != "reported":
        return [f"{where} a forum thread only supports status reported, not {entry.get('status')}"]
    if entry.get("staff_reply") is not True:
        return [f"{where} forum thread needs staff_reply: true (run scripts/forum.py staff <url>)"]
    return []


def live_link_errors(urls):
    """Network check for non-X sources (X blocks automated fetches; its URLs are format-checked)."""
    errs = []
    for url in sorted(set(urls)):
        if urllib.parse.urlparse(url).hostname == "x.com":
            continue
        try:
            req = urllib.request.Request(url, method="GET", headers={"User-Agent": "slopworks-linkcheck"})
            urllib.request.urlopen(req, timeout=15)
        except urllib.error.HTTPError as e:
            if e.code in (404, 410):
                errs.append(f"dead source ({e.code}): {url}")
        except Exception as e:  # network hiccup: warn, don't fail
            print(f"warning: could not reach {url}: {e}")
    return errs


def forum_live_errors(urls):
    """LINKCHECK only: re-read each forum thread and fail if no reply carries the forum's staff flag any more."""
    import forum
    errs = []
    for url in sorted(set(urls)):
        if (urllib.parse.urlparse(url).hostname or "").lower() != FORUM_HOST:
            continue
        try:
            if not forum.staff_reply(url)["staff_reply"]:
                errs.append(f"forum thread has no staff reply: {url}")
        except Exception as e:  # network hiccup: warn, don't fail (same as live_link_errors)
            print(f"warning: could not read forum thread {url}: {e}")
    return errs


# ---------- standup pitches and idea log ----------
DECIDED = {"yes", "no", "later", "vetoed", "needs-ceo", "shipped"}


def idea_errors(ideas):
    """Rules from plans/tracker.md: Coordinator decides, only Shield vetoes, 2+ strong objections go to the CEO."""
    errs = []
    for i in ideas:
        n, st = i.get("id"), i.get("state")
        if st in DECIDED and not (i.get("decided") and i.get("reason") and i.get("decided_by")):
            errs.append(f"idea {n}: a {st} decision needs decided, decided_by, and reason")
        if st == "vetoed" and i.get("decided_by") != "Shield":
            errs.append(f"idea {n}: only Shield can veto")
        if st in ("yes", "no", "later") and i.get("decided_by") != "Coordinator" and i.get("source") != "ceo":
            errs.append(f"idea {n}: only Coordinator decides yes/no/later")
        strong = {c["role"] for c in i.get("comments", []) if c.get("stance") == "oppose" and c.get("strong") and c["role"] != "Coordinator"}
        if st in ("yes", "no", "later") and len(strong) >= 2:
            errs.append(f"idea {n}: {len(strong)} roles strongly disagree, so it must be needs-ceo")
        if i.get("repitch_of") and not i.get("evidence"):
            errs.append(f"idea {n}: a re-pitch needs new evidence")
        errs += ceo_pitch_errors(i)
        errs += decision_errors(i)
    return errs


SCORE_KEYS = ("impact", "evidence", "fit", "effort", "risk", "reversibility")
MIN_EVIDENCE, MAX_RISK = 2, 4


def priority(s):
    """Priority = (Impact x Evidence x Fit) / (Effort x Risk), each scored 1-5."""
    return round(s["impact"] * s["evidence"] * s["fit"] / (s["effort"] * s["risk"]), 2)


def decision_errors(i):
    """Decision record gates for team pitches: scored, checked by Librarian, acceptance criteria set before building,
    security overrides any score, Critic only advises, Trial verifies, uncertain ideas need a passing experiment."""
    n, st, errs = i.get("id"), i.get("state"), []
    s = i.get("scores")
    if s and any(not isinstance(s.get(k), int) or not 1 <= s[k] <= 5 for k in SCORE_KEYS):
        errs.append(f"idea {n}: scores must be 1-5 for {', '.join(SCORE_KEYS)}")
        s = None
    if i.get("challenge") and i["challenge"].get("by") != "Critic":
        errs.append(f"idea {n}: challenge reports come from Critic")
    if i.get("source") == "ceo" or st not in ("yes", "shipped"):
        return errs
    if not s:
        errs.append(f"idea {n}: a yes needs Coordinator's 1-5 scores")
    else:
        if s["evidence"] < MIN_EVIDENCE:
            errs.append(f"idea {n}: evidence score below the minimum ({MIN_EVIDENCE})")
        if s["risk"] > MAX_RISK:
            errs.append(f"idea {n}: risk score above the maximum ({MAX_RISK})")
    if not i.get("librarian_checked"):
        errs.append(f"idea {n}: Librarian must check duplicates and prior work first")
    if not i.get("acceptance_criteria"):
        errs.append(f"idea {n}: set acceptance criteria before building")
    if any(c.get("role") == "Shield" and c.get("stance") == "oppose" for c in i.get("comments", [])):
        errs.append(f"idea {n}: Shield opposes on security, which overrides any score")
    if st == "shipped":
        if i.get("acceptance_verified_by") != "Trial" or not i.get("shipped"):
            errs.append(f"idea {n}: shipped needs what shipped and Trial's acceptance check")
        if s and s["evidence"] < 4 and i.get("experiment_result") != "pass":
            errs.append(f"idea {n}: uncertain (evidence < 4), so it needs a passing experiment before building")
    return errs


def ceo_pitch_errors(i):
    """CEO pitches: the team only advises and Ryno decides, except a unanimous yes, which goes straight into the next sprint."""
    n, st, ceo = i.get("id"), i.get("state"), i.get("source") == "ceo"
    errs = []
    if (i.get("by") == "CEO") != ceo:
        errs.append(f"idea {n}: by CEO and source ceo go together")
    if not ceo:
        return errs
    if st == "vetoed":
        errs.append(f"idea {n}: CEO pitches can't be vetoed; Shield advises and Ryno decides")
    if st in ("advised", "yes", "no", "later") and i.get("decided_by") != "CEO":
        if not all(i.get(k) for k in ("recommendation", "pros", "cons", "target_sprint")) or not i.get("comments"):
            errs.append(f"idea {n}: the huddle report needs comments, recommendation, pros, cons, and target_sprint")
    if st in ("yes", "no", "later") and i.get("decided_by") != "CEO":
        roles = {c["role"] for c in i.get("comments", [])}
        unanimous = st == "yes" and i.get("decided_by") == "Coordinator" and i.get("recommendation") == "yes" \
            and len(roles) >= 2 and all(c.get("stance") == "support" for c in i.get("comments", []))
        if not unanimous:
            errs.append(f"idea {n}: only Ryno decides a CEO pitch, unless the team is unanimous in favor (2+ roles, all support)")
    return errs


def chat_errors(chat, ideas=None):
    """Threads are flat: a reply points at an earlier root message. Times are HH:MM ET."""
    errs, seen = [], {}
    idea_ids = {i["id"] for i in ideas} if ideas is not None else None
    for c in chat:
        r = c.get("reply_to")
        if r is not None:
            if r == c.get("id"):
                errs.append(f"chat {c.get('id')}: can't reply to itself")
            elif r not in seen:
                errs.append(f"chat {c.get('id')}: reply_to {r} isn't an earlier message")
            elif seen[r].get("reply_to"):
                errs.append(f"chat {c.get('id')}: reply to the thread root, not to a reply")
        t = c.get("time")
        if t is not None and not (re.fullmatch(r"\d{2}:\d{2}", t) and int(t[:2]) < 24 and int(t[3:]) < 60):
            errs.append(f"chat {c.get('id')}: time must be HH:MM (ET)")
        if c.get("idea") and idea_ids is not None and c["idea"] not in idea_ids:
            errs.append(f"chat {c.get('id')}: idea {c['idea']} isn't in data/ideas.json")
        seen[c.get("id")] = c
    return errs


def research_errors(notes, schedule, ideas):
    """Standard research reports: facts kept apart from inferences, 1-5 fetched public web pages (no X reads),
    rotation reports on the role's day, proposals carry the full report, demand claims stay hypothesis without real feedback."""
    import datetime
    days = {r["role"]: d["day"] for d in schedule.get("research", []) for r in d["roles"]}
    idea_ids = {i["id"] for i in ideas}
    errs = []
    for n in notes:
        k = f"research {n.get('id')}"
        src = n.get("evidence", [])
        if not 1 <= len(src) <= 5:
            errs.append(f"{k}: needs 1-5 evidence URLs that were actually fetched")
        for u in src:
            host = (urllib.parse.urlparse(u).hostname or "").lower()
            if not u.startswith("https://"):
                errs.append(f"{k}: evidence must be https: {u}")
            if host in ("x.com", "twitter.com") or host.endswith((".x.com", ".twitter.com")):
                errs.append(f"{k}: research uses web pages only, no X reads: {u}")
        if n.get("kind", "rotation") == "rotation":
            try:
                wd = datetime.date.fromisoformat(n.get("date", "")).strftime("%A")
                if days.get(n.get("role")) != wd:
                    errs.append(f"{k}: {n.get('role')} researches on {days.get(n.get('role'), 'no day')}, not {wd}")
            except ValueError:
                errs.append(f"{k}: bad date")
        if n.get("status") == "verified" and not n.get("facts"):
            errs.append(f"{k}: a verified report lists its facts (separate from inferences)")
        if n.get("outcome") == "proposal":
            missing = [f for f in ("existing_work", "opportunity", "alternatives", "effort", "risks", "experiment", "success_metric", "recommendation") if not n.get(f)]
            if missing:
                errs.append(f"{k}: a proposal needs {', '.join(missing)}")
        if n.get("role") == "Advocate" and n.get("status") not in ("hypothesis", "disproved", "stale") and not n.get("reader_feedback"):
            errs.append(f"{k}: demand claims stay hypothesis until real reader feedback exists")
        if not n.get("fresh_until") and n.get("status") != "stale":
            errs.append(f"{k}: set fresh_until (or mark it stale)")
        if n.get("pitch") and n["pitch"] not in idea_ids:
            errs.append(f"{k}: pitch {n['pitch']} isn't in data/ideas.json")
    return errs


def alumni_errors(alumni, schedule, active_bots=None):
    """Offboarded roles: no active bot file, no rotation slot. History stays, archived under bots/alumni/."""
    if active_bots is None:
        active_bots = [f.stem for f in (ROOT / "bots").glob("*.md")]
    rot = {r["role"].lower() for d in schedule.get("research", []) for r in d["roles"]}
    errs = []
    for a in alumni:
        r = a["role"].lower()
        if r in active_bots:
            errs.append(f"offboarded role {a['role']}: move bots/{r}.md to bots/alumni/ (archive, don't delete)")
        if r in rot:
            errs.append(f"offboarded role {a['role']}: still in the research rotation")
        if not a.get("successor"):
            errs.append(f"offboarded role {a['role']}: open work needs a successor")
    return errs


EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF]")


def x_draft_errors(text):
    """Ryno's style for X drafts. Bots never post; drafts go to Ryno in the run report."""
    errs = []
    if text != text.lower():
        errs.append("use lowercase")
    if re.search(r"(^|\s)#\w", text):
        errs.append("no hashtags")
    if len(EMOJI.findall(text)) > 1:
        errs.append("at most one emoji")
    if "slopryno.com" not in text:
        errs.append("link the site")
    if len(text) > 280:
        errs.append("over 280 characters")
    return errs


# ---------- scans ----------
def secret_hits(text):
    hits = []
    for name, pat in PATTERNS["secrets"].items():
        for m in re.finditer(pat, text):
            if name == "high_entropy" and not (re.search(r"\d", m.group()) and re.search(r"[A-Z]", m.group()) and re.search(r"[a-z]", m.group())):
                continue
            hits.append((name, m.group()[:12] + "…"))
    return hits


def pii_hits(text):
    hits = []
    for m in re.finditer(PATTERNS["pii"]["email"], text):
        if m.group().lower() not in ALLOWED_EMAILS:
            hits.append(("email", m.group()))
    for m in re.finditer(PATTERNS["pii"]["phone"], text):
        hits.append(("phone", m.group()))
    for m in re.finditer(PATTERNS["pii"]["handle"], text):
        h = m.group(1).lower()
        # The handle regex stops at a hyphen, so @view-transition is scanned as @view.
        tail = re.match(r"(?:-[A-Za-z0-9]+)+", text[m.end():])
        if tail and (h + tail.group(0).lower()) in CSS_AT_RULES:
            continue
        if h in CSS_AT_RULES or h in ALLOWED_HANDLES:
            continue
        if any(m.start() >= e.start() and m.end() <= e.end() for e in re.finditer(PATTERNS["pii"]["email"], text)):
            continue
        hits.append(("handle", m.group()))
    for m in re.finditer(PATTERNS["pii"]["x_url_handle"], text):
        if m.group(1).lower() not in ALLOWED_HANDLES | {"i"}:
            hits.append(("x_url_handle", m.group()))
    return hits


def _blocked_coauthor_needles():
    """Identities that must never appear on a Co-authored-by trailer.

    Built from parts so the full name/email strings are not stored as literals in the tree
    (Ryno, 2026-10-30 ~3:28 AM ET, t283u).
    """
    person_name = "Ryan" + " " + "Willis"
    person_email = "ryan.willis.it" + "@" + "gmail.com"
    model_name = "Claude" + " " + "Opus" + " " + "5.5"
    anth_mail = "noreply@" + "anthropic.com"
    return (
        person_name.lower(),
        person_email.lower(),
        model_name.lower(),
        anth_mail.lower(),
        "anthropic.com",
    )


_COAUTHOR_LINE = re.compile(r"(?im)^[ \t]*co-authored-by:[ \t]*(.+?)[ \t]*$")


def scrub_coauthor_trailers(text):
    """Drop every Co-authored-by line (team policy: no trailers of any kind).

    Blocked personal / anthropic identities (see _blocked_coauthor_needles) stay documented for
    the history-scrub / Support-purge trail; the scrub itself removes all trailer lines.
    """
    if not text:
        return text
    out = []
    for line in text.splitlines(keepends=True):
        if _COAUTHOR_LINE.match(line.rstrip("\r\n")):
            continue
        out.append(line)
    return "".join(out)


def coauthor_trailer_hits(text):
    """Return a hit marker for every Co-authored-by trailer line in text."""
    if not text:
        return []
    return ["coauthor-trailer" for _ in _COAUTHOR_LINE.finditer(text)]


def coauthor_text_errors(text, where):
    return [f"{where}: Co-authored-by trailer is not allowed; remove it"
            for _ in coauthor_trailer_hits(text)]


# ---------- empirical proof (CLAUDE.md "Empirical proof"; SHIP queue item 5): additions only ----------
# A PR whose title or body claims a speedup, a slowdown or a perf fix must carry repeated-run numbers:
# a "Baseline:" line and a "Runs:" (or "After:") line with at least 3 numbers each, and a "Spread:" line.
# #241 reported one run per side on the 8-core box; CI then got slower (#242). One run is not proof.
PROOF_MIN_RUNS = 3
_PROOF_ALWAYS = re.compile(
    r"\bspeed[- ]?ups?\b|\bsped up\b|\bspeeds? up\b"
    r"|\bperf(?:ormance)?[- ](?:fix(?:es|ed)?|regressions?|improvements?|wins?)\b"
    r"|\b\d+(?:\.\d+)?\s*(?:x|\u00d7|%)\s*(?:faster|slower)\b", re.I)
_PROOF_WORD = re.compile(r"\b(?:faster|slower|slow[- ]?downs?|slows? down)\b", re.I)
_PROOF_CONTEXT = re.compile(
    r"\b(?:ci|tests?|suite|builds?|preflight|page ?loads?|load times?|run ?times?|runtimes?|latency"
    r"|audit|query|queries|render(?:s|ing)?|steps?|seconds?|ms|\d+(?:\.\d+)?\s*s)\b", re.I)
_PROOF_TEMPO = re.compile(r"\btempo\b|\bAARs?\b|\btrips?\b|\blift(?:s|ed|ing)? the slowdown\b|\blift-slowdown\b", re.I)
_PROOF_NUM = re.compile(r"(?<![\w.])\d+(?:\.\d+)?")


def perf_claims(text):
    """Return the phrases in text that claim a speedup, a slowdown or a perf fix (tempo slowdowns are not perf)."""
    hits = []
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", text or ""):
        hits += [m.group(0) for m in _PROOF_ALWAYS.finditer(sentence)]
        if _PROOF_TEMPO.search(sentence):
            continue
        if _PROOF_CONTEXT.search(sentence):
            hits += [m.group(0) for m in _PROOF_WORD.finditer(sentence)]
    return hits


def _proof_numbers(body, labels):
    best = 0
    for m in re.finditer(rf"^[\s*_>-]*(?:{labels})[*_]*\s*:(.*)$", body or "", re.M | re.I):
        best = max(best, len(_PROOF_NUM.findall(m.group(1))))
    return best


def perf_proof_errors(title, body, where="PR"):
    """A perf claim in the title or body needs Baseline/Runs lines with >= 3 numbers each and a Spread line."""
    claims = perf_claims(title) + perf_claims(body)
    if not claims:
        return []
    errs = []
    if _proof_numbers(body, "baseline") < PROOF_MIN_RUNS:
        errs.append(f"a 'Baseline:' line with at least {PROOF_MIN_RUNS} run numbers")
    if _proof_numbers(body, "runs|after") < PROOF_MIN_RUNS:
        errs.append(f"a 'Runs:' (or 'After:') line with at least {PROOF_MIN_RUNS} run numbers")
    if _proof_numbers(body, "spread") < 1:
        errs.append("a 'Spread:' line with the range or deviation")
    if not errs:
        return []
    return [f"{where}: claims {claims[0]!r} without repeated-run proof (CLAUDE.md Empirical proof); add "
            + "; ".join(errs)]


# ---------- PR body lines and Shield's brand line (W7 /no-prose audit, 2026-12-10): rules that were prose only ----------
# CLAUDE.md Team and PRs: every PR body carries **You see**, **Verify live** and **Weight** lines (the PR template).
# bots/shield.md Brand check: a change to the favicon/header mark or docs/brand.md needs Shield's "Brand checked:" line.
# Both apply to PRs opened from RULES_SINCE on, so the earlier PRs that predate the checks stay legal
# (calibrated on all 270 PRs: #250-#270 already pass; 210 older bodies lack a line, and #138 predates the brand line).
RULES_SINCE = "2026-12-10T15:30:00Z"  # 10:30 AM ET, Dec 10, 2026 (GitHub created_at is UTC)
BODY_LINES = ("You see", "Verify live", "Weight")
BRAND_PATHS = ("site/assets/favicon.svg", "docs/brand.md")  # favicon.svg is also the header mark (docs/brand.md)


def _rule_applies(created_at):
    """A PR with no created_at is checked (fail closed); one opened before RULES_SINCE is not."""
    return not created_at or created_at >= RULES_SINCE


def _labelled_lines(text):
    """Each line with markdown emphasis, list and quote marks stripped, so '- **You see:** x' reads 'You see: x'."""
    return [re.sub(r"[*_\x60]", "", l).lstrip(" \t>-") for l in (text or "").splitlines()]


def body_line_errors(body, created_at=None, where="PR"):
    """The PR body needs a non-empty You see, Verify live and Weight line (CLAUDE.md Team and PRs)."""
    if not _rule_applies(created_at):
        return []
    lines = _labelled_lines(body)
    missing = [k for k in BODY_LINES if not any(re.match(rf"{re.escape(k)}\s*:\s*\S", l, re.I) for l in lines)]
    if not missing:
        return []
    return [f"{where}: body needs " + ", ".join(f"a '{k}:' line" for k in missing)
            + " with what changes (CLAUDE.md Team and PRs; write 'nothing visible' or 'no page change' when that is the answer)"]


def brand_check_errors(paths, comments, created_at=None):
    """A change to the favicon/header mark or docs/brand.md needs a Shield sign-off with a 'Brand checked:' line."""
    hit = [p for p in paths if p in BRAND_PATHS]
    if not hit or not _rule_applies(created_at):
        return []
    for c in trusted(comments):
        body = c.get("body", "")
        shield = any(_role(who) == "Shield" for who in re.findall(r"^\s*Sign-off:\s*(\S+)", body, re.M | re.I))
        if shield and any(re.match(r"Brand checked\s*:\s*\S", l, re.I) for l in _labelled_lines(body)):
            return []
    return [f"{', '.join(hit)} changed: Shield's sign-off needs a 'Brand checked:' line naming the marks compared against "
            "(bots/shield.md Brand check: no script, outside reference, embedded font or personal data; no likeness to "
            "Grok, xAI, X, SpaceX, Pokémon, Nintendo or other third-party marks)"]


def coauthor_commit_errors(base=None, head=None):
    """Fail when a commit in base..head carries any Co-authored-by trailer (PR range only)."""
    if not base or not head:
        return []
    out = subprocess.run(
        ["git", "log", "--format=%H%n%B%x00", f"{base}..{head}"],
        cwd=ROOT, capture_output=True, text=True,
    )
    if out.returncode != 0:
        return [f"coauthor: could not read commits {base}..{head}"]
    errs = []
    for rec in out.stdout.split("\0"):
        rec = rec.strip("\n")
        if not rec:
            continue
        sha, _, body = rec.partition("\n")
        for _ in coauthor_trailer_hits(body):
            errs.append(
                f"commit {sha[:12]}: Co-authored-by trailer is not allowed; amend or rebuild the branch without it"
            )
            break
    return errs


def coauthor_file_errors(files=None):
    """Scan tracked text files for Co-authored-by trailer lines."""
    errs = []
    for f in files if files is not None else tracked_files():
        if f.endswith((".png", ".jpg", ".ico", ".webp", ".gif")):
            continue
        if f == "scripts/check.py":
            # this file builds the needles from parts; skip self
            continue
        try:
            text = (ROOT / f).read_text(errors="ignore")
        except Exception:
            continue
        errs += coauthor_text_errors(text, f)
    return errs


def blocked_file(path):
    return any(re.search(p, path, re.I) for p in PATTERNS["blocked_files"])


def viewport_blocks_zoom(content):
    """True when a viewport meta stops pinch zoom: user-scalable=no/0, or maximum-scale below 2 (the WCAG ACT rule's line)."""
    kv = dict((k.strip().lower(), v.strip().lower()) for k, _, v in (x.partition("=") for x in re.split(r"[,;]", content)) if k.strip())
    if kv.get("user-scalable") in ("no", "0"):
        return True
    try:
        return "maximum-scale" in kv and float(kv["maximum-scale"]) < 2
    except ValueError:
        return False


REDUCED_MOTION_ALL = re.compile(r"@media\s*\(\s*prefers-reduced-motion\s*:\s*reduce\s*\)\s*\{[^{}]*\{[^}]*animation\s*:\s*none[^}]*transition\s*:\s*none", re.S)


def motion_errors(css, name="site/style.css"):
    """Mobile UI/UX track m4 (WCAG 2.3.3, web.dev prefers-reduced-motion): a stylesheet that animates keeps the one
    global reduced-motion rule that turns every animation and transition off."""
    moves = re.search(r"(?<![-\w])(animation|transition)\s*:", re.sub(r"/\*.*?\*/", "", css, flags=re.S))
    return [f"{name}: animates but has no @media (prefers-reduced-motion:reduce) rule setting animation:none and transition:none"] if moves and not REDUCED_MOTION_ALL.search(css) else []


class _A11y(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.issues, self.h1, self.tags, self.title = [], 0, set(), False
        self._in_title = False
        self.lang = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        self.tags.add(tag)
        if tag == "html":
            self.lang = a.get("lang")
        if tag == "h1":
            self.h1 += 1
        if tag == "img" and "alt" not in a:
            self.issues.append("img without alt")
        if tag == "img" and not (a.get("width") and a.get("height")):  # mobile UI/UX track m7 (web.dev CLS): reserve the image's box
            self.issues.append("img without width and height (layout shift)")
        if tag == "meta" and a.get("name") == "viewport" and viewport_blocks_zoom(a.get("content", "")):  # track m1 (WCAG 1.4.4, 1.4.10)
            self.issues.append("viewport meta blocks zoom (user-scalable=no or maximum-scale under 2)")
        if tag == "script":
            self.issues.append("scripts are not allowed (static, no external code)")
        if tag in ("link",) and a.get("rel") == "stylesheet" and re.match(r"https?://", a.get("href", "")):
            self.issues.append("external stylesheet")
        if tag in ("iframe", "form") or (tag == "input" and (a.get("type"), a.get("id")) != ("checkbox", "theme-flip")):  # Ryno 2026-10-19 7:12 PM ET: the one header theme-flip checkbox, no script
            self.issues.append(f"<{tag}> not allowed: the site only displays")
        if tag == "title":
            self._in_title = True

    def handle_data(self, data):
        if self._in_title and data.strip():
            self.title = True

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False


def a11y_issues(doc):
    p = _A11y()
    p.feed(doc)
    issues = list(p.issues)
    if not p.lang:
        issues.append("<html> needs lang")
    if not p.title:
        issues.append("missing <title>")
    if p.h1 != 1:
        issues.append(f"needs exactly one <h1> (found {p.h1})")
    if "main" not in p.tags:
        issues.append("missing <main> landmark")
    if 'name="viewport"' not in doc:
        issues.append("missing viewport meta (mobile)")
    return issues


# ---------- review gate ----------
def classify(path):
    if path.startswith("site/assets/avatars/") or path == "scripts/avatars.py":
        return {"Polish", "Shield"}  # avatar changes: design and safety review
    if path.startswith(".github/") or path in ("scripts/patterns.json", "scripts/check.py", "data/schema/allowed_handles.json"):
        return {"Shield", "Atlas"}
    if path.startswith(("bots/", "plans/", "docs/")) or path in ("README.md", "CONTRIBUTING.md", "SECURITY.md", "LICENSE"):
        return {"Lens", "Coordinator"}
    if path.startswith("data/"):
        return {"Lens"}
    return {"Lens", "Trial"}  # site/, scripts/, tests/, anything else


def required_roles(paths):
    need = set()
    for p in paths:
        need |= classify(p)
    return need


def _role(name):
    n = name.strip().split()[0].strip("*:().,").lower() if name.strip() else ""
    return ALIASES.get(n, n.capitalize())


# Whole-team screenshot review (Ryno, 2026-11-27 3:44 PM ET: "Get the whole team to review screenshots every time").
# Every role with a bots/*.md file; Pixel, Core, Vault and Relay are Forge labels, not separate reviewers.
TEAM_ROLES = (
    "Advisor", "Advocate", "Analyst", "Assistant", "Atlas", "Comms",
    "Coordinator", "Critic", "Forge", "Gamemaster", "Lens", "Librarian",
    "Polish", "Scoutmaster", "Shield", "Sketch", "Strategy", "Sweep", "Trial",
)
# Layout/paint sources. A records refresh that only regenerates HTML does not trip this on its own.
VISIBLE_PATH_PREFIXES = (
    "site/style.css", "site/pages.css", "site/sheets.css", "site/tabs.css",
    "scripts/deck.css", "scripts/cards.css", "scripts/sheets.css",
    "scripts/avatars.py", "scripts/cards.py", "scripts/sheets.py", "scripts/build.py",
    "site/assets/",
)
VERDICT_HEAD = re.compile(r"^\s*Whole-screen verdict:\s*(\S+)", re.M | re.I)
VERDICT_SHARE = re.compile(r"\d+\s*%")
VERDICT_FLAG = re.compile(r"\bFlag:\s*(none|large empty space|broken layout|missing tap cue)\b", re.I)
VERDICT_WIDTHS = ("1280", "1440", "1920", "390")
VERDICT_BLOCK_FLAGS = ("large empty space", "broken layout", "missing tap cue")


# Click questions (Ryno, 2026-11-27 8:33 PM ET: "Can users actually see anything if they click? That should be a main
# question everytime, where should users click and what should be shown to them or where should they be navigated to?
# When looking at UI/UX those questions must always have an answer"). Every whole-screen verdict also answers them.
VERDICT_BLOCK_FLAGS += ("click shows nothing",)
CLICK_PARTS = (
    ("Click", re.compile(r"\bClick:\s*([^;\n]{4,})", re.I), "where users click (name the exact tap target, or 'n/a: nothing tappable changed')"),
    ("Sees", re.compile(r"\bSees:\s*([^;\n]{4,})", re.I), "what they see after the click"),
    ("Goes", re.compile(r"\bGoes:\s*([^;\n]{4,})", re.I), "where they are navigated (a page, or 'stays on this page')"),
)
CLICK_IN_VIEW = re.compile(r"\bIn view:\s*(yes|no)\b", re.I)


def click_answer_errors(role, text):
    """The three click questions plus 'In view: yes|no' (visible, in the viewport, not clipped or off-screen).
    Returns (errors, shows_nothing). 'In view: no' is a BLOCKER (Flag 'click shows nothing')."""
    errs = []
    for label, rx, what in CLICK_PARTS:
        if not rx.search(text or ""):
            errs.append(f"{role}'s whole-screen verdict must answer the click questions: add '{label}: ...' ({what})")
    iv = CLICK_IN_VIEW.search(text or "")
    if not iv:
        errs.append(f"{role}'s whole-screen verdict must say 'In view: yes' or 'In view: no' (is what the click shows visible in the viewport, not clipped or off-screen?)")
    return errs, bool(iv and iv.group(1).lower() == "no")


def is_visible_change(paths, branch=None):
    """True when the PR can change how a page looks: design branches, CSS, or paint/template sources."""
    if (branch or "").startswith("bot/design-"):
        return True
    for p in paths or ():
        if p.endswith(".css") or p.startswith(VISIBLE_PATH_PREFIXES):
            return True
    return False


def parse_screenshot_verdict(text):
    """If this comment is a whole-screen verdict, return (role, flag, errors); otherwise None."""
    m = VERDICT_HEAD.search(text or "")
    if not m:
        return None
    role = _role(m.group(1))
    errs = []
    missing = [w for w in VERDICT_WIDTHS if w not in (text or "")]
    if missing:
        errs.append(f"{role}'s whole-screen verdict must name 1280, 1440, 1920 and 390 (missing {', '.join(missing)})")
    if not VERDICT_SHARE.search(text or ""):
        errs.append(f"{role}'s whole-screen verdict must state what share of the viewport the content uses (a percentage)")
    click_errs, shows_nothing = click_answer_errors(role, text)
    errs += click_errs
    fm = VERDICT_FLAG.search(text or "")
    if not fm:
        errs.append(f"{role}'s whole-screen verdict must include Flag: none or Flag: large empty space, broken layout, or missing tap cue")
        return role, None, errs
    flag = fm.group(1).lower()
    if shows_nothing and flag == "none":
        flag = "click shows nothing"
    return role, flag, errs


def screenshot_team_review_errors(paths, pr_body, comments, branch=None):
    """Visible PRs need a one-line whole-screen verdict from every roster role except the maker (Ryno, 2026-11-27 3:44 PM ET)."""
    if not is_visible_change(paths, branch):
        return []
    m = re.search(r"^\s*Maker:\s*(\S+)", pr_body or "", re.M | re.I)
    if not m:
        return []  # review_gate already reports a missing maker
    maker = _role(m.group(1))
    latest = {}  # role -> (flag, errors, raw)
    for c in trusted(comments):
        parsed = parse_screenshot_verdict(c.get("body", ""))
        if parsed:
            latest[parsed[0]] = parsed
    errs = []
    need = [r for r in TEAM_ROLES if r != maker]
    for role in need:
        if role not in latest:
            errs.append(f"missing whole-screen verdict from {role} (open 1280, 1440, 1920 and 390 before/after; one line; Flag: none or a blocker)")
            continue
        _, flag, verrs = latest[role]
        errs.extend(verrs)
        if flag in VERDICT_BLOCK_FLAGS:
            errs.append(f"{role} flagged {flag} (BLOCKER)")
    if maker in latest:
        errs.append(f"{maker} made this PR, so their whole-screen verdict does not count; the rest of the team reviews the screenshots")
    return errs


def review_gate(paths, pr_body, comments):
    errs = []
    m = re.search(r"^\s*Maker:\s*(\S+)", pr_body or "", re.M | re.I)
    if not m:
        return ["PR body must name its maker, e.g. 'Maker: Forge'"]
    maker = _role(m.group(1))
    latest = {}
    for c in trusted(comments):
        for kind, who in re.findall(r"^\s*(Sign-off|Block):\s*(\S+)", c.get("body", ""), re.M | re.I):
            latest[_role(who)] = kind.lower()
    for role in sorted(required_roles(paths)):
        if role == maker:
            errs.append(f"{role} made this PR, so it cannot review it; ask another reviewer")
        state = latest.get(role)
        if state == "block":
            errs.append(f"{role} blocked this PR")
        elif state != "sign-off":
            errs.append(f"missing sign-off from {role}")
        elif role == maker:
            errs.append(f"self-approval by {role} does not count")
    if latest.get("Critic") == "block" and "Critic" not in required_roles(paths):
        # Critic's before/after pass (Ryno, 2026-11-13 3:13 AM ET): a BLOCKER holds any PR until Critic signs off.
        errs.append("Critic blocked this PR (BLOCKER); a later 'Sign-off: Critic' clears it")
    errs += screenshot_team_review_errors(paths, pr_body, comments)
    return sorted(set(errs))


TRUSTED = {"OWNER", "MEMBER", "COLLABORATOR"}


def trusted(comments):
    """Public repo: anyone can comment, so only comments from people with write access count."""
    return [c for c in comments if c.get("author_association", "OWNER") in TRUSTED]


def block_count(comments, role=None):
    n = {}
    for c in trusted(comments):
        for who in re.findall(r"^\s*Block:\s*(\S+)", c.get("body", ""), re.M | re.I):
            n[_role(who)] = n.get(_role(who), 0) + 1
    return n


# ---------- showcase (i22): additions only, these only tighten ----------
SHOWCASE_PAGES = ["site/index.html", "site/arena/index.html", "site/cases/index.html", "site/challenges/index.html", "site/team/index.html"]
SHOWCASE_LINK = re.compile(r"^(\.\./(chat|arena|cases|challenges)/#[a-z0-9-]+|https://github\.com/slopryno/slopworks/pull/\d+)$")
LIVE_WORDING = re.compile(r"\b(live now|happening now|real-time|in real time|right now)\b", re.I)
DEMO_NOTE = "not advice, not a quote, and not client work"


def anchor_missing(link, root=None):
    """True when a ../page/#id link points at an id the built page does not have."""
    m = re.match(r"^\.\./([a-z]+)/#([a-z0-9-]+)$", link)
    if not m:
        return False
    page = (root or ROOT) / f"site/{m.group(1)}/index.html"
    return not page.exists() or f'id="{m.group(2)}"' not in page.read_text()


def showcase_errors(data, root=None):
    errs = []
    research = {r["id"]: r for r in data.get("research", [])}
    for c in data.get("cases", []):
        for s in c.get("steps", []):
            link = s.get("link")
            if link and not SHOWCASE_LINK.match(link):
                errs.append(f"data/cases.json {c['id']}: link {link} is not a merged PR, chat, arena, case, or challenge link")
            elif link and anchor_missing(link, root):
                errs.append(f"data/cases.json {c['id']}: link {link} points at nothing on the built site")
    for a in data.get("arena", []):
        for rid in a.get("reports", []):
            if rid not in research:
                errs.append(f"data/arena.json {a['id']}: report {rid} is not in data/research.json")
    used = set()
    for c in data.get("challenges", []):
        if c.get("demo") is not True:
            errs.append(f"data/challenges.json {c.get('id')}: every challenge must be demo: true")
        for sec in c.get("sections", []):
            for x in sec.get("items", []):
                used.add(x["research"])
                if x["research"] not in research:
                    errs.append(f"data/challenges.json {c.get('id')}: research {x['research']} is not in data/research.json")
                elif not research[x["research"]]["question"].startswith("Demo challenge"):
                    errs.append(f"data/challenges.json {c.get('id')}: {x['research']} is real research, not a demo report")
    for rid, r in research.items():
        if r["question"].startswith("Demo challenge") and rid not in used:
            errs.append(f"data/research.json {rid}: demo research must belong to a challenge so it is shown labeled Demo")
    page = (root or ROOT) / "site/challenges/index.html"
    if data.get("challenges") and page.exists():
        doc = page.read_text()
        for c in data["challenges"]:
            if f'id="{c["id"]}"' not in doc:
                errs.append(f"site/challenges: {c['id']} missing")
        if "lbl-demo" not in doc or DEMO_NOTE not in doc:
            errs.append("site/challenges: every challenge must show the Demo label and the not-advice note")
    for f in SHOWCASE_PAGES:
        fp = (root or ROOT) / f
        if fp.exists():
            errs += [f"{f}: showcase pages must not claim live activity ('{m}')" for m in sorted({m.group(0) for m in LIVE_WORDING.finditer(fp.read_text())})]
    return errs


# ---------- after-action reviews (Ryno, 2026-10-17): additions only, these only tighten ----------
SHOWCASE_PAGES += ["site/lessons/index.html"]
AAR_FIELDS = ("expected", "actual", "why", "change")


def aar_errors(aars, chat, runs, root=None):
    errs = []
    chat_ids = {c["id"]: c for c in chat}
    run_ids = {r["id"] for r in runs}
    dated = {a["date"] for a in aars}
    for a in aars:
        where = f"data/aars.json {a.get('id')}"
        links = a.get("links", {})
        known = {f"pr:{n}" for n in links.get("prs", [])} | {f"run:{n}" for n in links.get("runs", [])} | {f"commit:{n}" for n in links.get("commits", [])}
        for cid in links.get("chat", []) + [a.get("thread", "")]:
            if cid not in chat_ids:
                errs.append(f"{where}: chat {cid} is not in data/chat.json")
            known.add(f"chat:{cid}")
        known.add(f"pr:{a.get('change_pr')}")
        for k in AAR_FIELDS:
            if not a.get(k, {}).get("cite") or len(a.get(k, {}).get("text", "")) < 10:
                errs.append(f"{where}: '{k}' needs text and at least one cited artifact")
            for ref in a.get(k, {}).get("cite", []):
                kind, _, val = ref.partition(":")
                if kind == "runlog":
                    if val not in run_ids:
                        errs.append(f"{where}: {k} cites run log {val}, which is not in data/runs.json")
                elif kind == "file":
                    if ".." in val or not ((root or ROOT) / val).exists():
                        errs.append(f"{where}: {k} cites missing file {val}")
                elif ref not in known:
                    errs.append(f"{where}: {k} cites {ref}, which is not in its links")
        if f"pr:{a.get('change_pr')}" not in a.get("change", {}).get("cite", []):
            errs.append(f"{where}: 'what we change' must cite the PR that adds the rule, test, or check")
        th = chat_ids.get(a.get("thread"))
        if th and (th.get("reply_to") or not th["text"].startswith("AAR")):
            errs.append(f"{where}: thread {a.get('thread')} must be a Team chat root message that starts with 'AAR'")
        if a.get("status") == "closed":
            if not a.get("fix_pr") or not a.get("closed"):
                errs.append(f"{where}: a closed review needs fix_pr and a closed date")
            elif a["closed"] < a["date"]:
                errs.append(f"{where}: closed before it happened")
            elif a["fix_pr"] not in links.get("prs", []) and a["fix_pr"] != a.get("change_pr"):
                errs.append(f"{where}: fix_pr must be one of its linked PRs")
        elif a.get("closed"):
            errs.append(f"{where}: an open review can't have a closed date")
    for r in runs:
        if r.get("status") not in ("ok", "skipped") and r.get("date") not in dated:
            errs.append(f"data/runs.json {r.get('id')}: a {r.get('status')} run needs a same-day after-action review in data/aars.json")
    return errs


def chat_future_errors(chat, now=None, grace_minutes=10):
    """A Team chat time can't be later than when CI sees it (times are ET, from the clock when written)."""
    import datetime as dt
    try:
        from zoneinfo import ZoneInfo
        et = ZoneInfo("America/New_York")
    except Exception:
        et = dt.timezone(dt.timedelta(hours=-4))
    now = now or dt.datetime.now(et)
    errs = []
    for c in chat:
        if not c.get("time") or not re.match(r"^\d{4}-\d{2}-\d{2}$", c.get("date", "")) or not re.match(r"^\d{2}:\d{2}$", c["time"]):
            continue
        try:
            when = dt.datetime.fromisoformat(f"{c['date']}T{c['time']}").replace(tzinfo=et)
        except ValueError:
            continue
        if when > now + dt.timedelta(minutes=grace_minutes):
            errs.append(f"data/chat.json {c['id']}: time {c['date']} {c['time']} ET is later than now; use the clock when the message is written")
    return errs


# ---------- feeds (i26) and Comms page checks (i28): additions only, these only tighten ----------
HYPE = re.compile(r"\b(revolutionary|game[- ]changing|game changer|world[- ]class|best[- ]in[- ]class|industry[- ]leading|cutting[- ]edge|state[- ]of[- ]the[- ]art|"
                  r"unparalleled|unmatched|guaranteed|10x|number one|blazing[- ]fast|next[- ]gen|groundbreaking)\b|(?<!PR )(?<![#\w])#1(?![\d\w-])", re.I)


def feed_errors(name, text):
    """RSS 2.0 (feed.xml, chat.xml) and JSON Feed 1.1 (feed.json, chat.json) stay valid for readers and routines."""
    errs = []
    if name.endswith(".xml"):
        import xml.etree.ElementTree as ET
        try:
            root = ET.fromstring(text)
        except ET.ParseError as x:
            return [f"{name}: not well-formed XML ({x})"]
        ch = root.find("channel")
        if root.tag != "rss" or root.get("version") != "2.0" or ch is None:
            return [f"{name}: must be RSS 2.0 with a channel"]
        errs += [f"{name}: channel needs {k}" for k in ("title", "link", "description") if not (ch.findtext(k) or "").strip()]
        guids = []
        for n, it in enumerate(ch.findall("item")):
            errs += [f"{name}: item {n} needs {k}" for k in ("title", "link", "guid") if not (it.findtext(k) or "").strip()]
            guids.append(it.findtext("guid"))
        if len(guids) != len(set(guids)):
            errs.append(f"{name}: duplicate guid")
    else:
        try:
            f = json.loads(text)
        except ValueError as x:
            return [f"{name}: not valid JSON ({x})"]
        if f.get("version") != "https://jsonfeed.org/version/1.1" or not f.get("title") or not isinstance(f.get("items"), list):
            return [f"{name}: must be JSON Feed 1.1 with a title and items"]
        ids = [i.get("id") for i in f["items"]]
        errs += [f"{name}: item {n} needs an id and a url" for n, i in enumerate(f["items"]) if not i.get("id") or not i.get("url")]
        if len(ids) != len(set(ids)):
            errs.append(f"{name}: duplicate item id")
    return errs


def page_meta_errors(name, doc):
    errs = []
    t = re.search(r"<title>([^<]*)</title>", doc)
    d = re.search(r'<meta name="description" content="([^"]*)">', doc)
    if not t or not t.group(1).strip():
        errs.append(f"{name}: needs a <title>")
    if not d or not d.group(1).strip():
        errs.append(f"{name}: needs a meta description")
    return errs


def hype_hits(doc):
    """Clear hype only: visible text, with quoted text skipped (official wording is quoted as written)."""
    text = re.sub(r"<[^>]+>", " ", re.sub(r"<(style|script)[^>]*>.*?</\1>", " ", doc, flags=re.S))
    text = re.sub(r"\u201c[^\u201d]*\u201d|&quot;[^&]*&quot;|\"[^\"]*\"|&#x27;[^&]*?&#x27;", " ", text)
    return sorted({m.group(0).lower() for m in HYPE.finditer(text)})


def sitemap_errors(files, root=None):
    sm = (root or ROOT) / "site/sitemap.xml"
    pages = [f for f in files if f.startswith("site/") and f.endswith(".html")]
    if not sm.exists():
        return ["site/sitemap.xml is missing"] if pages else []
    locs = set(re.findall(r"<loc>([^<]+)</loc>", sm.read_text()))
    base = "https://slopryno.com/"
    want = {base + (f[5:-len("index.html")] if f.endswith("index.html") else f[5:]) for f in pages}
    return [f"site/sitemap.xml: missing {u}" for u in sorted(want - locs)] + [f"site/sitemap.xml: lists {u}, which isn't a page" for u in sorted(locs - want)]


def comms_feed_errors(files, root=None):
    errs = sitemap_errors(files, root)
    for f in files:
        p = (root or ROOT) / f
        if f in ("site/feed.xml", "site/chat.xml", "site/feed.json", "site/chat.json"):
            errs += feed_errors(f, p.read_text())
        elif f.startswith("site/") and f.endswith(".html"):
            doc = p.read_text()
            errs += page_meta_errors(f, doc)
            errs += [f"{f}: hype word '{w}' (see docs/style-guide.md)" for w in hype_hits(doc)]
    return errs


# ---------- word limits and voice (Comms, visual review 2026-10-19, V2): additions only ----------
VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
BLOCK_TAGS = {"p", "li", "dd", "dt", "div", "h1", "h2", "h3", "h4", "tr", "td", "th", "section", "article", "summary", "br", "caption", "blockquote", "nav", "ul", "ol"}
WORD = re.compile(r"\S*[A-Za-z0-9]\S*")  # a word has a letter or digit, so "·" and "→" separators don't count


class _Node:
    def __init__(self, tag, attrs, parent):
        self.tag, self.attrs, self.parent, self.kids = tag, dict(attrs), parent, []
        self.cls = set((self.attrs.get("class") or "").split())


class _Tree(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = self.cur = _Node("#root", [], None)

    def handle_starttag(self, tag, attrs):
        n = _Node(tag, attrs, self.cur)
        self.cur.kids.append(n)
        if tag not in VOID_TAGS:
            self.cur = n

    def handle_endtag(self, tag):
        n = self.cur
        while n.parent and n.tag != tag:
            n = n.parent
        if n.parent:
            self.cur = n.parent

    def handle_data(self, data):
        self.cur.kids.append(data)


def _parse(doc):
    t = _Tree()
    t.feed(doc)
    return t.root


def _walk(n):
    for k in n.kids:
        if isinstance(k, _Node):
            yield k
            yield from _walk(k)


def _compound(n, c):
    tag, *cls = c.split(".")
    return (not tag or n.tag == tag) and set(cls) <= n.cls


def _prev(n):
    sib = [k for k in n.parent.kids if isinstance(k, _Node)] if n.parent else []
    i = sib.index(n)
    return sib[i - 1] if i else None


def _matches(n, parts):
    """parts: a selector split into compounds and combinators (' ', '>', '+'), matched right to left."""
    if not n or n.tag == "#root" or not _compound(n, parts[-1]):
        return False
    if len(parts) == 1:
        return True
    comb, rest = parts[-2], parts[:-2]
    if comb == ">":
        return _matches(n.parent, rest)
    if comb == "+":
        return _matches(_prev(n), rest)
    a = n.parent
    while a and a.tag != "#root":
        if _matches(a, rest):
            return True
        a = a.parent
    return False


def _seq(selector):
    """'main h2 + p' -> ['main', ' ', 'h2', '+', 'p']"""
    seq = []
    for t in re.sub(r"\s*([>+])\s*", r" \1 ", selector.strip()).split():
        if t in (">", "+"):
            seq.append(t)
        else:
            if seq and seq[-1] not in (">", "+"):
                seq.append(" ")
            seq.append(t)
    return seq


def _select(root, selector):
    seq = _seq(selector)
    return [n for n in _walk(root) if _matches(n, seq)]


def _skipped(n, skip):
    return n.tag in ("script", "style") or "hidden" in n.attrs or any(_matches(n, s) for s in skip)


def _text(n, skip, open_only=True):
    """Visible text of n: closed <details> show only their summary, and skipped (exempt) elements don't count."""
    out = []
    for k in n.kids:
        if isinstance(k, str):
            out.append(k)
        elif not _skipped(k, skip):
            if open_only and k.tag == "details" and "open" not in k.attrs:
                out += [" "] + [_text(s, skip) for s in k.kids if isinstance(s, _Node) and s.tag == "summary"] + [" "]
            else:
                out += [" " if k.tag in BLOCK_TAGS else "", _text(k, skip, open_only), " " if k.tag in BLOCK_TAGS else ""]
    return "".join(out)


def word_count(text):
    return len(WORD.findall(text or ""))


def _skip_list(cfg):
    return [_seq(s) for s in cfg.get("exempt_selectors", [])]


def page_word_errors(rel, doc, cfg, areas=None):
    """Every area over its limit on one built page: 'page · area · N words > limit · first words'."""
    root, skip, errs = _parse(doc), _skip_list(cfg), []
    for name, a in cfg["areas"].items():
        if areas is not None and name not in areas:
            continue
        sels = a["selector"] if isinstance(a["selector"], list) else [a["selector"]]
        for sel in sels:
            for n in _select(root, sel):
                if any(_skipped(p, skip) for p in _ancestors(n)) or _in_closed_details(n):
                    continue
                t = _text(n, skip)
                w = word_count(t)
                if w > a["limit"]:
                    errs.append(f"site/{rel} · {name} · {w} words > {a['limit']} · \"{' '.join(WORD.findall(t)[:8])}\"")
    if areas is None:
        for d in _select(root, "details"):
            if "open" in d.attrs:
                continue
            t = _reveal(d, skip)
            w = word_count(t)
            if w > cfg["details_limit"]:
                errs.append(f"site/{rel} · details · {w} words > {cfg['details_limit']} · \"{' '.join(WORD.findall(t)[:8])}\"")
    return errs


def _reveal(d, skip):
    """Text one tap on a closed <details> reveals: everything but its summary; nested closed details show only their summary
    and count on their own."""
    out = []
    for k in d.kids:
        if isinstance(k, str):
            out.append(k)
        elif k.tag != "summary" and not _skipped(k, skip):
            if k.tag == "details" and "open" not in k.attrs:
                out += [" "] + [_text(x, skip) for x in k.kids if isinstance(x, _Node) and x.tag == "summary"] + [" "]
            else:
                out += [" ", _text(k, skip), " "]
    return "".join(out)


def _ancestors(n):
    while n is not None and n.tag != "#root":
        yield n
        n = n.parent


def _in_closed_details(n):
    """Inside a closed <details> but not in its summary: counted against the details limit, not the area's."""
    p, child = n.parent, n
    while p is not None and p.tag != "#root":
        if p.tag == "details" and "open" not in p.attrs and child.tag != "summary":
            return True
        p, child = p.parent, p
    return False


def bios(root=None):
    """{role: Bio line} from bots/*.md."""
    out = {}
    for f in sorted(((root or ROOT) / "bots").glob("*.md")):
        m = re.search(r"\*\*Bio:\*\*\s*(.+)", f.read_text())
        if m:
            out[f.stem] = m.group(1).strip()
    return out


def word_limit_errors(root=None):
    """data/word_limits.json: limits per area of the built site. Pages in enforced_pages meet every limit, sitewide areas hold
    on every page that isn't an exempt record, and data_checks hold at the source (bios, new tracker summaries)."""
    root = root or ROOT
    p = root / "data/word_limits.json"
    if not p.exists():
        return []
    try:
        cfg = json.loads(p.read_text())
    except ValueError as err:
        return [f"data/word_limits.json: {err}"]
    errs = [f"data/word_limits.json {e}" for e in validate(cfg, load_schema("word_limits"))]
    if errs:
        return errs
    for name, a in cfg["areas"].items():
        if not isinstance(a.get("limit"), int) or not a.get("selector"):
            errs.append(f"data/word_limits.json: area {name} needs a selector and an integer limit")
    enforced = set(cfg["enforced_pages"])
    site = root / "site"
    for page in sorted(enforced):
        if not (site / page).is_file():
            errs.append(f"data/word_limits.json: enforced page {page} isn't a built page")
    for f in sorted(site.rglob("*.html")):
        rel = str(f.relative_to(site))
        if rel.startswith(tuple(cfg["exempt"])):
            continue
        if rel in enforced:
            errs += page_word_errors(rel, f.read_text(), cfg)
        elif cfg["sitewide"]:
            errs += page_word_errors(rel, f.read_text(), cfg, set(cfg["sitewide"]))
    checks = cfg.get("data_checks", {})
    if "bios" in checks:
        for stem, b in bios(root).items():
            if word_count(b) > checks["bios"]:
                errs.append(f"bots/{stem}.md · Bio · {word_count(b)} words > {checks['bios']} · \"{' '.join(b.split()[:8])}\"")
    if "updates_summary" in checks:
        lim = checks["updates_summary"]
        for u in json.loads((root / "data/updates.json").read_text()):
            if u.get("added", "") >= lim["from"] and word_count(u.get("summary")) > lim["limit"]:
                errs.append(f"data/updates.json {u['id']} · summary · {word_count(u['summary'])} words > {lim['limit']}")
    return errs


def voice_hits(text, cfg, bio=False):
    """Banned phrases (docs/voice.md) found in text; bio-only phrases count only in a role's Bio."""
    t = re.sub(r"[\u2018\u2019]", "'", text or "")
    found = [ph for ph in cfg["banned"] if re.search(r"(?<![\w-])" + re.escape(ph) + r"(?![\w-])", t, re.I)]
    found += [x["why"] for x in cfg["patterns"] if re.search(x["re"], t, re.I)]
    if bio:
        found += [ph for ph in cfg["bio_only"] if re.search(r"(?<![\w-])" + re.escape(ph) + r"(?![\w-])", t, re.I)]
    return found


def voice_errors(root=None):
    """data/voice.json: banned phrases fail on enforced pages (outside exempt records and quotes) and in role bios."""
    root = root or ROOT
    p, q = root / "data/voice.json", root / "data/word_limits.json"
    if not p.exists() or not q.exists():
        return []
    try:
        cfg, lim = json.loads(p.read_text()), json.loads(q.read_text())
    except ValueError as err:
        return [f"data/voice.json: {err}"]
    errs = [f"data/voice.json {e}" for e in validate(cfg, load_schema("voice"))]
    if errs:
        return errs
    skip = _skip_list(lim)
    for page in sorted(lim.get("enforced_pages", [])):
        f = root / "site" / page
        if f.is_file():
            main = _select(_parse(f.read_text()), "main")
            text = " ".join(_text(m, skip, False) for m in main)
            errs += [f"site/{page}: voice: '{h}' (docs/voice.md)" for h in voice_hits(text, cfg)]
    if "bios" in lim.get("data_checks", {}):
        for stem, b in bios(root).items():
            errs += [f"bots/{stem}.md: Bio voice: '{h}' (docs/voice.md)" for h in voice_hits(b, cfg, bio=True)]
    return errs


def words_loosened(added, removed):
    """Guardrail gate for data/word_limits.json and data/voice.json, read line by line: dropping an enforced page, a banned
    phrase or an area, raising a limit, changing a selector, or adding an exemption loosens; adding or lowering doesn't."""
    norm = lambda l: l.strip().rstrip(",").strip()
    if not [l for l in removed if norm(l)] and "{" in [norm(l) for l in added]:
        return False  # the file is new (AAR 2026-10-19-word-limits-new-file): creating the limits can't loosen them
    add = [norm(l) for l in added if norm(l)]
    gone = [norm(l) for l in removed if norm(l) and norm(l) not in add]

    def kv(line):
        try:
            d = json.loads("{" + line + "}")
        except ValueError:
            return None
        return next(iter(d.items())) if len(d) == 1 else None
    new = dict(x for x in map(kv, add) if x)
    old_keys = {x[0] for x in map(kv, gone) if x}
    if any(k in ("exempt", "exempt_selectors") and k not in old_keys for k in new):
        return True
    for line in gone:
        if re.fullmatch(r'"(?:[^"\\]|\\.)*"', line):
            return True
        x = kv(line)
        if not x:
            continue
        k, old = x
        if k not in new:
            return True
        cur = new[k]
        if k in ("exempt", "exempt_selectors"):
            if not isinstance(cur, list) or set(map(str, cur)) - set(map(str, old or [])):
                return True
            continue
        lim = lambda v: v if isinstance(v, int) else (v.get("limit") if isinstance(v, dict) else None)
        if isinstance(old, (int, dict)):
            if lim(cur) is None or lim(old) is None or lim(cur) > lim(old):
                return True
            if isinstance(old, dict) and (cur.get("selector") != old.get("selector") or cur.get("from", "") > old.get("from", "")):
                return True
        elif isinstance(old, list):
            if not isinstance(cur, list) or set(map(str, old)) - set(map(str, cur)):
                return True
        elif cur != old:
            return True
    return False


# ---------- guardrail gate ----------
def loosening(path, added, removed):
    real = lambda lines: [l for l in lines if l.strip() and not l.strip().startswith(("#", "//", '"_note"'))]
    if path == "data/schema/allowed_handles.json":
        return any(re.search(r'"[^"]+"', l) for l in real(added))
    if path in ("scripts/patterns.json", "scripts/check.py"):
        return bool(real(removed))
    if path.startswith(".github/workflows/"):
        if any(re.search(r":\s*write\b|write-all|pull_request_target", l) for l in real(added)):
            return True
        return path.endswith("ci.yml") and bool(real(removed))
    if path == ".github/CODEOWNERS" or path == ".gitignore":
        return bool(real(removed))
    if path == "data/ceo_overrides.json":  # Ryno 2026-10-19: CEO overrides are add-only; an edit or removal needs-ceo
        return bool(real(removed))
    if path == "data/tempo_windows.json":  # Ryno 2026-11-25: CEO tempo windows are add-only, like overrides
        return bool(real(removed))
    if path in ("data/word_limits.json", "data/voice.json"):
        return words_loosened(added, removed)
    if path == "data/ceo_decisions.json":  # Ryno 2026-10-19 5:28 PM ET: the EA's decision log is add-only
        return bool(real(removed))
    return False


def _diff_lines(base, head, path):
    out = subprocess.run(["git", "diff", "-U0", base, head, "--", path], capture_output=True, text=True, cwd=ROOT).stdout
    added = [l[1:] for l in out.splitlines() if l.startswith("+") and not l.startswith("+++")]
    removed = [l[1:] for l in out.splitlines() if l.startswith("-") and not l.startswith("---")]
    return added, removed


# ---------- lean repo (Ryno, 2026-10-17, 8:49 and 8:51 PM ET): additions only, these only tighten ----------
LEAN_TREE_BYTES = 10_000_000  # raised from 5 MB to 10 MB (Ryno, Thursday Nov 19, 2026, 6:11 AM ET: "Ok raise to 10MB and carry on"); earlier raised from 4 MB to 5 MB (Ryno, 2026-10-29 8:35 PM ET: "Raise the repo size limit to 5 MB"); still no slack for screenshots
LEAN_FILE_BYTES = 512_000  # per tracked file (CI's 1 MB rule stays as a backstop)
LEAN_IMAGE_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif", ".bmp", ".tif", ".tiff", ".ico", ".svg")
LEAN_IMAGE_OK = ("site/assets/", "site/badges/")
LEAN_TEMP = re.compile(r"(^|/)(__pycache__|\.cache|\.pytest_cache|tmp|temp|build|dist|node_modules|slopworks-review)/|"
                       r"(^|/)docs/design/review/|"
                       r"(\.(tmp|temp|log|swp|swo|bak|orig|rej|pyc|zip|tar|tgz|gz)|~|(^|/)(\.DS_Store|Thumbs\.db))$", re.I)


def lean_errors(files, sizes, ignored=()):
    """files: tracked paths; sizes: {path: bytes}; ignored: tracked paths that .gitignore says shouldn't be tracked."""
    errs = []
    for f in files:
        if f.lower().endswith(LEAN_IMAGE_EXT) and not f.startswith(LEAN_IMAGE_OK):
            errs.append(f"{f}: images live only in {' or '.join(LEAN_IMAGE_OK)}; screenshots go in the PR's CI artifact, never in git")
        if LEAN_TEMP.search(f):
            errs.append(f"{f}: temp, cache or build output doesn't belong in git")
        if sizes.get(f, 0) > LEAN_FILE_BYTES:
            errs.append(f"{f}: {sizes[f] // 1024} KB is over the {LEAN_FILE_BYTES // 1024} KB per-file budget")
    errs += [f"{f}: tracked but matches .gitignore; remove it from git" for f in ignored]
    total = sum(sizes.get(f, 0) for f in files)
    if total > LEAN_TREE_BYTES:
        errs.append(f"repo: the tracked tree is {total // 1024} KB, over the {LEAN_TREE_BYTES // 1024} KB budget")
    return errs


def tracked_ignored():
    out = subprocess.run(["git", "ls-files", "-ci", "--exclude-standard"], capture_output=True, text=True, cwd=ROOT).stdout
    return [l for l in out.splitlines() if l]


# ---------- agent-facing text (agent-text audit, 2026-12-10): ratchets that only shrink ----------
# Plans, archives and per-PR summaries don't live in git (git history is the archive; open work is in the box ship
# queue and data/ideas.json). Every *_KNOWN / *_LEGACY set below is today's debt: a test fails once an entry is gone,
# so the sets can only shrink, and the byte ceilings can only go down.
PLAN_PATH = re.compile(r"(^|/)(plans?|archives?|history|roadmaps?)/|(^|/)[^/]*[-_.]plans?\.md$|"
                       r"(^|/)(plans?|todo|history|ship|tracker|roadmap|wins)\.md$", re.I)
PLAN_LEGACY = frozenset({
    'docs/level-up-plan.md',
    'docs/mission/plan.md',
    'docs/research/team-growth-plan.md',
    'plans/README.md',
    'plans/TEMPLATE.md',
    'plans/direction.md',
    'plans/roadmap.md',
    'plans/tracker.md',
})
ROUTER_FILE = "CLAUDE.md"
ROUTER_MAX_BYTES = 5439
AGENT_TEXT_MAX_BYTES = 350716
LIVING_DOC = re.compile(r"\b(?:write|add|append|keep|update|log|record)s?\b[^.\n]{0,80}?"
                        r"(?:\bplans/|tracker\.md|level-up-plan|per[- ]PR (?:summary|summaries|notes?)|"
                        r"(?:history|changelog|wins) (?:doc|file|page|section) )", re.I)
LIVING_DOC_KNOWN = frozenset({
    ('bots/sketch.md', 'write plans in `plans/'),
    ('plans/tracker.md', 'Write `plans/'),
})
UNLINKED_DOCS_KNOWN = frozenset({
    'docs/design/mobile/audit.md',
    'docs/design/visual-direction.md',
    'docs/hardening.md',
    'docs/level-up-plan.md',
    'docs/mission/README.md',
    'docs/mission/audit.md',
    'docs/mission/plan.md',
    'docs/mission/report.md',
    'docs/mission/review.md',
    'docs/mission/spec.md',
    'docs/mission/validation.md',
    'docs/offboarding.md',
    'docs/onboarding.md',
    'docs/research/reliability-50-triage-2026-10-29.md',
    'docs/research/team-growth-plan.md',
    'docs/roster.md',
    'docs/vision.md',
    'docs/worker.md',
})
PROSE_READ_KNOWN = frozenset({
    ('tests/test_assistant.py', 'plans/direction.md'),
    ('tests/test_feeds_comms.py', 'docs/style-guide.md'),
    ('tests/test_hardening.py', 'plans/tracker.md'),
    ('tests/test_new_hires.py', 'docs/offboarding.md'),
    ('tests/test_new_hires.py', 'docs/onboarding.md'),
    ('tests/test_standup_ideas.py', 'docs/follow.md'),
})
_MD_LINK = re.compile(r"\]\(([^)#\s]+\.md)|\x60((?:docs|bots|plans)/[^\x60\s]+\.md)\x60")


def is_agent_text(f):
    return (f in ("CLAUDE.md", "AGENTS.md", ".github/pull_request_template.md") or f.endswith("SKILL.md")
            or (f.startswith(("bots/", "docs/", "plans/", ".cursor/")) and f.endswith((".md", ".mdc"))))


def plan_path_errors(files):
    return [f"{f}: plans, archives and trackers don't go in git (git history is the archive; open work goes in "
            "data/ideas.json or the ship queue)" for f in files
            if not f.startswith(("site/", "data/")) and PLAN_PATH.search(f) and f not in PLAN_LEGACY]


def linked_docs(texts, roots=("CLAUDE.md", "README.md")):
    """Docs reachable by markdown links or backticked paths, starting from the router and the README."""
    seen, todo = set(), [r for r in roots if r in texts]
    while todo:
        f = todo.pop()
        if f in seen:
            continue
        seen.add(f)
        base = f.rsplit("/", 1)[0] if "/" in f else ""
        for a, b in _MD_LINK.findall(texts.get(f, "")):
            t = b or os.path.normpath(os.path.join(base, a)).replace(os.sep, "/")
            if t in texts and t not in seen:
                todo.append(t)
    return seen


def agent_text_errors(texts):
    """texts: {path: text} for every tracked agent-facing file plus README.md."""
    errs, agent = [], {f: t for f, t in texts.items() if is_agent_text(f)}
    size = lambda t: len(t.encode())
    if ROUTER_FILE in agent and size(agent[ROUTER_FILE]) > ROUTER_MAX_BYTES:
        errs.append(f"{ROUTER_FILE}: {size(agent[ROUTER_FILE])} B is over the {ROUTER_MAX_BYTES} B router budget; "
                    "point at a check or doc instead of adding prose")
    total = sum(size(t) for t in agent.values())
    if total > AGENT_TEXT_MAX_BYTES:
        errs.append(f"agent text: {total} B is over the {AGENT_TEXT_MAX_BYTES} B budget; turn the rule into a check "
                    "in scripts/check.py or a test instead of adding prose")
    for f, t in sorted(agent.items()):
        for m in LIVING_DOC.finditer(t):
            if (f, m.group(0)) not in LIVING_DOC_KNOWN:
                errs.append(f"{f}: '{m.group(0)}': don't tell agents to keep living plans or per-PR summaries in git")
    linked = linked_docs(texts)
    errs += [f"{f}: not linked from CLAUDE.md or README.md (directly or via a linked doc); link it or delete it"
             for f in sorted(agent) if f.startswith("docs/") and f not in linked and f not in UNLINKED_DOCS_KNOWN]
    return errs


def prose_reads(path, src):
    """AST rule: code that opens a docs/ or plans/ markdown file as a path (ROOT / "docs/x.md", open(...), Path(...)).
    Code and tests own behaviour; a test that asserts on prose pins the prose in place."""
    import ast
    hits, tree = [], ast.parse(src, path)
    for node in ast.walk(tree):
        args = []
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            args = [node.right]
        elif isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", "")) in ("open", "Path", "read_text"):
            args = node.args
        for a in args:
            if isinstance(a, ast.Constant) and isinstance(a.value, str) and re.match(r"(docs|plans)/.+\.md$", a.value):
                hits.append(a.value)
    return hits


def prose_read_errors(sources):
    """sources: {path: python source} for scripts/ and tests/."""
    return [f"{p}: reads {h} as a path; assert on code or data, not on a prose doc" for p, s in sorted(sources.items())
            for h in prose_reads(p, s) if (p, h) not in PROSE_READ_KNOWN]


def agent_text_repo_errors(files):
    texts = {f: (ROOT / f).read_text(encoding="utf-8") for f in files if is_agent_text(f) or f == "README.md"}
    py = {f: (ROOT / f).read_text(encoding="utf-8") for f in files if f.endswith(".py") and f.startswith(("scripts/", "tests/"))}
    return plan_path_errors(files) + agent_text_errors(texts) + prose_read_errors(py)


# ---------- runners ----------
def tracked_files():
    out = subprocess.run(["git", "ls-files"], capture_output=True, text=True, cwd=ROOT).stdout.split()
    return [f for f in out if (ROOT / f).is_file()]


def override_errors(root=None):
    """Ryno 2026-10-19 4:31 PM ET: CEO tempo overrides (data/ceo_overrides.json) match their schema and tempo.py's
    rules: named branches, the CEO's quote, an expiry the same ET day. They are add-only (see loosening)."""
    import tempo
    root = root or ROOT
    p = root / "data/ceo_overrides.json"
    if not p.exists():
        return []
    try:
        errs = [f"data/ceo_overrides.json {e}" for e in validate(json.loads(p.read_text()), load_schema("ceo_overrides"))]
        tempo.load_overrides(root)
    except (OSError, ValueError, KeyError, TypeError) as err:
        errs = [f"data/ceo_overrides.json: {err}"]
    return errs


def window_errors(root=None):
    """Ryno 2026-11-25 7:49 PM ET: CEO tempo windows (data/tempo_windows.json) match their schema and tempo.py's rules:
    the CEO's quote, at most 8 days, after i44. They are add-only (see loosening)."""
    import tempo
    root = root or ROOT
    p = root / "data/tempo_windows.json"
    if not p.exists():
        return []
    try:
        errs = [f"data/tempo_windows.json {e}" for e in validate(json.loads(p.read_text()), load_schema("tempo_windows"))]
        tempo.load_windows(root)
    except (OSError, ValueError, KeyError, TypeError) as err:
        errs = [f"data/tempo_windows.json: {err}"]
    return errs


# ---------- Executive Assistant (Ryno 2026-10-19 5:28 PM ET: "EA applies ceo-approved only after my explicit yes in
# chat, quoted on the PR") ----------
EA_PREFIX = "Executive Assistant applying ceo-approved on Ryno's explicit instruction"
EA_QUOTE = re.compile(r'Ryno \(CEO\)[^\n]*\d{1,2}:\d{2} [AP]M ET[^\n]*"[^"\n]+"')
EA_FROM = "2026-10-19T17:28-04:00"  # the decision granting the EA this power
EA_RULE_FROM_PR = 109  # the first PR opened after that decision; older merges are not judged again (no retroactive failures)
ET_MINUTE = r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}-0[45]:00$"


def ea_quote_comment(body):
    """A PR comment that starts with the EA line and quotes Ryno word for word with his ET time."""
    return (body or "").startswith(EA_PREFIX) and bool(EA_QUOTE.search(body))


def ceo_decision_errors(root=None):
    """data/ceo_decisions.json: one record per PR that got ceo-approved. The EA's records carry Ryno's verbatim quote,
    when and where he said it, and a log line in bots/assistant.md. Add-only (see loosening)."""
    root = root or ROOT
    p = root / "data/ceo_decisions.json"
    if not p.exists():
        return ["data/ceo_decisions.json: missing (the EA's decision log)"]
    try:
        recs = json.loads(p.read_text())
    except ValueError as err:
        return [f"data/ceo_decisions.json: {err}"]
    errs = [f"data/ceo_decisions.json {e}" for e in validate(recs, load_schema("ceo_decisions"))]
    if errs:
        return errs
    log = (root / "bots/assistant.md").read_text() if (root / "bots/assistant.md").exists() else ""
    seen = set()
    for r in recs:
        n = r["pr"]
        if n in seen:
            errs.append(f"data/ceo_decisions.json: #{n} recorded twice")
        seen.add(n)
        if not r["evidence"].startswith(f"https://github.com/slopryno/slopworks/pull/{n}"):
            errs.append(f"data/ceo_decisions.json #{n}: evidence must link PR #{n}")
        if r["applied_by"] == "Executive Assistant":
            if not (r["quote"] or "").strip() or not r["said_at"] or not r.get("authority"):
                errs.append(f"data/ceo_decisions.json #{n}: the EA needs Ryno's verbatim quote, its ET time and the authority line")
            elif not (r["said_at"] <= r["applied_at"] and r["applied_at"] >= EA_FROM):
                errs.append(f"data/ceo_decisions.json #{n}: the EA applies the label after Ryno's yes, and only from {EA_FROM}")
            if f"[#{n}](" not in log:
                errs.append(f"data/ceo_decisions.json #{n}: no matching line in the log in bots/assistant.md")
    return errs


def ceo_label_errors(pr, labels, comments, decisions):
    """Fail closed: a PR from #109 on that carries ceo-approved needs a data/ceo_decisions.json record for it or an EA
    quote comment on it. Earlier PRs are not judged again."""
    if "ceo-approved" not in labels or pr < EA_RULE_FROM_PR:
        return []
    if any(d.get("pr") == pr and (d.get("quote") or "").strip() for d in decisions):
        return []
    if any(ea_quote_comment(c.get("body")) for c in comments):
        return []
    return [f"#{pr} has ceo-approved without Ryno's quoted yes: no data/ceo_decisions.json record and no comment "
            f"starting '{EA_PREFIX}' that quotes him with his ET time (only the Executive Assistant applies it)"]


def run_ceo_label():
    """On a PR (any label change too) and on each push to main. Any API failure fails the check (fail closed)."""
    n = os.environ.get("PR", "")
    if not n:
        pulls = gh("GET", f"/commits/{os.environ['SHA']}/pulls")
        if not pulls:
            print("ceo-label: no PR behind this push; nothing carries the label")
            return []
        n = str(pulls[0]["number"])
    labels = [l["name"] for l in gh("GET", f"/issues/{n}/labels")]
    comments, page = [], 1
    while True:
        batch = gh("GET", f"/issues/{n}/comments?per_page=100&page={page}")
        comments += batch
        if len(batch) < 100:
            break
        page += 1
    decisions = json.loads((ROOT / "data/ceo_decisions.json").read_text())
    return ceo_label_errors(int(n), labels, comments, decisions)


def tempo_errors(root=None):
    """i44 (Ryno 2026-10-18): data/tempo.json must equal what the records give, and no merged PR since the decision
    may have gone over its day's limit (18 a day normal, 3 a day slowed). Refusals are logged in data/refusals.json."""
    import tempo
    root = root or ROOT
    errs = []
    load = lambda n: json.loads((root / f"data/{n}.json").read_text())
    for name in ("tempo", "refusals"):
        try:
            errs += [f"data/{name}.json {e}" for e in validate(load(name), load_schema(name))]
        except (OSError, ValueError) as err:
            errs.append(f"data/{name}.json: {err}")
    if errs:
        return errs
    want = tempo.derive(load("wins"), load("aars"))
    if load("tempo") != want:
        errs.append("data/tempo.json doesn't match data/wins.json and data/aars.json; run scripts/wins.py (or scripts/tempo.py)")
    errs += [f"tempo: {v}" for v in want["violations"]]
    return errs


# ---------- blast radius (Ryno, 2026-10-18 10:48 PM ET, i46): additions only, these only tighten ----------
BLAST_SHARED = ("scripts/", ".github/", "data/schema/", "site/style.css", "site/sheets.css", ".gitignore")  # shared by every page, feed, record or run
BLAST_FIELDS = ("Scope", "Could break", "Rollback", "Size")  # the template in bots/atlas.md
BLAST_SIZES = ("small", "medium", "large")
BLAST_CHECKERS = ("Trial", "Lens")
BLAST_RESULTS = ("matched", "bigger", "smaller")


def blast_shared(paths):
    return [p for p in paths if p.startswith(BLAST_SHARED) or p in BLAST_SHARED]


def blast_note_errors(text):
    """Problems with an Atlas blast-radius note: 'Blast radius: Atlas', then Scope, Could break, Rollback and Size lines."""
    if not re.match(r"^\s*Blast radius:\s*Atlas\b", text or "", re.I):
        return ["the note must start with 'Blast radius: Atlas'"]
    errs = [f"the note needs a '{f}: ...' line" for f in BLAST_FIELDS
            if not re.search(rf"^\s*{re.escape(f)}:\s*\S", text, re.M | re.I)]
    size = re.search(r"^\s*Size:\s*(\w+)", text, re.M | re.I)
    if size and size.group(1).lower() not in BLAST_SIZES:
        errs.append(f"Size must be one of {', '.join(BLAST_SIZES)}, not {size.group(1)!r}")
    return errs


def blast_size(text):
    m = re.search(r"^\s*Size:\s*(small|medium|large)\b", text or "", re.M | re.I)
    return m.group(1).lower() if m else None


def blast_radius_errors(paths, pr_body, comments):
    """A PR that touches shared paths merges only after Atlas, not the maker, posts a blast-radius note on it."""
    shared = blast_shared(paths)
    if not shared:
        return []
    m = re.search(r"^\s*Maker:\s*(\S+)", pr_body or "", re.M | re.I)
    if m and _role(m.group(1)) == "Atlas":
        return ["Atlas made this PR, so it can't assess its own blast radius; another role builds shared-path changes"]
    notes = [c.get("body", "") for c in trusted(comments) if re.match(r"^\s*Blast radius:\s*Atlas\b", c.get("body", ""), re.I)]
    if not notes:
        return [f"missing Atlas blast-radius note (shared paths: {', '.join(shared[:5])}); see bots/atlas.md"]
    return [f"Atlas blast-radius note: {e}" for e in blast_note_errors(notes[-1])]


def blast_check_errors(root=None):
    """data/blast_checks.json: Trial or Lens compares Atlas's prediction with what happened, after the PR merged."""
    root = root or ROOT
    p = root / "data/blast_checks.json"
    if not p.exists():
        return []
    try:
        checks = json.loads(p.read_text())
    except ValueError as err:
        return [f"data/blast_checks.json: {err}"]
    errs = [f"data/blast_checks.json {e}" for e in validate(checks, load_schema("blast_checks"))]
    if errs or not isinstance(checks, list):
        return errs
    merged = {int(str(w.get("pr", "")).rsplit("/", 1)[-1]) for w in json.loads((root / "data/wins.json").read_text())
              if str(w.get("pr", "")).rsplit("/", 1)[-1].isdigit()}
    for c in checks:
        if c.get("pr") not in merged:
            errs.append(f"data/blast_checks.json: PR {c.get('pr')} isn't merged (compare after merge)")
        if c.get("by") not in BLAST_CHECKERS:
            errs.append(f"data/blast_checks.json PR {c.get('pr')}: by must be Trial or Lens")
    seen = [c.get("pr") for c in checks]
    errs += [f"data/blast_checks.json: PR {n} checked twice" for n in sorted({n for n in seen if seen.count(n) > 1})]
    return errs


# ---------- page weight with images (Ryno, 2026-10-20 7:27 AM ET: "Yes, count avatar images in the page budget and slim the
# Team page down"): a page's weight is its HTML, the site CSS, and every same-site image it loads, each file once ----------
IMG_REF = re.compile(r'\b(?:src|href)="([^"#?]+\.(?:svg|png|jpe?g|webp|gif|avif|ico))"', re.I)
IMG_SRCSET = re.compile(r'\bsrcset="([^"]+)"', re.I)
CSS_URL = re.compile(r'url\(\s*[\'"]?([^\'")#?]+)', re.I)


def page_images(rel, doc):
    """{site-relative path} of the same-site images a built page loads (img src, srcset, icon links); external URLs skipped."""
    import posixpath
    refs = IMG_REF.findall(doc) + [u.split()[0] for s in IMG_SRCSET.findall(doc) for u in s.split(",") if u.strip()]
    base = posixpath.dirname(rel)
    return {posixpath.normpath(posixpath.join(base, r)) for r in refs if not re.match(r"(?:[a-z]+:)?//|data:|[a-z]+:", r, re.I)}


def page_weight(rel, doc, css_bytes, root=None):
    """(bytes, missing): HTML + CSS + each same-site image once; missing lists image paths that don't exist."""
    site = (root or ROOT) / "site"
    total, missing = len(doc.encode()) + css_bytes, []
    for img in sorted(page_images(rel, doc)):
        f = site / img
        if f.is_file():
            total += f.stat().st_size
        else:
            missing.append(img)
    return total, missing


CSS_LINK = re.compile(r'<link\b[^>]*\brel="stylesheet"[^>]*\bhref="([^"#?]+\.css)"', re.I)


def page_css(rel, doc, site):
    """{site-relative path} of the stylesheets a page loads: site/style.css always (every page links it), plus every same-site
    stylesheet the page links, such as sheets.css on the character sheets (card back, Oct 20 3:06 PM ET). A shared
    stylesheet counts on the pages that load it, not on every page."""
    import posixpath
    base = posixpath.dirname(rel)
    linked = {posixpath.normpath(posixpath.join(base, h)) for h in CSS_LINK.findall(doc) if not re.match(r"(?:[a-z]+:)?//|data:", h, re.I)}
    return {"style.css"} | {c for c in linked if (site / c).is_file()}


def css_weight(names, site):
    """Bytes of those stylesheets plus each same-site image their url() loads."""
    total = 0
    for n in names:
        f = site / n
        if not f.is_file():
            continue
        total += f.stat().st_size
        total += sum((site / u).stat().st_size for u in set(CSS_URL.findall(f.read_text()))
                     if not re.match(r"(?:[a-z]+:)?//|data:", u, re.I) and (site / u).is_file())
    return total


def page_weight_errors(root=None, limit=None):
    """Every built page, images included, stays within PATTERNS['max_page_bytes']: its HTML, the stylesheets it loads
    (with their url() images) and each same-site image it loads."""
    site, errs = (root or ROOT) / "site", []
    limit = limit or PATTERNS["max_page_bytes"]
    for p in sorted(site.rglob("*.html")):
        rel = str(p.relative_to(site))
        doc = p.read_text()
        total, missing = page_weight(rel, doc, css_weight(page_css(rel, doc, site), site), root)
        errs += [f"site/{rel}: loads missing image {m}" for m in missing]
        if total > limit:
            errs.append(f"site/{rel}: page weight with images {total:,} bytes is over the {limit // 1024} KB budget")
    return errs


# ---------- character sheets as the card back (Ryno, 2026-10-20 3:06 PM ET: "Go with B, the card back") ----------
def sheet_errors(root=None):
    """Each sheet links the shared site/sheets.css, has no inline <style>, and its quest note carries no date (scripts/sheets.py)."""
    import sheets
    site = (root or ROOT) / "site"
    return sheets.errors({str(p.relative_to(site)): p.read_text() for p in site.glob("team/*/index.html")})


# ---------- role skills (Ryno, 2026-10-19 10:06 PM ET): every skill in bots/*.md is in the pinned data/skills.json ----------
def skills_errors(root=None):
    import skills
    return skills.errors(root, validate)


# ---------- Quest board (the public roadmap): every quest and oath links a real record, moves forward, is judged once ----------
def roadmap_errors(root=None):
    import roadmap
    return roadmap.errors(root, validate)


# ---------- training tracks (Ryno, 2026-10-20 7:05 AM ET): sourced modules and one graded audit per role, no XP ----------
def track_errors(root=None):
    import skills
    return skills.track_errors(root, validate)


# ---------- training plan (Ryno, 2026-10-19 7:27 AM ET, i59): additions only, these only tighten ----------
DERIVED = re.compile(r'^\s*Derived:\s*count\s+(\S+)(?:\s+"([^"]*)")?\s*=\s*(\d+)\s*$', re.M)


def derived_count(path, pattern=None, root=None):
    """The one command a Derived: line may name: list items in a JSON file, or lines matching a regex."""
    p = (root or ROOT) / path
    if not str(p.resolve()).startswith(str((root or ROOT).resolve())) or not p.is_file():
        raise ValueError(f"{path} isn't a file in the repo")
    if pattern is not None:
        return sum(1 for l in p.read_text().splitlines() if re.search(pattern, l))
    return len(json.loads(p.read_text()))


def derived_errors(text, root=None):
    """Re-run every 'Derived: count <file> ["regex"] = N' line in a sign-off; a mismatch or a bad line is an error."""
    errs = []
    for path, pattern, want in DERIVED.findall(text or ""):
        try:
            got = derived_count(path, pattern or None, root)
        except (OSError, ValueError, re.error) as err:
            errs.append(f"Derived line for {path}: {err}")
            continue
        if got != int(want):
            errs.append(f"Derived: count {path}{' ' + repr(pattern) if pattern else ''} is {got}, not {want}")
    return errs


def lens_derived_errors(comments, root=None):
    """Lens's latest sign-off must carry at least one Derived: line, and every Derived: line must re-run to its number."""
    lens = [c.get("body", "") for c in trusted(comments) if re.match(r"^\s*Sign-off:\s*(Lens|Verify)\b", c.get("body", ""), re.I)]
    if not lens:
        return []
    if not DERIVED.search(lens[-1]):
        return ["Lens's sign-off needs at least one 'Derived: count <file> = N' line (training plan, i59)"]
    return [f"Lens's sign-off: {e}" for e in derived_errors(lens[-1], root)]


def objective_loop_errors(objectives, ideas):
    """Close the loop: an objective tied to a shipped, rejected or vetoed idea is stale and must be closed or replaced."""
    state = {i["id"]: i.get("state") for i in ideas}
    return [f"data/objectives.json: {o['role']}'s objective is tied to {o['idea']}, which is {state[o['idea']]}; close or replace it"
            for o in objectives if o.get("idea") in state and state[o["idea"]] in ("shipped", "no", "vetoed")]


def drill_errors(root=None):
    """data/drills.json: each re-derive drill names who answered and who checked, and they differ."""
    root = root or ROOT
    p = root / "data/drills.json"
    if not p.exists():
        return []
    try:
        drills = json.loads(p.read_text())
    except ValueError as err:
        return [f"data/drills.json: {err}"]
    errs = [f"data/drills.json {e}" for e in validate(drills, load_schema("drills"))]
    for d in drills if isinstance(drills, list) and not errs else []:
        if d["by"] == d["checked_by"]:
            errs.append(f"data/drills.json {d['id']}: {d['by']} can't check its own drill")
    return errs



def state_runs_errors(root=None):
    """Training plan (i59): state.json's last_run must match the newest day in runs.json, and last_status
    must match that day's run. The Oct 20/21 interrupted runs left no record; heartbeat notices a miss, and
    this check keeps the two files from drifting after a skip or failure is written down."""
    root = root or ROOT
    try:
        state = json.loads((root / "data/state.json").read_text())
        runs = json.loads((root / "data/runs.json").read_text())
    except (OSError, ValueError) as err:
        return [f"data/state.json or data/runs.json: {err}"]
    if not runs:
        return []
    newest = max(r["date"] for r in runs)
    errs = []
    if state.get("last_run") != newest:
        errs.append(f"data/state.json: last_run is {state.get('last_run')!r}, but data/runs.json's newest day is {newest}")
    day = [r for r in runs if r["date"] == newest]
    # Prefer a daily run's status when several kinds share the day
    pick = next((r for r in day if r.get("kind") == "daily"), day[0])
    if state.get("last_status") != pick.get("status"):
        errs.append(
            f"data/state.json: last_status is {state.get('last_status')!r}, "
            f"but data/runs.json {pick.get('id')} is {pick.get('status')!r}"
        )
    return errs


def training_errors(root=None):
    root = root or ROOT
    load = lambda n: json.loads((root / f"data/{n}.json").read_text())
    return objective_loop_errors(load("objectives"), load("ideas")) + drill_errors(root) + state_runs_errors(root)


# ---------- team calendar (Ryno, 2026-10-19 9:34 PM ET): holiday character themes need plan, design and review on the calendar ----------
CAL_OWNERS_EXTRA = {"Ryno", "Pixel", "Core"}  # the CEO, and Forge's specialists (bots/forge.md)
CAL_STEPS = ("plan", "design", "review", "ceo-yes")  # required before a holiday avatar set can exist or a switch be configured
CAL_DESIGNERS = {"Polish", "Sketch", "Pixel"}
CAL_REVIEWERS = {"Lens", "Critic", "Trial"}
CAL_TITLE_WORDS, CAL_NOTE_WORDS = 8, 20  # Comms: a calendar entry is a glance, not a paragraph


CAL_AVATAR_DIRS_OK = {"still"}  # still/: motionless copies of the current set for long lists (bot/design-holiday-blobs), not a set


def avatar_seasons(root=None):
    """{season: ((m, d), (m, d))} from scripts/avatars.py SEASONS, the date switch the daily run uses, read without importing it."""
    import ast
    p = (root or ROOT) / "scripts/avatars.py"
    if not p.exists():
        return {}
    for node in ast.walk(ast.parse(p.read_text())):
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "SEASONS" for t in node.targets):
            return ast.literal_eval(node.value)
    return {}


def avatar_sets(root=None):
    """{set: [files]} for holiday avatar files: site/assets/avatars/<role>-<set>.svg or site/assets/avatars/<set>/<role>.svg."""
    base, out = (root or ROOT) / "site/assets/avatars", {}
    if not base.is_dir():
        return out
    for f in sorted(base.rglob("*.svg")):
        rel = f.relative_to(base)
        if len(rel.parts) > 1 and rel.parts[0] in CAL_AVATAR_DIRS_OK:
            continue
        name = rel.parts[-2] if len(rel.parts) > 1 else (rel.stem.split("-", 1)[1] if "-" in rel.stem else None)
        if name:
            out.setdefault(name, []).append(str(rel))
    return out


def ics_errors(text):
    """site/calendar.ics: CRLF line ends, folded at 75 octets, balanced blocks, unique UIDs, and no personal data in it."""
    errs = []
    if "\n" in text.replace("\r\n", ""):
        errs.append("site/calendar.ics: every line must end in CRLF")
    lines = text.split("\r\n")
    errs += [f"site/calendar.ics: line {n + 1} is over 75 octets" for n, l in enumerate(lines) if len(l.encode()) > 75]
    if not text.startswith("BEGIN:VCALENDAR\r\n") or not text.endswith("END:VCALENDAR\r\n"):
        errs.append("site/calendar.ics: must be one VCALENDAR")
    if text.count("BEGIN:VEVENT") != text.count("END:VEVENT"):
        errs.append("site/calendar.ics: unbalanced VEVENT blocks")
    uids = [l[4:] for l in lines if l.startswith("UID:")]
    if len(uids) != len(set(uids)) or len(uids) != text.count("BEGIN:VEVENT"):
        errs.append("site/calendar.ics: every event needs one unique UID")
    return errs


def calendar_errors(root=None):
    """data/calendar.json: schema, owners, word limits, done-not-in-the-future, routines that exist, and the holiday rule:
    a holiday avatar set on disk, or a theme with switch dates, needs plan, design, review and Ryno's yes on the calendar,
    in order, by the switch; design and review by different roles; placeholders stay plan-only with no set or switch."""
    root = root or ROOT
    p = root / "data/calendar.json"
    sets = avatar_sets(root)
    if not p.exists():
        return [f"site/assets/avatars: holiday set '{s}' has no data/calendar.json plan, design and review" for s in sets]
    try:
        cal = json.loads(p.read_text())
        sched = json.loads((root / "data/schedule.json").read_text())
        state = json.loads((root / "data/state.json").read_text())
    except ValueError as err:
        return [f"data/calendar.json: {err}"]
    errs = [f"data/calendar.json {x}" for x in validate(cal, json.loads((root / "data/schema/calendar.schema.json").read_text()))]
    if errs:
        return errs
    import datetime as _dt
    day = lambda s: _dt.date.fromisoformat(s)
    try:
        for x in cal["events"]:
            day(x["date"])
        for t in cal["themes"]:
            for k in ("switch_on", "switch_off", "live_from"):
                if t.get(k):
                    day(t[k])
        day(cal["recurring_from"])
    except ValueError as err:
        return [f"data/calendar.json: bad date ({err})"]
    today = day(state.get("updated") or state["last_run"])
    owners = {m.group(1) for f in (root / "bots").glob("*.md") if (m := re.match(r"#\s*(\w+)", f.read_text()))} | CAL_OWNERS_EXTRA
    sched_ids = {i["id"] for i in sched["items"]}
    errs += [f"data/calendar.json duplicate id {i}" for i in duplicate_ids(cal["events"])]
    errs += [f"data/calendar.json duplicate theme {i}" for i in duplicate_ids(cal["themes"])]
    for r in cal["recurring"]:
        if r["schedule_id"] not in sched_ids:
            errs.append(f"data/calendar.json recurring {r['schedule_id']}: not an item in data/schedule.json")
        if r["owner"] not in owners:
            errs.append(f"data/calendar.json recurring {r['schedule_id']}: owner {r['owner']} isn't a role")
    themes = {t["id"]: t for t in cal["themes"]}
    for x in cal["events"]:
        i = x["id"]
        for who in [x["owner"]] + list(x.get("with", [])):
            if who not in owners:
                errs.append(f"data/calendar.json {i}: {who} isn't a role (bots/*.md) or Ryno")
        if word_count(x["title"]) > CAL_TITLE_WORDS:
            errs.append(f"data/calendar.json {i}: title over {CAL_TITLE_WORDS} words")
        if word_count(x.get("note", "")) > CAL_NOTE_WORDS:
            errs.append(f"data/calendar.json {i}: note over {CAL_NOTE_WORDS} words")
        if x["status"] == "done" and day(x["date"]) > today:
            errs.append(f"data/calendar.json {i}: marked done on {x['date']}, after the newest record ({today})")
        if (x["type"] == "holiday-theme") != bool(x.get("theme")) or bool(x.get("theme")) != bool(x.get("step")):
            errs.append(f"data/calendar.json {i}: holiday-theme events, and only they, carry a theme and a step")
        if x.get("theme") and x["theme"] not in themes:
            errs.append(f"data/calendar.json {i}: theme {x['theme']} isn't in themes")
        if x.get("step") == "ceo-yes" and x["owner"] != "Ryno":
            errs.append(f"data/calendar.json {i}: only Ryno gives the yes on a holiday theme")
    by_set = {}
    for t in cal["themes"]:
        tid, steps = t["id"], {}
        for x in cal["events"]:
            if x.get("theme") == tid:
                steps.setdefault(x["step"], []).append(x)
        if t["status"] == "placeholder":
            if any(t.get(k) for k in ("avatar_set", "switch_on", "switch_off", "live_from")):
                errs.append(f"data/calendar.json theme {tid}: a placeholder has no avatar set or switch until Ryno says yes")
            if set(steps) - {"plan"} or any(x["status"] == "done" for x in steps.get("plan", [])):
                errs.append(f"data/calendar.json theme {tid}: a placeholder only has planned plan events")
            if not steps:
                errs.append(f"data/calendar.json theme {tid}: a placeholder needs its plan date on the calendar")
            continue
        if t.get("avatar_set"):
            by_set[t["avatar_set"]] = tid
        if not (t.get("switch_on") and t.get("switch_off")) or day(t["switch_off"]) < day(t["switch_on"]):
            errs.append(f"data/calendar.json theme {tid}: a {t['status']} theme needs switch_on on or before switch_off")
            continue
        for s in CAL_STEPS:
            if s not in steps:
                errs.append(f"data/calendar.json theme {tid}: switch configured without a {s} event on the calendar")
        if any(s not in steps for s in CAL_STEPS):
            continue
        first = {s: min(day(x["date"]) for x in steps[s]) for s in CAL_STEPS}
        last = {s: max(day(x["date"]) for x in steps[s]) for s in CAL_STEPS}
        start = max(day(t["switch_on"]), day(t["live_from"])) if t.get("live_from") else day(t["switch_on"])
        if not first["plan"] <= first["design"] <= first["review"]:
            errs.append(f"data/calendar.json theme {tid}: plan, design and review must be in that order")
        if last["review"] > start or last["ceo-yes"] > start:
            errs.append(f"data/calendar.json theme {tid}: review and Ryno's yes must be on or before the switch ({start})")
        if not t.get("live_from") and (start - last["review"]).days < 7:
            errs.append(f"data/calendar.json theme {tid}: review at least a week before the switch (or record a late start in live_from)")
        designers = {w for x in steps["design"] for w in [x["owner"]] + list(x.get("with", []))}
        reviewers = {w for x in steps["review"] for w in [x["owner"]] + list(x.get("with", []))}
        if not designers <= CAL_DESIGNERS or not reviewers <= CAL_REVIEWERS or designers & reviewers:
            errs.append(f"data/calendar.json theme {tid}: design by Polish or Sketch, review by Lens or Critic, never the same role")
    for s, files in sets.items():
        if s not in by_set:
            errs.append(f"site/assets/avatars: holiday set '{s}' ({len(files)} files) has no scheduled theme with plan, design and review on data/calendar.json")
    md = lambda v: (day(v).month, day(v).day)
    for season, (on, off) in avatar_seasons(root).items():
        mine = [t for t in cal["themes"] if t["status"] != "placeholder" and t.get("avatar_set") == season and t.get("switch_on")]
        if not mine:
            errs.append(f"scripts/avatars.py: season '{season}' switches with no scheduled theme on data/calendar.json (plan, design, review, Ryno's yes)")
            continue
        for t in mine:
            if (md(t["switch_on"]), md(t["switch_off"])) != (tuple(on), tuple(off)):
                errs.append(f"data/calendar.json theme {t['id']}: window {t['switch_on']} to {t['switch_off']} doesn't match scripts/avatars.py SEASONS['{season}'] {on} to {off}")
        if not any(day(t["switch_off"]) >= today for t in mine):
            errs.append(f"data/calendar.json: season '{season}' has no current or upcoming theme; add next year's plan, design, review and yes")
    ics = root / "site/calendar.ics"
    if ics.exists():
        errs += ics_errors(ics.read_bytes().decode())
    return errs


# ---------- no CEO quotes on the site (Ryno, Oct 21, 2026, 8:51 AM ET) ----------
def ceo_quote_errors(root=None):
    """Built pages, feeds and the calendar never quote Ryno: not his recorded words (data/ceo_decisions.json,
    data/ceo_overrides.json, or any quote attributed to him in the data), and no quote attributed to him at all. His exact
    words and their ET time stay on the PR and in the records; build.py renders a neutral line instead (scripts/ceo_quotes.py)."""
    import ceo_quotes
    root = root or ROOT
    reg = ceo_quotes.registry(root)
    errs = []
    for p in sorted((root / "site").rglob("*")):
        rel = p.relative_to(root).as_posix()
        if not p.is_file() or not rel.endswith((".html", ".xml", ".json", ".txt", ".ics")):
            continue
        for q in ceo_quotes.hits(ceo_quotes.page_text(rel, p.read_text(errors="ignore")), reg):
            errs.append(f"{rel}: quotes the CEO ({q[:60]!r}); say what he decided, not his words (his quote stays on the PR)")
    return errs


def run_repo():
    errs = []
    files = tracked_files()
    data = {}
    for name in DATA_FILES:
        p = ROOT / f"data/{name}.json"
        try:
            data[name] = json.loads(p.read_text())
        except Exception as e:
            errs.append(f"data/{name}.json: {e}")
            continue
        errs += [f"data/{name}.json {e}" for e in validate(data[name], load_schema(name))]
        if isinstance(data[name], list):
            errs += [f"data/{name}.json duplicate id {d}" for d in duplicate_ids(data[name])]
    urls = []
    for name in ("updates", "issues"):
        for e in data.get(name, []):
            for key in ("source", "fixed_source"):
                if e.get(key):
                    urls.append(e[key])
                    if bad_source(e[key]):
                        errs.append(f"data/{name}.json {e.get('id')}: {key} {bad_source(e[key])}")
                    errs += forum_source_errors(name, e, key)
    if os.environ.get("LINKCHECK") == "1":
        errs += live_link_errors(urls)
        errs += forum_live_errors(urls)
    for f in files:
        if blocked_file(f):
            errs.append(f"{f}: this file type must never be committed")
        if (ROOT / f).stat().st_size > PATTERNS["max_file_bytes"]:
            errs.append(f"{f}: over 1 MB")
        if f == "scripts/patterns.json" or f.endswith((".png", ".jpg", ".ico", ".webp")):
            continue
        text = (ROOT / f).read_text(errors="ignore")
        errs += [f"{f}: possible secret ({n}: {s})" for n, s in secret_hits(text)]
        if f.startswith(("data/", "site/")) and f != "data/schema/allowed_handles.json":
            errs += [f"{f}: personal data ({n}: {s})" for n, s in pii_hits(text)]
    errs += idea_errors(data.get("ideas", []))
    errs += chat_errors(data.get("chat", []), data.get("ideas", []))
    errs += alumni_errors(data.get("alumni", []), data.get("schedule", {}))
    errs += research_errors(data.get("research", []), data.get("schedule", {}), data.get("ideas", []))
    errs += showcase_errors(data)
    errs += aar_errors(data.get("aars", []), data.get("chat", []), data.get("runs", []))
    errs += chat_future_errors(data.get("chat", []))
    errs += tempo_errors()
    errs += override_errors()
    errs += window_errors()
    errs += ceo_decision_errors()
    errs += blast_check_errors()
    errs += training_errors()
    errs += skills_errors()
    errs += page_weight_errors()  # Ryno 2026-10-20 7:27 AM ET: images count toward the page budget
    errs += sheet_errors()  # Ryno 2026-10-20 3:06 PM ET: the card back
    errs += track_errors()
    errs += comms_feed_errors(files)
    errs += word_limit_errors()
    errs += voice_errors()
    errs += calendar_errors()
    errs += ceo_quote_errors()
    errs += roadmap_errors()
    errs += coauthor_file_errors(files)
    for f in files:
        if f.startswith("site/") and f.endswith(".css"):
            errs += motion_errors((ROOT / f).read_text(), f)
    for f in files:
        if f.startswith("site/") and f.endswith(".html"):
            doc = (ROOT / f).read_text()
            errs += [f"{f}: a11y: {i}" for i in a11y_issues(doc)]
            css = sum((ROOT / "site" / c).stat().st_size for c in page_css(f[5:], doc, ROOT / "site"))  # the stylesheets this page loads
            if len(doc.encode()) + css > PATTERNS["max_page_bytes"]:
                errs.append(f"{f}: page weight over {PATTERNS['max_page_bytes'] // 1024} KB budget")
    sched = ROOT / "site/schedule/index.html"
    if sched.exists() and "schedule" in data:
        page = sched.read_text()
        for item in data["schedule"]["items"]:
            if html_escape(item["when"]) not in page or html_escape(item["what"]) not in page:
                errs.append(f"site/schedule: out of sync with data/schedule.json ({item['id']})")
    errs += lean_errors(files, {f: (ROOT / f).stat().st_size for f in files}, tracked_ignored())
    errs += agent_text_repo_errors(files)
    return errs


def html_escape(s):
    import html as h
    return h.escape(s, quote=True)


def shipped_in_errors():
    """Ryno 2026-10-20 11:02 AM ET: "Yes, let same-day incident write-ups through the PR limit". An AAR that newly
    carries shipped_in rode that exception past the day's limit, so its PR must be a same-day-AAR-only PR (one new
    same-day entry in data/aars.json and its Team chat thread, plus derived records and the rebuilt site), and
    shipped_in must be this PR's number (tempo.aar_exception_problems). Runs on pull requests in CI."""
    import tempo
    from datetime import datetime
    from zoneinfo import ZoneInfo
    base, head = pr_context()
    m = re.match(r"refs/pull/(\d+)/", os.environ.get("GITHUB_REF", ""))

    def show(ref, path):
        out = subprocess.run(["git", "show", f"{ref}:{path}"], capture_output=True, text=True, cwd=ROOT).stdout
        return json.loads(out) if out.strip() else []
    base_aars, head_aars = show(base, "data/aars.json"), show(head, "data/aars.json")
    had = {a.get("id") for a in base_aars if a.get("shipped_in")}
    newly = [a for a in head_aars if a.get("shipped_in") and a.get("id") not in had]
    if not newly:
        return []
    if not m:
        return [f"data/aars.json {a.get('id')}: shipped_in needs the pull request number (GITHUB_REF)" for a in newly]
    day = datetime.now(ZoneInfo("America/New_York")).strftime("%Y-%m-%d")
    probs = tempo.aar_exception_problems(changed(base, head), base_aars, head_aars, show(base, "data/chat.json"),
                                         show(head, "data/chat.json"), day, int(m.group(1)))
    return [f"data/aars.json {newly[0].get('id')}: shipped_in marks a same-day-AAR-only PR, but this PR {p}" for p in probs]


def pr_context():
    return os.environ["BASE"], os.environ["HEAD"]


def changed(base, head):
    out = subprocess.run(["git", "diff", "--name-only", base, head], capture_output=True, text=True, cwd=ROOT).stdout
    return [l for l in out.splitlines() if l]


def gh(method, path, body=None):
    req = urllib.request.Request(f"https://api.github.com/repos/{os.environ['REPO']}{path}", method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {os.environ['GH_TOKEN']}", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read() or b"null")


def flag_ceo(reason):
    n = os.environ["PR"]
    labels = [l["name"] for l in gh("GET", f"/issues/{n}/labels")]
    if "needs-ceo" not in labels:
        gh("POST", f"/issues/{n}/labels", {"labels": ["needs-ceo"]})
        gh("POST", f"/issues/{n}/comments", {"body": f"@slopryno this PR needs your call (`needs-ceo`).\n\n{reason}\n\nNothing here merges until you decide. Add `ceo-approved` to let it through, or close it."})


def review_deferred(pr):
    """A draft can't merge, and marking it ready re-runs CI, so the sign-off check waits for that run."""
    return pr.get("draft") is True


def run_review_gate():
    base, head = pr_context()
    comments = []
    page = 1
    while True:
        batch = gh("GET", f"/issues/{os.environ['PR']}/comments?per_page=100&page={page}")
        comments += batch
        if len(batch) < 100:
            break
        page += 1
    pr = gh("GET", f"/pulls/{os.environ['PR']}")
    if review_deferred(pr):
        print("review-gate: draft PR, sign-offs are checked when it is marked ready for review")
        return []
    errs = review_gate(changed(base, head), pr.get("body") or "", comments)
    vis = screenshot_team_review_errors(changed(base, head), pr.get("body") or "", comments, branch=(pr.get("head") or {}).get("ref"))
    errs += [e for e in vis if e not in errs]
    errs += blast_radius_errors(changed(base, head), pr.get("body") or "", comments)
    errs += lens_derived_errors(comments)
    errs += coauthor_text_errors(pr.get("title") or "", f"PR {os.environ.get('PR', '?')} title")
    errs += coauthor_text_errors(pr.get("body") or "", f"PR {os.environ.get('PR', '?')} body")
    errs += perf_proof_errors(pr.get("title") or "", pr.get("body") or "", f"PR {os.environ.get('PR', '?')}")
    errs += body_line_errors(pr.get("body") or "", pr.get("created_at"), f"PR {os.environ.get('PR', '?')}")
    errs += brand_check_errors(changed(base, head), comments, pr.get("created_at"))
    errs += coauthor_commit_errors(base, head)
    repeat = {r: n for r, n in block_count(comments).items() if n >= 2}
    if repeat:
        flag_ceo("Disagreement: " + ", ".join(f"{r} blocked {n} times" for r, n in repeat.items()) + ". Each side's position is in the comments above.")
    return errs


def run_guardrail_gate():
    base, head = pr_context()
    if subprocess.run(["git", "cat-file", "-e", f"{base}:scripts/check.py"], cwd=ROOT).returncode != 0:
        print("guardrail-gate: bootstrap PR (gate not on base yet); skipping")
        return []
    loose = [p for p in changed(base, head) if loosening(p, *_diff_lines(base, head, p))]
    if not loose:
        return []
    labels = [l["name"] for l in gh("GET", f"/issues/{os.environ['PR']}/labels")]
    if "ceo-approved" in labels:
        print("guardrail-gate: loosening approved by CEO label")
        return []
    flag_ceo("Safety case: this PR may loosen a guardrail in: " + ", ".join(f"`{p}`" for p in loose))
    return [f"loosens a guardrail: {p} (labeled needs-ceo)" for p in loose]


def run_paths():
    branch = os.environ.get("BRANCH", "")
    aar = shipped_in_errors() if os.environ.get("BASE") else []  # Ryno 2026-10-20 11:02 AM ET: the same-day AAR exception
    if aar:
        return aar
    if not branch.startswith("bot/data-"):
        return []
    base, head = pr_context()
    return [f"{p}: bot/data-* PRs may only touch data/ and site/" for p in changed(base, head)
            if not p.startswith(("data/", "site/")) or p.startswith("data/schema/")]


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "repo"
    if cmd == "x-draft":
        problems = x_draft_errors(" ".join(sys.argv[2:]))
        print("\n".join(problems) or "x-draft: ok")
        sys.exit(1 if problems else 0)
    if cmd == "ceo-label":
        try:
            problems = run_ceo_label()
        except Exception as err:  # fail closed: no answer from GitHub is not a pass
            problems = [f"ceo-label: could not verify ({err})"]
        for p in problems:
            print(f"::error::{p}")
        print(f"ceo-label: {'FAIL' if problems else 'ok'} ({len(problems)} problems)")
        sys.exit(1 if problems else 0)
    errs = {"repo": run_repo, "paths": run_paths, "review-gate": run_review_gate, "guardrail-gate": run_guardrail_gate}[cmd]()
    for e in errs:
        print(f"::error::{e}")
    print(f"{cmd}: {'FAIL' if errs else 'ok'} ({len(errs)} problems)")
    sys.exit(1 if errs else 0)


if __name__ == "__main__":
    main()

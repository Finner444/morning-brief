#!/usr/bin/env python3
"""Morning brief: top 3 economics/markets stories -> phone (ntfy) + Alexa Flash Briefing + dashboard data.

Completely free: no API keys, no paid services.

Only headlines and the short teasers that publishers put in their free RSS feeds are read.
Paywalled articles are linked, never copied.
"""
import html, json, os, re, uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import feedparser
import requests

LONDON = ZoneInfo("Europe/London")
OUT = Path(os.environ.get("OUT_DIR", "docs"))
RUN_HOUR = int(os.environ.get("RUN_HOUR", "6"))  # earliest UK hour to publish
UA = "Mozilla/5.0 (compatible; MorningBrief/1.0; personal use)"
GN = "https://news.google.com/rss/search?hl=en-GB&gl=GB&ceid=GB:en&q="

# (name, url, base weight, max age in hours, watched writer?)  -- edit freely
FEEDS = [
    ("The Economist: Finance & economics", "https://www.economist.com/finance-and-economics/rss.xml", 3.0, 48, False),
    ("The Economist: Business", "https://www.economist.com/business/rss.xml", 2.0, 48, False),
    ("The Economist: Latest", "https://www.economist.com/latest/rss.xml", 1.5, 36, False),
    ("BBC Business", "https://feeds.bbci.co.uk/news/business/rss.xml", 2.0, 30, False),
    ("BBC Economy", "https://feeds.bbci.co.uk/news/business/economy/rss.xml", 2.0, 30, False),
    ("Guardian Business", "https://www.theguardian.com/uk/business/rss", 1.5, 30, False),
    ("Guardian Stock markets", "https://www.theguardian.com/business/stock-markets/rss", 1.5, 30, False),
    # Writers to watch (weights make them hard to miss)
    ("David Smith (EconomicsUK)", "https://www.economicsuk.com/feed/", 6.0, 24 * 7, True),
    ("David Smith (Sunday Times)", GN + "%22David+Smith%22+%22economics+editor%22+when:7d", 6.0, 24 * 7, True),
    ("Dieter Helm", "https://dieterhelm.co.uk/feed/", 4.0, 24 * 14, True),
    ("Dieter Helm (in the news)", GN + "%22Dieter+Helm%22+when:7d", 3.5, 24 * 7, True),
]

KEYWORDS = {"inflation": 1, "interest rate": 1, "bank of england": 1.5, "central bank": 1, "gdp": 1,
            "budget": 1, "gilt": 1, "ftse": 1, "stock": .8, "shares": .6, "markets": .6, "tariff": 1,
            "recession": 1, "productivity": .8, "unemployment": .8, "sterling": .6, "energy": .5,
            "oil": .5, "trade": .4, "ecb": .8, "federal reserve": .8}

def clean(text, limit=420):
    text = html.unescape(re.sub(r"<[^>]+>", " ", text or ""))
    return re.sub(r"\s+", " ", text).strip()[:limit]


def load_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def fetch_all():
    items, ok, failed = [], 0, []
    now = datetime.now(timezone.utc)
    for name, url, weight, max_age, watched in FEEDS:
        try:
            r = requests.get(url, headers={"User-Agent": UA}, timeout=20)
            r.raise_for_status()
            parsed = feedparser.parse(r.content)
            if not parsed.entries:
                raise ValueError("no entries")
        except Exception as e:
            failed.append(name)
            print(f"  ! {name}: {e}")
            continue
        ok += 1
        for e in parsed.entries[:25]:
            t = e.get("published_parsed") or e.get("updated_parsed")
            when = datetime(*t[:6], tzinfo=timezone.utc) if t else now - timedelta(hours=12)
            age = (now - when).total_seconds() / 3600
            title, link = clean(e.get("title"), 200), e.get("link", "")
            if "news.google.com" in url:
                title = re.sub(r"\s+-\s+[^-]{2,40}$", "", title)
            if age > max_age or not title or not link:
                continue
            items.append({"source": name, "title": title, "link": link, "summary": clean(e.get("summary")),
                          "weight": weight, "age": age, "max_age": max_age, "watched": watched})
        print(f"  ok {name}")
    return items, ok, failed


def score(it):
    text = f"{it['title']} {it['summary']}".lower()
    kw = min(3.0, sum(v for k, v in KEYWORDS.items() if k in text))
    return it["weight"] + 2 * max(0.0, 1 - it["age"] / it["max_age"]) + kw


def pick_candidates(items, seen, n=12):
    out, keys, per = [], set(), {}
    for it in sorted(items, key=score, reverse=True):
        k = re.sub(r"\W+", "", it["title"].lower())[:60]
        if it["link"] in seen or k in keys or per.get(it["source"], 0) >= 3:
            continue
        keys.add(k)
        per[it["source"]] = per.get(it["source"], 0) + 1
        out.append(it)
        if len(out) == n:
            break
    return out


def speakable(text):
    """Make text sound right when a speaker reads it aloud."""
    t = re.sub(r"https?://\S+", "", text)
    for sym, word in (("£", "pounds"), ("$", "dollars"), ("€", "euros")):
        t = re.sub(re.escape(sym) + r"\s?([\d.,]+)\s?(bn|billion)\b", rf"\1 billion {word}", t, flags=re.I)
        t = re.sub(re.escape(sym) + r"\s?([\d.,]+)\s?(m|million)\b", rf"\1 million {word}", t, flags=re.I)
        t = re.sub(re.escape(sym) + r"\s?([\d.,]+)", rf"\1 {word}", t)
    t = t.replace("%", " per cent").replace("&", " and ")
    return re.sub(r"\s+", " ", t).strip()


def short(title, n=110):
    return title if len(title) <= n else title[:n].rsplit(" ", 1)[0] + "..."


# Free-to-read sites whose article pages we may read to find key figures.
# Paywalled sites (The Economist, The Times) are never fetched: for those only the public teaser is used.
FREE_SITES = ("bbc.co.uk", "bbc.com", "theguardian.com", "economicsuk.com", "dieterhelm.co.uk")
FIG = re.compile(r"(?:[£$€]\s?\d[\d.,]*\s?(?:bn|m|k|tn|billion|million|trillion)?\b|\d[\d.,]*\s?(?:%|per cent|percent|bn|billion|million|trillion|basis points|bps|percentage points)(?!\w)|\b\d{1,3}(?:,\d{3})+\b|\b\d+\.\d+\b)", re.I)


def fetch_article(url):
    host = re.sub(r"^https?://(www\.)?", "", url).split("/")[0]
    if not host.endswith(FREE_SITES):
        return []
    try:
        r = requests.get(url, headers={"User-Agent": UA}, timeout=15)
        r.raise_for_status()
    except Exception as e:
        print(f"  ! article page {host}: {e}")
        return []
    paras = [clean(p, 600) for p in re.findall(r"<p[^>]*>(.*?)</p>", r.text, re.S)]
    return [p for p in paras if len(p) > 60 and p.count(" ") > 8][:14]


def sentences(text):
    return [x.strip() for x in re.split(r"(?<=[.!?])\s+(?=[A-Z“\"£$€0-9])", text) if len(x.split()) >= 5]


def wordset(x):
    return set(re.findall(r"[a-z0-9]+", x.lower()))


def clip(x, n=28):
    """Keep a sentence short; if it has to be cut, keep the part around its first figure."""
    w = x.split()
    if len(w) <= n:
        return x
    m = FIG.search(x)
    a = max(0, len(x[: m.start()].split()) - 10) if m else 0
    out = " ".join(w[a : a + n]).rstrip(",;:")
    out = out[0].upper() + out[1:]
    return out if out.endswith((".", "!", "?")) else out + "."


def summarise(c, body):
    """1-3 short lines: a lead line, then the sentences carrying the key figures."""
    tw = wordset(c["title"])
    uniq, seen_w = [], []
    for x in sentences(c["summary"]) + [x for p in body for x in sentences(p)]:
        xw = wordset(x)
        if any(len(xw & o) / max(1, len(xw | o)) > 0.6 for o in seen_w):
            continue
        seen_w.append(xw)
        uniq.append(x)
    lead = next((x for x in uniq if len(wordset(x) & tw) / max(1, len(tw)) < 0.7), None)
    rest = [x for x in uniq if x is not lead]

    def fscore(ix):
        i, x = ix
        figs = len(FIG.findall(x))
        return min(figs, 3) * 2 + len(wordset(x) & tw) * 0.3 - i * 0.05 if figs else -1

    facts = sorted((ix for ix in enumerate(rest) if fscore(ix) > 0), key=fscore, reverse=True)[:2]
    lines = ([clip(lead)] if lead else []) + [clip(x) for _, x in sorted(facts)]
    return (lines or [clip(uniq[0])] if uniq else [])[:3]


def write_spoken(c, lines):
    return " ".join([speakable(c["title"]).rstrip(".!? ") + "."] + [speakable(x) for x in lines])


def choose(cands):
    """Top three by score, but with a spot for the best watched-writer piece and a spread of sources."""
    chosen = [c for c in cands if c["watched"]][:1]
    for same_source_ok in (False, True):
        for c in cands:
            if len(chosen) < 3 and c not in chosen and (same_source_ok or all(c["source"] != x["source"] for x in chosen)):
                chosen.append(c)
    return sorted(chosen, key=cands.index)


def flash_feed(stories, now, label):
    texts = [f"Good morning. Here are your top three economics and markets stories for {label}."]
    texts += [f"Story {s['rank']}. {s['spoken']}" for s in stories]
    base = now.astimezone(timezone.utc)
    return [{"uid": str(uuid.uuid5(uuid.NAMESPACE_URL, f"{now.date()}-{i}")),
             "updateDate": (base - timedelta(seconds=i)).strftime("%Y-%m-%dT%H:%M:%S.0Z"),
             "titleText": "Morning brief" if i == 0 else stories[i - 1]["headline"],
             "mainText": t,
             "redirectionUrl": "https://www.economist.com" if i == 0 else stories[i - 1]["link"]}
            for i, t in enumerate(texts)]


def push_phone(stories, label, url):
    topic = os.environ.get("NTFY_TOPIC")
    if not topic:
        return "skipped: no NTFY_TOPIC"
    try:
        body = "\n\n".join(f"{s['rank']}. {s['headline']}\n" + "\n".join(s["lines"]) for s in stories)[:3800]
        r = requests.post("https://ntfy.sh", timeout=20, json={
            "topic": topic, "title": f"Morning brief, {label}", "message": body,
            "tags": ["newspaper"], **({"click": url} if url else {})})
        r.raise_for_status()
        return "sent to phone"
    except Exception as e:
        print("  ! ntfy:", e)
        return "failed"


def main():
    now = datetime.now(LONDON)
    today, force = now.date().isoformat(), os.environ.get("FORCE") == "1"
    hist = load_json(OUT / "data" / "history.json", [])
    if not force and (now.hour < RUN_HOUR or any(h["date"] == today for h in hist)):
        print("Nothing to do: too early, or today's brief already exists.")
        return 0
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    url = os.environ.get("PAGES_URL") or (f"https://{repo.split('/')[0]}.github.io/{repo.split('/')[1]}/" if "/" in repo else "")

    print("1/5 Fetching feeds")
    items, ok, failed = fetch_all()
    print("2/5 Ranking")
    seen = {s["link"] for h in hist[:14] if h["date"] != today for s in h["stories"]}  # newest-first
    cands = pick_candidates(items, seen)
    if len(cands) < 3:
        print("Not enough fresh stories found; check the feed warnings above.")
        return 1
    print("3/5 Writing summaries")
    method = "rule-based"
    stories = []
    for i, c in enumerate(choose(cands), 1):
        lines = summarise(c, fetch_article(c["link"]))
        stories.append({"rank": i, "headline": short(c["title"]), "lines": lines, "spoken": write_spoken(c, lines),
                        "source": c["source"], "link": c["link"], "watched": c["watched"]})
    label = f"{now:%A} {now.day} {now:%B}"

    print("4/5 Alexa feed + 5/5 phone")
    (OUT / "data").mkdir(parents=True, exist_ok=True)
    (OUT / "flash.json").write_text(json.dumps(flash_feed(stories, now, label), indent=2, ensure_ascii=False), encoding="utf-8")
    phone = push_phone(stories, label, url)

    record = {"date": today, "stories": stories, "run": {
        "at": now.strftime("%H:%M"), "feeds_ok": ok, "feeds_total": len(FEEDS), "feeds_failed": failed,
        "items": len(items), "candidates": len(cands), "method": method, "phone": phone, "alexa": "feed updated"}}
    hist = ([record] + [h for h in hist if h["date"] != today])[:60]
    (OUT / "data" / "history.json").write_text(json.dumps(hist, indent=1, ensure_ascii=False), encoding="utf-8")
    (OUT / "data" / "latest.json").write_text(json.dumps(record, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"Done: {method}, phone: {phone}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

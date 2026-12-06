#!/usr/bin/env python3
"""Find popular X posts that share Google Sheets with useful data (lists, databases, leads)."""

import json
import os
import re
import sys
import unicodedata
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta
from pathlib import Path

API_URL = "https://api.twitterapi.io/twitter/tweet/advanced_search"
HOME = Path.home()
ENV_FILE = HOME / ".hermes" / ".env"
SEEN_FILE = HOME / ".hermes" / "scripts" / "sheet_drops_seen.json"

LOOKBACK_DAYS = 3
SEEN_DAYS = 45
OUTPUT_LIMIT = 10
MIN_SCORE = 60
MAX_PAGES = 2

SHEET = 'url:"docs.google.com/spreadsheets" lang:en'
QUERIES = [
    f"{SHEET} min_faves:100",
    f"{SHEET} min_faves:20 (list OR database OR directory OR bookmark OR compiled)",
    f"{SHEET} min_faves:10 (startups OR investors OR VCs OR funds OR grants OR accelerators)",
    f"{SHEET} min_faves:10 (jobs OR hiring OR roles OR remote OR internships)",
    f"{SHEET} min_faves:10 (AI OR tools OR prompts OR agents OR GPT OR Claude)",
    f"{SHEET} min_faves:10 (crypto OR web3 OR airdrops OR KOLs OR projects OR VCs)",
    f"{SHEET} min_faves:10 (leads OR newsletters OR creators OR influencers OR sponsors OR podcasts)",
]

TOPICS = [
    ("Jobs", r"hiring|jobs?|roles|remote|internships?|careers?|fellowships?"),
    ("Startups/VC", r"startups?|investors?|vcs?|venture|accelerators?|grants?|funded|funding round|yc"),
    ("AI", r"ai|gpt|claude|llms?|prompts?|agents?|chatgpt"),
    ("Crypto", r"crypto|web3|airdrops?|defi|tokens?|kols?|solana|onchain"),
    ("Leads/Growth", r"leads|newsletters?|creators?|influencers?|sponsors?|podcasts?|marketing|seo"),
]

SPAM_PHRASES = [
    "drop your wallet", "drop your address", "whitelist", "wl spots",
    "fill the form", "fill in the sheet", "submit your wallet",
    "giveaway", "free mint", "claim now", "dm me for", "onlyfans",
]


def normalize(value):
    text = unicodedata.normalize("NFKC", str(value or ""))
    return re.sub(r"\s+", " ", text).strip()


def load_env():
    if not ENV_FILE.exists():
        return
    for raw in ENV_FILE.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def parse_time(value):
    if not value:
        return None
    text = str(value).strip()
    for fmt in ("%a %b %d %H:%M:%S %z %Y", "%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%dT%H:%M:%SZ"):
        try:
            return datetime.strptime(text, fmt).astimezone(timezone.utc)
        except ValueError:
            pass
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(timezone.utc)
    except ValueError:
        return None


def load_seen():
    try:
        data = json.loads(SEEN_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    cutoff = datetime.now(timezone.utc) - timedelta(days=SEEN_DAYS)
    return {k: v for k, v in data.items() if (parse_time(v) or cutoff) > cutoff}


def save_seen(data):
    try:
        SEEN_FILE.parent.mkdir(parents=True, exist_ok=True)
        SEEN_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except OSError as exc:
        print(f"WARN: could not save seen list: {exc}", file=sys.stderr)


def as_int(value):
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def sheet_link(tweet):
    entities = tweet.get("entities") or {}
    for item in entities.get("urls") or []:
        url = item.get("expanded_url") or ""
        if "docs.google.com/spreadsheets" in url:
            match = re.search(r"/spreadsheets/d/([\w-]+)", url)
            return url, (match.group(1) if match else url)
    return "", ""


def fetch(query, api_key):
    tweets, cursor = [], ""
    for _ in range(MAX_PAGES):
        params = {"query": f"{query} -filter:retweets", "queryType": "Latest"}
        if cursor:
            params["cursor"] = cursor
        request = urllib.request.Request(
            f"{API_URL}?{urllib.parse.urlencode(params)}",
            headers={"X-API-Key": api_key, "Accept": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = json.loads(response.read().decode("utf-8", errors="replace"))
        tweets.extend(payload.get("tweets") or [])
        cursor = payload.get("next_cursor") or ""
        if not payload.get("has_next_page") or not cursor:
            break
    return tweets


def topic_of(text):
    lower = text.lower()
    tags = [name for name, words in TOPICS if re.search(rf"\b(?:{words})\b", lower)]
    return ", ".join(tags)


def main():
    load_env()
    api_key = os.environ.get("TWITTERAPI_IO_KEY", "").strip()
    if not api_key:
        print("ERROR: TWITTERAPI_IO_KEY is missing in ~/.hermes/.env")
        return 1

    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=LOOKBACK_DAYS)
    since = cutoff.strftime("%Y-%m-%d")
    seen = load_seen()
    found = {}
    failed = 0

    for query in QUERIES:
        try:
            tweets = fetch(f"{query} since:{since}", api_key)
        except Exception as exc:
            failed += 1
            print(f"WARN: search failed for {query!r}: {exc}", file=sys.stderr)
            continue

        for tweet in tweets:
            tweet_id = str(tweet.get("id") or "")
            text = normalize(tweet.get("text"))
            created = parse_time(tweet.get("createdAt"))
            if not tweet_id or not created or created < cutoff:
                continue
            if any(p in text.lower() for p in SPAM_PHRASES):
                continue

            url, sheet_id = sheet_link(tweet)
            dedupe_key = sheet_id or tweet_id
            if tweet_id in seen or dedupe_key in seen:
                continue

            likes = as_int(tweet.get("likeCount"))
            bookmarks = as_int(tweet.get("bookmarkCount"))
            retweets = as_int(tweet.get("retweetCount"))
            views = as_int(tweet.get("viewCount"))
            score = bookmarks * 3 + likes + retweets * 2
            topic = topic_of(text)
            if score < MIN_SCORE or not topic:
                continue

            author = tweet.get("author") or {}
            item = {
                "tweet_id": tweet_id,
                "dedupe": dedupe_key,
                "handle": author.get("userName") or "unknown",
                "followers": as_int(author.get("followers")),
                "text": text,
                "sheet": url,
                "likes": likes,
                "bookmarks": bookmarks,
                "views": views,
                "score": score,
                "topic": topic,
            }
            current = found.get(dedupe_key)
            if current is None or score > current["score"]:
                found[dedupe_key] = item

    ranked = sorted(found.values(), key=lambda x: x["score"], reverse=True)[:OUTPUT_LIMIT]

    print(f"Google Sheets drops on X — {now.strftime('%Y-%m-%d %H:%M UTC')}")
    print(f"Last {LOOKBACK_DAYS}d | New: {len(ranked)} | Failed searches: {failed}")

    for i, item in enumerate(ranked, 1):
        print()
        print(
            f"{i}. [{item['topic']}] @{item['handle']} ({item['followers']:,} followers)\n"
            f"   {item['bookmarks']:,} bookmarks · {item['likes']:,} likes · {item['views']:,} views"
        )
        print(f"   {item['text'][:140]}")
        print(f"   Post: https://x.com/{item['handle']}/status/{item['tweet_id']}")
        if item["sheet"]:
            print(f"   Sheet: {item['sheet']}")

    if not ranked:
        print("No new popular Google Sheets posts found.")

    stamp = now.isoformat()
    for item in ranked:
        seen[item["tweet_id"]] = stamp
        seen[item["dedupe"]] = stamp
    save_seen(seen)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

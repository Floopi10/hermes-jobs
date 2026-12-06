#!/usr/bin/env python3
"""Find English Web3 Telegram groups and channels shared on X, verified via their public t.me page."""

import html
import json
import math
import os
import re
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta
from pathlib import Path

API_URL = "https://api.twitterapi.io/twitter/tweet/advanced_search"
HOME = Path.home()
ENV_FILE = HOME / ".hermes" / ".env"
SEEN_FILE = HOME / ".hermes" / "scripts" / "english_tg_channel_finder_seen_v2.json"

LOOKBACK_DAYS = 3
SEEN_DAYS = 90
OUTPUT_LIMIT = 12
MIN_MEMBERS = 300
MAX_PAGE_CHECKS = 60

TG = "url:t.me lang:en"
QUERIES = [
    f'{TG} ("telegram group" OR "tg group" OR "telegram community" OR "tg community") (crypto OR web3 OR defi OR solana)',
    f'{TG} ("join our telegram" OR "join the telegram" OR "join our tg" OR "join the chat") (crypto OR web3 OR defi OR solana)',
    f'{TG} ("telegram channel" OR "tg channel") (alpha OR airdrops OR research OR news) (crypto OR web3)',
    f'{TG} (builders OR founders OR devs OR traders) (chat OR group OR community) (web3 OR crypto OR onchain)',
    f'{TG} (airdrop OR testnet OR "early access") (community OR group OR channel)',
]

WEB3_RE = re.compile(
    r"\b(web3|crypto|defi|nft|dao|onchain|on-chain|blockchain|solana|sol|ethereum|eth|bitcoin|btc|"
    r"base|ton|token|memecoin|airdrops?|alpha|degens?|dex|l1|l2|staking|wallet|pump.?fun|calls)\b"
)
CASHTAG_RE = re.compile(r"\$[A-Za-z]{2,12}\b")
SKIP_NAMES = {"share", "addstickers", "addemoji", "proxy", "socks", "joinchat", "iv", "setlanguage", "addtheme"}
SCAM_RE = re.compile(
    r"\b(copy ?trad\w*|investment connect|investors? connect|forex|dividends?|passive income|wealth building|"
    r"financial education|signals?|vip|account management|guaranteed|profit daily|recovery|hack(ed)? wallet|"
    r"binary options|market maker)\b"
)
MAX_ONLINE_RATIO = 0.3
MAX_PER_SOURCE = 2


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


def fetch(query, api_key):
    params = {"query": f"{query} -filter:retweets", "queryType": "Latest"}
    request = urllib.request.Request(
        f"{API_URL}?{urllib.parse.urlencode(params)}",
        headers={"X-API-Key": api_key, "Accept": "application/json"},
    )
    for attempt in range(2):
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                payload = json.loads(response.read().decode("utf-8", errors="replace"))
            return payload.get("tweets") or []
        except Exception:
            if attempt:
                raise
            time.sleep(3)


def tg_slugs(tweet):
    slugs = []
    for item in (tweet.get("entities") or {}).get("urls") or []:
        url = item.get("expanded_url") or ""
        match = re.match(r"https?://(?:www\.)?(?:t\.me|telegram\.me)/(?:s/)?(\+?[\w-]+)", url, re.I)
        if not match:
            continue
        slug = match.group(1)
        name = slug.lower()
        if name in SKIP_NAMES or name.endswith("bot"):
            continue
        slugs.append(slug)
    return slugs


def tg_page(slug):
    request = urllib.request.Request(f"https://t.me/{slug}", headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=20) as response:
        page = response.read().decode("utf-8", errors="replace")

    def block(cls):
        match = re.search(rf'class="{cls}[^"]*"[^>]*>(.*?)</div>', page, re.S)
        return normalize(html.unescape(re.sub(r"<[^>]+>", " ", match.group(1)))) if match else ""

    title = block("tgme_page_title")
    if not title:
        return None
    extra = block("tgme_page_extra").lower().replace(" ", " ")
    count = re.search(r"([\d ]+)\s+(members|subscribers)", extra)
    online = re.search(r"([\d ]+)\s+online", extra)
    return {
        "title": title,
        "desc": block("tgme_page_description"),
        "kind": "group" if "member" in extra else ("channel" if "subscriber" in extra else "other"),
        "members": int(count.group(1).replace(" ", "")) if count else 0,
        "online": int(online.group(1).replace(" ", "")) if online else 0,
    }


def is_english(text):
    letters = [c for c in text if c.isalpha()]
    if len(letters) < 4:
        return True
    latin = sum(1 for c in letters if "a" <= c.lower() <= "z")
    return latin / len(letters) >= 0.85


def main():
    load_env()
    api_key = os.environ.get("TWITTERAPI_IO_KEY", "").strip()
    if not api_key:
        print("ERROR: TWITTERAPI_IO_KEY is missing in ~/.hermes/.env")
        return 1

    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=LOOKBACK_DAYS)
    since_time = int(cutoff.timestamp())
    seen = load_seen()
    links = {}
    failed = 0

    for query in QUERIES:
        try:
            tweets = fetch(f"{query} since_time:{since_time}", api_key)
        except Exception as exc:
            failed += 1
            print(f"WARN: search failed for {query!r}: {exc}", file=sys.stderr)
            continue
        for tweet in tweets:
            created = parse_time(tweet.get("createdAt"))
            if not created or created < cutoff:
                continue
            handle = (tweet.get("author") or {}).get("userName") or "unknown"
            for slug in tg_slugs(tweet):
                key = slug.lower()
                if key in seen or key in links:
                    continue
                links[key] = {
                    "slug": slug,
                    "source": handle.lower(),
                    "tweet": f"https://x.com/{handle}/status/{tweet.get('id')}",
                    "text": normalize(tweet.get("text")),
                }

    results, checked, dead, page_errors = [], 0, 0, 0
    for key, link in list(links.items())[:MAX_PAGE_CHECKS]:
        checked += 1
        try:
            info = tg_page(link["slug"])
        except Exception:
            page_errors += 1
            continue
        finally:
            time.sleep(0.4)
        if not info:
            dead += 1
            seen[key] = now.isoformat()
            continue
        about = f"{info['title']} {info['desc']}"
        ratio = info["online"] / max(info["members"], 1)
        if (
            info["members"] < MIN_MEMBERS
            or ratio > MAX_ONLINE_RATIO
            or not is_english(about)
            or SCAM_RE.search(about.lower())
        ):
            seen[key] = now.isoformat()
            continue
        web3_source = about if info["desc"] else f"{about} {link['text']}"
        if not WEB3_RE.search(web3_source.lower()) and not CASHTAG_RE.search(about):
            continue
        score = math.log10(info["members"] + 1) * 10
        if info["kind"] == "group":
            score += 8 + min(10, ratio * 200)
        results.append({**link, **info, "score": score})

    results.sort(key=lambda x: x["score"], reverse=True)
    shown, titles, per_source = [], set(), {}
    for item in results:
        title_key = item["title"].lower()
        if title_key in titles or per_source.get(item["source"], 0) >= MAX_PER_SOURCE:
            continue
        titles.add(title_key)
        per_source[item["source"]] = per_source.get(item["source"], 0) + 1
        shown.append(item)
        if len(shown) >= OUTPUT_LIMIT:
            break

    print(f"English Web3 Telegram finder — {now.strftime('%Y-%m-%d %H:%M UTC')}")
    print(
        f"Last {LOOKBACK_DAYS}d | Links checked: {checked} | Dead/private: {dead} | "
        f"New: {len(shown)} | Failed searches: {failed} | t.me errors: {page_errors}"
    )
    for i, item in enumerate(shown, 1):
        size = f"{item['members']:,} {'members' if item['kind'] == 'group' else 'subs'}"
        if item["online"]:
            size += f", {item['online']:,} online"
        print()
        print(f"{i}. {item['kind'].upper()} · {item['title'][:60]} · {size}")
        if item["desc"]:
            print(f"   {item['desc'][:140]}")
        print(f"   https://t.me/{item['slug']}")
        print(f"   via {item['tweet']}")

    if not shown:
        print("No new English Web3 Telegram groups or channels found.")

    for item in shown:
        seen[item["slug"].lower()] = now.isoformat()
    save_seen(seen)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

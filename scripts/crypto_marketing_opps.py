#!/usr/bin/env python3
"""Job hunt: direct X posts hiring BD / partnerships / KOL / growth people in Web3, remote only."""

import xsearch
import json
import os
import re
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta
from pathlib import Path

HOME = Path.home()
ENV_FILE = HOME / ".hermes" / ".env"
SEEN_FILE = HOME / ".hermes" / "scripts" / "crypto_marketing_opps_seen_v2.json"

LOOKBACK_DAYS = 3
SEEN_DAYS = 45
OUTPUT_LIMIT = 10
MIN_SCORE = 6

HIRE = '(hiring OR "we\'re hiring" OR "we are hiring" OR "looking for a" OR "looking to hire")'
WEB3 = "(web3 OR crypto OR defi OR onchain OR solana OR blockchain)"
QUERIES = [
    f'{HIRE} ("business development" OR "BD manager" OR "BD lead" OR "head of BD") {WEB3}',
    f'{HIRE} ("partnerships manager" OR "partnership manager" OR "head of partnerships" OR "partnerships lead") {WEB3}',
    f'{HIRE} ("KOL manager" OR "KOL lead" OR "influencer manager" OR "influencer marketing") {WEB3}',
    f'{HIRE} ("growth manager" OR "growth lead" OR "head of growth" OR "growth marketer") {WEB3}',
    f'{HIRE} ("marketing manager" OR "marketing lead" OR "head of marketing" OR "CMO") {WEB3}',
    f'{HIRE} ("community lead" OR "ambassador manager" OR "head of community") {WEB3}',
]

HIRING_CUE = re.compile(
    r"\b(we'?re hiring|we are hiring|now hiring|still hiring|is hiring|are hiring|hiring an?|hiring for|"
    r"looking for an?|looking to hire|join our team|join the team|open role|we need an?)\b"
    r"|\b(hiring|new job|open position|role)\s*:"
)
CUE_WINDOW = 160
CORE_ROLES = re.compile(
    r"\b(business development|bd (manager|lead|rep)|head of bd|partnerships?( manager| lead)?|"
    r"head of partnerships|kol (manager|lead)|influencer (manager|marketing))\b"
)
GROWTH_ROLES = re.compile(
    r"\b(growth (manager|lead|marketer)|head of growth|marketing (manager|lead)|head of marketing|cmo|"
    r"community lead|head of community|ambassador manager)\b"
)
WEB3_RE = re.compile(r"\b(web3|crypto|defi|onchain|on-chain|solana|ethereum|blockchain|dao|token|l1|l2)\b")
CONTACT_RE = re.compile(r"\b(dm|dms|apply|application|send (your|us|me)|email|telegram|form|link below|reach out)\b|t\.me/")
REMOTE_RE = re.compile(r"\bremote\b")
GLOBAL_RE = re.compile(
    r"\b(fully remote global|remote global|remote \(?(global|worldwide|anywhere)\)?|"
    r"global remote|work from anywhere|anywhere in the world|worldwide)\b"
)
GLOBAL_WORD_RE = re.compile(r"\b(global|worldwide|anywhere)\b")
OFFICE_CITY_RE = re.compile(
    r"\b(dubai|abu dhabi|singapore|hong kong|london|new york|nyc|san francisco|berlin|lisbon|zug|paris|"
    r"seoul|tokyo|bangalore|bengaluru|lagos|miami|austin|toronto|sydney|istanbul|warsaw|kyiv)\b"
)
GEO_BLOCK_RE = re.compile(
    r"\b(us only|usa only|us-based|us based|must be (based )?in|on-?site|in-office|in office|hybrid|"
    r"relocat\w*|eu only|uk only)\b"
)
US_ONLY_RE = re.compile(r"\bremote\s*[\(\-–,]?\s*(us|usa|united states|u\.s\.|north america|namer)\b")
NOISE_RE = re.compile(
    r"\b(hire me|open to work|looking for (a )?(job|work|role|opportunit\w+)|available for (work|hire)|"
    r"jobs? of the (day|week)|job alert|new jobs|top \d+ jobs|\d+ (new )?jobs|job board|"
    r"anyone hiring|who'?s hiring|fresh (web3 |remote )*(jobs|roles))\b"
)


def remote_label(lower, match):
    after = lower[match.end(): match.end() + 30]
    after = re.split(r"[|·•\n💰💼🔗👉@]|\bapply|\bfull-time|\bpart-time|\brequire|\$", after)[0]
    after = re.sub(r"[^\w\s\-/,()]", "", after).strip(" -,()")
    if after:
        return f"remote {after}"
    before = re.search(r"(\w+)\s*[-–]\s*$", lower[: match.start()])
    return f"{before.group(1)} - remote" if before else "remote"


def role_near_cue(lower):
    for pattern, is_core in ((CORE_ROLES, True), (GROWTH_ROLES, False)):
        for cue in HIRING_CUE.finditer(lower):
            match = pattern.search(lower[cue.start(): cue.end() + CUE_WINDOW])
            if match:
                return match.group(0), is_core
    return None, False


def normalize(value):
    text = unicodedata.normalize("NFKC", str(value or ""))
    text = text.replace("’", "'").replace("‘", "'")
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


def fetch(query, api_key):
    return xsearch.search(f"{query} lang:en -filter:retweets", api_key)["tweets"]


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
    found = {}
    failed = 0

    for query in QUERIES:
        try:
            tweets = fetch(f"{query} since_time:{since_time}", api_key)
        except Exception as exc:
            failed += 1
            print(f"WARN: search failed for {query!r}: {exc}", file=sys.stderr)
            continue

        for tweet in tweets:
            tweet_id = str(tweet.get("id") or "")
            created = parse_time(tweet.get("createdAt"))
            if not tweet_id or tweet_id in seen or not created or created < cutoff:
                continue

            author = tweet.get("author") or {}
            handle = author.get("userName") or ""
            bio = normalize((author.get("profile_bio") or {}).get("description") or author.get("description")).lower()
            text = normalize(tweet.get("text"))
            lower = text.lower()

            if not handle or NOISE_RE.search(lower) or not WEB3_RE.search(f"{lower} {bio}"):
                continue
            role, is_core = role_near_cue(lower)
            if not role or US_ONLY_RE.search(lower):
                continue
            if GEO_BLOCK_RE.search(lower) and not REMOTE_RE.search(lower):
                continue

            remote_match = REMOTE_RE.search(lower)
            if not remote_match and OFFICE_CITY_RE.search(lower):
                continue

            score = 5 if is_core else 3
            label = remote_label(lower, remote_match) if remote_match else ""
            regional = label not in ("", "remote") and not GLOBAL_WORD_RE.search(label)
            is_global = bool(GLOBAL_RE.search(lower)) and not regional
            if is_global:
                geo = "remote global"
            elif remote_match:
                geo = label
            else:
                geo = "geo не указано"
            score += 5 if is_global else (2 if remote_match else 0)
            score += 2 if CONTACT_RE.search(lower) else 0
            score += 1 if (now - created) <= timedelta(hours=24) else 0
            followers = as_int(author.get("followers"))
            score += 1 if 500 <= followers <= 300_000 else 0
            score -= 2 if tweet.get("isReply") else 0
            if score < MIN_SCORE:
                continue

            if tweet_id not in found:
                found[tweet_id] = {
                    "tweet_id": tweet_id,
                    "handle": handle,
                    "followers": followers,
                    "role": role,
                    "geo": geo,
                    "text": text,
                    "score": score,
                    "age_h": int((now - created).total_seconds() // 3600),
                }

    ranked = sorted(found.values(), key=lambda x: (x["score"], -x["age_h"]), reverse=True)[:OUTPUT_LIMIT]

    print(f"Web3 BD / KOL / Growth jobs on X — {now.strftime('%Y-%m-%d %H:%M UTC')}")
    print(f"Last {LOOKBACK_DAYS}d | Direct hiring posts | New: {len(ranked)} | Failed searches: {failed}")

    for i, item in enumerate(ranked, 1):
        print()
        print(f"{i}. {item['role'].upper()} · {item['geo']} · @{item['handle']} ({item['followers']:,}) · {item['age_h']}h ago")
        print(f"   {item['text'][:220]}")
        print(f"   https://x.com/{item['handle']}/status/{item['tweet_id']}")

    if not ranked:
        print("No new direct hiring posts for BD / KOL / growth roles.")

    # the same items as JSON for the Floopi Hub offers bot (run_job.py sends them on)
    items_file = os.environ.get("HUB_ITEMS_FILE", "").strip()
    if items_file:
        try:
            Path(items_file).write_text(json.dumps([
                {"id": f"x:{item['tweet_id']}", "kind": "job", "role": item["role"], "geo": item["geo"],
                 "author": item["handle"], "followers": item["followers"], "text": item["text"],
                 "url": f"https://x.com/{item['handle']}/status/{item['tweet_id']}"}
                for item in ranked], ensure_ascii=False), encoding="utf-8")
        except OSError as exc:
            print(f"WARN: could not write hub items: {exc}", file=sys.stderr)

    stamp = now.isoformat()
    for item in ranked:
        seen[item["tweet_id"]] = stamp
    save_seen(seen)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

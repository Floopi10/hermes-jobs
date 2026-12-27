#!/usr/bin/env python3
"""Paid KOL offers on X: projects that look for KOLs / creators and pay per post, thread or video.

Not jobs (crypto_marketing_opps finds those): one-off paid gigs a creator can take today. The items go
to the Floopi Hub offers bot (HUB_ITEMS_FILE, sent on by run_job.py); the digest goes to Telegram.
"""

import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import xsearch
from crypto_marketing_opps import load_env, normalize, parse_time, as_int

HOME = Path.home()
SEEN_FILE = HOME / ".hermes" / "scripts" / "kol_paid_offers_seen.json"

LOOKBACK_HOURS = 36
SEEN_DAYS = 30
OUTPUT_LIMIT = 15
MIN_SCORE = 5

TALENT = '(KOL OR KOLs OR creators OR "content creators" OR influencers OR yappers OR ambassadors)'
TOPIC = "(crypto OR web3 OR AI OR defi OR memecoin OR solana OR base OR trading)"
QUERIES = [
    '("looking for KOLs" OR "need KOLs" OR "hiring KOLs" OR "KOLs wanted" OR "calling all KOLs" OR "KOLs needed")',
    f'("looking for creators" OR "looking for content creators" OR "looking for influencers" OR "need creators" OR "creators wanted") {TOPIC}',
    f'("per post" OR "per tweet" OR "per thread" OR "per video") {TALENT}',
    f'("paid campaign" OR "paid promotion" OR "paid collab" OR "sponsored post" OR "paid partnership") {TALENT} {TOPIC}',
    f'("drop your rates" OR "send your rates" OR "rate card" OR "drop your price" OR "send your price") {TALENT}',
]

TALENT_RE = re.compile(r"\b(kols?|creators?|content creators?|influencers?|yappers?|ambassadors?|clippers?|ugc)\b")
# the buyer cue must be about creators: "looking for 100+ X creators", "hiring kols", "need UGC creators"
WANT_RE = re.compile(
    r"\b(looking for|searching for|seeking|need|needs|hiring|recruiting|onboarding|calling all|want|wanted:?)\s+"
    r"(?:[\w+#$-]+\s+){0,4}?(kols?|creators?|influencers?|yappers?|ambassadors?|clippers?)\b"
    r"|\b(kols?|creators?|influencers?)\s+(wanted|needed)\b"
)
# "...creators: a program is paying $200 per video" — a price per piece next to creators counts too
PAYING_RE = re.compile(r"\b(paying|pays|will pay)\s+(up to\s+)?\$?\d[\d,.]*\s*k?\s*(usd|usdc|usdt)?\s*(per|/)\s*(video|post|tweet|thread|clip)\b")
BUYER_RE = re.compile(
    r"\b(looking for|searching for|seeking|need|needs|needed|wanted|hiring|recruiting|onboarding|calling all|"
    r"want to work with|we'?re looking|we are looking|paying|will pay|we pay)\b"
)
PAY_RE = re.compile(
    r"(\$\s?\d[\d,.]*\s*k?|\b\d[\d,.]*\s*k?\s*(usd|usdt|usdc|\$))"
    r"(\s*(per|/|for each|each|a)\s*(kol|post|tweet|thread|video|creator|week|month))?"
)
PER_UNIT_RE = re.compile(r"\b(per|/)\s*(post|tweet|thread|video|kol|creator)\b")
CONTACT_RE = re.compile(r"\b(dm|dms|apply|form|reply|comment|send|drop|telegram|tg|email)\b|t\.me/|@\w{3,}")
# people selling themselves or services, job roles (another job finds them), giveaways and bait
SELLER_RE = re.compile(
    r"\b(i'?m an? (kol|creator|influencer)|hire me|available for (promo|work|collab|hire)|open for (promo|collab|business)|"
    r"dm (me )?for (promo|rates|price|collab)|my rates|our services|we offer|i offer|boost your|grow your|promote your|"
    r"promotion package|kol agency|kol network of|\d+\+? kols in our network)\b"
)
ROLE_RE = re.compile(r"\b(kol manager|kol lead|influencer manager|head of|marketing manager|bd manager|business development)\b")
BAIT_RE = re.compile(
    r"\b(giveaway|airdrop claim|claim now|free mint|whitelist spots|follow \+ rt|like \+ rt|rt \+ follow|"
    r"guaranteed|100x|send \d+ (sol|eth|usdt)|connect (your )?wallet)\b"
)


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


def score_offer(text, followers, is_reply):
    """Score of a tweet as a paid offer for creators, or None when it is not one."""
    lower = text.lower()
    if len(lower) < 30 or not (WANT_RE.search(lower) or (PAYING_RE.search(lower) and TALENT_RE.search(lower))):
        return None
    if SELLER_RE.search(lower) or BAIT_RE.search(lower) or ROLE_RE.search(lower):
        return None
    pay = PAY_RE.search(lower)
    if pay:
        amount = float(re.sub(r"[^\d.]", "", pay.group(1)) or 0) * (1000 if re.search(r"\d\s*k", pay.group(1)) else 1)
        if amount > 5000:  # "$50,000 for a post" is bait
            return None
    score = 3
    score += 3 if pay else 0
    score += 2 if PER_UNIT_RE.search(lower) else 0
    score += 1 if CONTACT_RE.search(lower) else 0
    score += 1 if 200 <= followers <= 500_000 else 0
    score -= 2 if is_reply else 0
    score -= 3 if followers < 50 else 0
    return score


def main():
    load_env()
    api_key = os.environ.get("TWITTERAPI_IO_KEY", "").strip()
    if not api_key:
        print("ERROR: TWITTERAPI_IO_KEY is missing in ~/.hermes/.env")
        return 1
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=LOOKBACK_HOURS)
    seen = load_seen()
    found, failed = {}, 0
    for query in QUERIES:
        try:
            tweets = xsearch.search(f"{query} lang:en -filter:retweets since_time:{int(cutoff.timestamp())}", api_key)["tweets"]
        except Exception as exc:
            failed += 1
            print(f"WARN: search failed for {query[:60]!r}: {exc}", file=sys.stderr)
            continue
        for tweet in tweets:
            tweet_id = str(tweet.get("id") or "")
            created = parse_time(tweet.get("createdAt"))
            author = tweet.get("author") or {}
            handle = author.get("userName") or ""
            if not tweet_id or tweet_id in seen or tweet_id in found or not created or created < cutoff or not handle:
                continue
            text = normalize(tweet.get("text"))
            followers = as_int(author.get("followers"))
            score = score_offer(text, followers, bool(tweet.get("isReply")))
            if score is None or score < MIN_SCORE:
                continue
            pay = PAY_RE.search(text.lower())
            found[tweet_id] = {"tweet_id": tweet_id, "handle": handle, "followers": followers, "text": text,
                               "score": score, "pay": pay.group(0) if pay else "",
                               "age_h": int((now - created).total_seconds() // 3600), "created": created.isoformat()}
    ranked, texts = [], set()
    for item in sorted(found.values(), key=lambda x: (x["score"], -x["age_h"]), reverse=True):
        key = re.sub(r"[^a-z0-9$]+", "", item["text"].lower())[:90]  # the same text posted by several accounts
        if key in texts:
            continue
        texts.add(key)
        ranked.append(item)
    ranked = ranked[:OUTPUT_LIMIT]

    print(f"Paid KOL offers on X — {now.strftime('%Y-%m-%d %H:%M UTC')}")
    print(f"Last {LOOKBACK_HOURS}h | New: {len(ranked)} | Failed searches: {failed}")
    for i, item in enumerate(ranked, 1):
        print()
        print(f"{i}. {item['pay'] or 'pay in DM'} · @{item['handle']} ({item['followers']:,}) · {item['age_h']}h ago")
        print(f"   {item['text'][:220]}")
        print(f"   https://x.com/{item['handle']}/status/{item['tweet_id']}")
    if not ranked:
        print("No new paid KOL offers.")

    items_file = os.environ.get("HUB_ITEMS_FILE", "").strip()
    if items_file:
        try:
            Path(items_file).write_text(json.dumps([
                {"id": f"x:{item['tweet_id']}", "kind": "offer", "author": item["handle"], "followers": item["followers"],
                 "text": item["text"], "date": item["created"],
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

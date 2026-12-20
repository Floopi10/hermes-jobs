# hermes-jobs

Three X searches that run once a day, score what they find and post a short report to Telegram. I use them to find Web3 BD jobs, data dumps and communities before they get buried in the feed.

In the last 45 days the hiring search surfaced 166 remote Web3 BD, partnerships, KOL and growth posts, each reported once.

## What it finds

| Job | Time (MSK) | What it looks for | How it scores |
|---|---|---|---|
| `crypto_marketing_opps` | 09:40 | Direct hiring posts for Web3 BD, partnerships, KOL, growth, marketing and community roles | 6 search queries over the last 3 days. US-only and office-in-a-city posts are dropped. Points for a core role near a hiring phrase, global remote, a way to apply, freshness and a mid-size author (500 to 300K followers), minus for replies. Top 10 with score 6+ |
| `sheet_drops` | 11:00 | Popular posts sharing Google Sheets with lists, databases or leads | 7 queries with like thresholds. Score = bookmarks × 3 + retweets × 2 + likes; giveaway and "drop your wallet" posts are dropped. Top 10 with score 60+ |
| `english_tg_channel_finder` | 12:25 | English Web3 Telegram groups and channels shared on X | 5 queries, then each t.me page is opened to read the real member count. 300+ members, English description, no copy-trading or "signals" scams, and no more than 30% of members online (too high for a real community). Max 2 links per source. Top 12 |

A post or channel is reported once: IDs are kept for 45 days (90 for channels) in `state/`, which the workflow commits back after each run.

## How it works

```
Cloudflare Worker (cron, every 5 min)
  └─ at the job's time: workflow_dispatch → .github/workflows/jobs.yml
       └─ run_job.py <job>
            ├─ scripts/<job>.py  → GetXAPI advanced search (twitterapi.io closed 19.12.2026) → score → text report
            ├─ state/*.json      → skip anything already reported
            └─ Telegram Bot API  → report split into ≤4000-char messages
```

- Python standard library only, no dependencies.
- The scripts were written for a server agent (Hermes) and expect `~/.hermes/`; `run_job.py` builds that layout in a temp folder, so they run unchanged on a GitHub runner.
- The bot token never reaches the job script; only `run_job.py` sends to Telegram.

## Run it

```bash
export TWITTERAPI_IO_KEY=...  TELEGRAM_BOT_TOKEN=...  TELEGRAM_HOME_CHANNEL=...
python run_job.py crypto_marketing_opps
```

On GitHub, set the same three values as repository secrets and run the workflow by hand or from any scheduler. GitHub's own `schedule:` works too; I use a Cloudflare Worker because it fires on time.

## Status

Running daily since December 2026. Each run costs a few GetXAPI requests ($0.001 each).

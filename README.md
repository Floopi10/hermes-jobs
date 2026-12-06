# hermes-jobs

Three daily X searches that used to run inside the Hermes agent gateway. Each one searches X through
[twitterapi.io](https://twitterapi.io), scores what it finds and sends a short report to Telegram.

| Job | MSK | Finds |
|---|---|---|
| `crypto_marketing_opps` | 09:40 | Direct hiring posts for Web3 BD / partnerships / KOL / growth roles, remote only |
| `sheet_drops` | 11:00 | Popular posts sharing Google Sheets with useful data: lists, databases, leads |
| `english_tg_channel_finder` | 12:25 | English Web3 Telegram groups and channels (300+ members) shared on X, checked on t.me |

How it runs: a Cloudflare Worker dispatches `.github/workflows/jobs.yml` at those times;
`run_job.py` runs the script and posts its report. `state/` holds the IDs already reported, so a post is
reported once. Secrets (repository settings): `TWITTERAPI_IO_KEY`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_HOME_CHANNEL`.

The scripts use only the Python standard library.

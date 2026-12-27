#!/usr/bin/env python3
"""Runs one X-search job and sends its report to Telegram, as the Hermes gateway did on the old server.

    python run_job.py crypto_marketing_opps

The scripts expect ~/.hermes/.env and their seen lists in ~/.hermes/scripts/, so the job runs with
HOME pointed at a scratch folder holding exactly that. Seen lists live in state/ and are committed
back by the workflow, so a post is reported once. Needs env TWITTERAPI_IO_KEY, TELEGRAM_BOT_TOKEN,
TELEGRAM_HOME_CHANNEL (the chat the gateway delivered to).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SEEN = {
    "crypto_marketing_opps": "crypto_marketing_opps_seen_v2.json",
    "english_tg_channel_finder": "english_tg_channel_finder_seen_v2.json",
    "sheet_drops": "sheet_drops_seen.json",
    "kol_paid_offers": "kol_paid_offers_seen.json",
}
LIMIT = 4000  # Telegram allows 4096 characters per message


def chunks(text: str, limit: int = LIMIT) -> list[str]:
    """Split on blank lines, then lines, so no message cuts an item in half when it can be avoided."""
    out, cur = [], ""
    for block in text.split("\n\n"):
        piece = block if not cur else "\n\n" + block
        if len(cur) + len(piece) <= limit:
            cur += piece
            continue
        if cur:
            out.append(cur)
        while len(block) > limit:
            cut = block.rfind("\n", 0, limit)
            cut = cut if cut > 0 else limit
            out.append(block[:cut])
            block = block[cut:].lstrip("\n")
        cur = block
    if cur.strip():
        out.append(cur)
    return out


def send(text: str) -> None:
    token, chat = os.environ["TELEGRAM_BOT_TOKEN"], os.environ["TELEGRAM_HOME_CHANNEL"]
    # Optional forum topic of a group chat. Empty = plain chat.
    thread = os.environ.get("TELEGRAM_THREAD_ID", "").strip()
    topic = {"message_thread_id": thread} if thread else {}
    for part in chunks(text):
        data = urllib.parse.urlencode({"chat_id": chat, **topic, "text": part, "disable_web_page_preview": "true"}).encode()
        with urllib.request.urlopen(f"https://api.telegram.org/bot{token}/sendMessage", data, timeout=30) as r:
            if not json.load(r).get("ok"):
                raise RuntimeError("Telegram refused the message")


def push_to_hub(path: Path) -> None:
    """Jobs found by a script go to the Floopi Hub offers bot too (HUB_INGEST_URL + HUB_INGEST_TOKEN).
    Never fails the run: the Telegram digest is the main output."""
    url = os.environ.get("HUB_INGEST_URL", "").strip()
    token = os.environ.get("HUB_INGEST_TOKEN", "").strip()
    if not (url and token and path.exists()):
        return
    try:
        items = json.loads(path.read_text(encoding="utf-8"))
        if not items:
            return
        req = urllib.request.Request(url, data=json.dumps({"items": items}).encode(), method="POST",
                                     headers={"content-type": "application/json", "authorization": f"Bearer {token}",
                                              "user-agent": "hermes-jobs/1.0"})  # Cloudflare bans Python-urllib (1010)
        with urllib.request.urlopen(req, timeout=30) as r:
            print(f"hub: {r.status} {r.read(200).decode(errors='replace')}", file=sys.stderr)
    except Exception as exc:  # noqa: BLE001
        print(f"WARN: hub push failed: {type(exc).__name__} {getattr(exc, 'code', '')}", file=sys.stderr)


def main() -> int:
    job = sys.argv[1] if len(sys.argv) > 1 else ""
    if job not in SEEN:
        print(f"unknown job {job!r}; known: {', '.join(SEEN)}")
        return 2
    home = Path(tempfile.mkdtemp())
    scripts = home / ".hermes" / "scripts"
    scripts.mkdir(parents=True)
    # the X key (GetXAPI since twitterapi.io closed) goes to the scripts under the name they read
    key = os.environ.get("GETXAPI_API_KEY", "").strip() or os.environ["TWITTERAPI_IO_KEY"]
    (home / ".hermes" / ".env").write_text(f"TWITTERAPI_IO_KEY={key}\n", encoding="utf-8")
    seen = ROOT / "state" / SEEN[job]
    if seen.exists():
        shutil.copy(seen, scripts / SEEN[job])
    hub_items = home / "hub_items.json"
    env = {**os.environ, "HOME": str(home), "PYTHONIOENCODING": "utf-8", "HUB_ITEMS_FILE": str(hub_items)}
    env.pop("HUB_INGEST_TOKEN", None)
    env.pop("TELEGRAM_BOT_TOKEN", None)
    run = subprocess.run([sys.executable, str(ROOT / "scripts" / f"{job}.py")], env=env,
                         capture_output=True, text=True, timeout=900)
    sys.stderr.write(run.stderr)
    if (scripts / SEEN[job]).exists():
        shutil.copy(scripts / SEEN[job], seen)
    push_to_hub(hub_items)
    shutil.rmtree(home, ignore_errors=True)
    report = run.stdout.strip()
    print(report)
    if run.returncode != 0 and not report:
        report = f"⚠️ {job}: упал с кодом {run.returncode}\n{run.stderr[-1500:]}"
    if report:
        send(report)
    return run.returncode


if __name__ == "__main__":
    raise SystemExit(main())

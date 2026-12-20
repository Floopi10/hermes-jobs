"""X search for the research jobs. twitterapi.io shut down for good on 19.12.2026 (every request answers
410 Gone); GetXAPI serves the same advanced search with the same tweet fields. The key still arrives as
TWITTERAPI_IO_KEY (or GETXAPI_API_KEY), so the jobs' settings did not change."""
import json
import time
import urllib.error
import urllib.parse
import urllib.request

API_URL = "https://api.getxapi.com/twitter/tweet/advanced_search"
# GetXAPI answers 429 "Please try again shortly." with retry_after while busy, 5xx when X stalls
WAITS = (3, 8, 20, 40)


def search(query, api_key, cursor=""):
    """One page: {"tweets": [...], "next_cursor": ..., "has_next_page": bool}. Raises when it keeps failing."""
    params = {"q": query, "product": "Latest"}
    if cursor:
        params["cursor"] = cursor
    request = urllib.request.Request(
        f"{API_URL}?{urllib.parse.urlencode(params)}",
        headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json", "User-Agent": "hermes-jobs"},
    )
    for wait in (*WAITS, None):
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                payload = json.loads(response.read().decode("utf-8", errors="replace"))
            payload["has_next_page"] = bool(payload.get("has_more") or payload.get("has_next_page"))
            payload["tweets"] = payload.get("tweets") or []
            return payload
        except urllib.error.HTTPError as exc:
            if wait is None or (exc.code != 429 and exc.code < 500):
                body = exc.read()[:150].decode("utf-8", "replace")
                raise RuntimeError(f"GetXAPI HTTP {exc.code}: {body}") from None
            try:
                asked = float(json.loads(exc.read() or b"{}").get("retry_after") or 0)
            except Exception:
                asked = 0
            time.sleep(max(wait, min(asked, 60)))
        except (urllib.error.URLError, TimeoutError, OSError):
            if wait is None:
                raise
            time.sleep(wait)

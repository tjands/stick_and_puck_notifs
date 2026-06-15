#!/usr/bin/env python3
"""
O'Brien Icehouse – Stick & Puck Session Notifier
-------------------------------------------------
Monitors the PerfectGym booking portal for new Stick & Puck sessions
and fires a Discord webhook when new ones appear.

Usage:
  python check_sessions.py          # normal run
  python check_sessions.py --debug  # saves screenshots + raw API dump
"""

import argparse
import json
import os
import re
import sys
import urllib.request
from datetime import datetime, date, timezone
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
ECOMMERCE_URL   = "https://icehouse.perfectgym.com.au/ClientPortal2/ecommerce/38ab6b431"
STATE_FILE      = Path("seen_sessions.json")
WEEKS_TO_CHECK  = 8        # How many weeks ahead to scan
PAGE_TIMEOUT_MS = 40_000   # Browser navigation timeout
STEP_WAIT_MS    = 2_500    # Wait after each "next week" click

DISCORD_WEBHOOK_URL = os.environ.get("DISCORD_WEBHOOK_URL", "")

# Selectors to try for the "next week" navigation button (tried in order)
NEXT_WEEK_SELECTORS = [
    "[class*='navigation_right']",
    "[class*='navigation-right']",
    "[data-ng-click*='next']",
    "[ng-click*='next']",
    "button[aria-label*='next' i]",
    "button[aria-label*='Next' i]",
    "button:has-text('›')",
    "button:has-text('>')",
    "button:has-text('Next')",
]


# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
def log(msg: str) -> None:
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)


# ---------------------------------------------------------------------------
# State management
# ---------------------------------------------------------------------------
def load_state() -> dict:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text())
        except Exception as exc:
            log(f"Warning: could not read state file – {exc}")
    return {}


def save_state(state: dict) -> None:
    # Prune past sessions to keep the file small
    today_str = date.today().isoformat()
    pruned = {
        sid: s for sid, s in state.items()
        if _date_str(s.get("start", "")) >= today_str
    }
    STATE_FILE.write_text(json.dumps(pruned, indent=2, sort_keys=True))
    log(f"State saved – {len(pruned)} upcoming sessions tracked")


def _date_str(iso: str) -> str:
    """Return the YYYY-MM-DD portion of an ISO date string, or ''."""
    return iso[:10] if iso else ""


# ---------------------------------------------------------------------------
# Browser scraper
# ---------------------------------------------------------------------------
def scrape_sessions(debug: bool = False) -> dict:
    """
    Open the ecommerce booking page, intercept every JSON API response,
    navigate forward through WEEKS_TO_CHECK weeks, and return a dict of
    sessions keyed by their unique session ID.
    """
    from playwright.sync_api import sync_playwright, Response

    captured: list[dict] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            viewport={"width": 1280, "height": 900},
        )
        page = context.new_page()

        # ── Capture all JSON responses from the PerfectGym domain ──────────
        def on_response(resp: Response) -> None:
            if "perfectgym" not in resp.url:
                return
            try:
                ct = resp.headers.get("content-type", "")
                if "json" in ct and resp.status < 400:
                    body = resp.json()
                    captured.append({"url": resp.url, "body": body})
                    short_url = resp.url.split("perfectgym.com.au")[-1]
                    log(f"  API ← {short_url}")
            except Exception:
                pass

        page.on("response", on_response)

        # ── Initial page load ───────────────────────────────────────────────
        log("Loading booking page…")
        page.goto(ECOMMERCE_URL, wait_until="networkidle", timeout=PAGE_TIMEOUT_MS)
        page.wait_for_timeout(STEP_WAIT_MS)

        if debug:
            page.screenshot(path="debug_week_0.png", full_page=True)
            log("Debug: saved debug_week_0.png")

        # ── Navigate through upcoming weeks ─────────────────────────────────
        for week in range(1, WEEKS_TO_CHECK):
            clicked = False
            for selector in NEXT_WEEK_SELECTORS:
                try:
                    btn = page.locator(selector).first
                    if btn.is_visible(timeout=1_500):
                        btn.click()
                        page.wait_for_timeout(STEP_WAIT_MS)
                        log(f"  → advanced to week +{week}")
                        clicked = True
                        if debug:
                            page.screenshot(path=f"debug_week_{week}.png", full_page=True)
                        break
                except Exception:
                    continue

            if not clicked:
                log(f"  Could not advance past week +{week - 1}, stopping")
                break

        browser.close()

    log(f"Captured {len(captured)} API responses total")

    if debug:
        with open("debug_api_dump.json", "w") as f:
            json.dump(captured, f, indent=2, default=str)
        log("Debug: saved debug_api_dump.json")

    # ── Parse sessions out of captured responses ────────────────────────────
    sessions: dict = {}
    for item in captured:
        sessions.update(_parse_response(item["url"], item["body"]))

    log(f"Parsed {len(sessions)} unique sessions across all weeks")
    return sessions


def _first_set(*values):
    """Return the first value that is not None."""
    for v in values:
        if v is not None:
            return v
    return None


def _parse_response(url: str, body: Any) -> dict:
    """
    Extract session records from a single API response.
    PerfectGym can return sessions as a bare list or wrapped in a dict.
    """
    sessions: dict = {}
    items: list = []

    if isinstance(body, list):
        items = [b for b in body if isinstance(b, dict)]
    elif isinstance(body, dict):
        for key in ("sessions", "elements", "items", "data", "results", "classes"):
            v = body.get(key)
            if isinstance(v, list):
                items = [b for b in v if isinstance(b, dict)]
                break
        # Single-record response
        if not items and any(k in body for k in ("startDate", "start", "date")):
            items = [body]

    for item in items:
        start = _first_set(
            item.get("startDate"),
            item.get("start"),
            item.get("date"),
            item.get("startTime"),
        )
        if not isinstance(start, str) or not re.search(r"\d{4}-\d{2}-\d{2}", start):
            continue  # skip records without a recognisable ISO date

        sid = str(_first_set(
            item.get("id"),
            item.get("sessionId"),
            item.get("classId"),
            start,
        ))

        avail = _first_set(
            item.get("availableSpotsCount"),
            item.get("freeSpots"),
            item.get("seatsAvailable"),
            item.get("availableSlots"),
            item.get("availableCount"),
            item.get("available"),
        )

        ct = item.get("classType")
        name = (
            ct.get("name") if isinstance(ct, dict)
            else (str(ct) if ct else None)
        ) or item.get("name") or "Session"

        sessions[sid] = {
            "start":      start,
            "end":        _first_set(item.get("endDate"), item.get("end"), item.get("endTime"), ""),
            "available":  avail,
            "name":       name,
            "source_url": url,
        }

    return sessions


# ---------------------------------------------------------------------------
# Discord notification
# ---------------------------------------------------------------------------
def send_discord_notification(new_sessions: dict) -> None:
    if not DISCORD_WEBHOOK_URL:
        log("DISCORD_WEBHOOK_URL not set – skipping Discord notification")
        return

    lines = []
    for sid, s in sorted(new_sessions.items(), key=lambda x: x[1]["start"]):
        try:
            dt = datetime.fromisoformat(s["start"].replace("Z", "+00:00"))
            label = dt.strftime("%a %-d %b at %-I:%M %p")
        except Exception:
            label = s["start"]

        avail = s.get("available")
        suffix = f"  ({avail} spots left)" if isinstance(avail, int) else ""
        lines.append(f"🏒 **{label}**{suffix}")

    description = "\n".join(lines) if lines else "New sessions just dropped!"

    embed = {
        "title":       "🧊  New Stick & Puck Sessions Available!",
        "description": description + f"\n\n[**Book now →**]({ECOMMERCE_URL})",
        "color":       0x00A8FF,
        "footer":      {"text": "O'Brien Icehouse  •  Lace up before they fill!"},
        "timestamp":   datetime.now(timezone.utc).isoformat(),
    }

    payload = json.dumps({"embeds": [embed]}).encode()
    req = urllib.request.Request(
        DISCORD_WEBHOOK_URL,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as r:
        log(f"Discord webhook: {r.status}")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def main() -> int:
    parser = argparse.ArgumentParser(description="Icehouse Stick & Puck notifier")
    parser.add_argument("--debug", action="store_true",
                        help="Save screenshots + raw API dump for troubleshooting")
    args = parser.parse_args()

    log("=== O'Brien Icehouse – Stick & Puck Checker ===")

    current = scrape_sessions(debug=args.debug)

    if not current:
        log("⚠️  No sessions were found.")
        log("   Run with --debug to capture screenshots and the raw API dump.")
        log("   The page may require login, or the DOM/API structure may have changed.")
        return 0

    seen         = load_state()
    new_sessions = {sid: current[sid] for sid in set(current) - set(seen)}

    if new_sessions:
        log(f"🎉 {len(new_sessions)} new session(s) found!")
        for sid, s in sorted(new_sessions.items(), key=lambda x: x[1]["start"]):
            log(f"   {s['start']}  |  {s['name']}  |  available={s.get('available')}")
        send_discord_notification(new_sessions)
    else:
        log(f"No new sessions (tracking {len(current)} upcoming sessions)")

    save_state({**seen, **current})
    return len(new_sessions)


if __name__ == "__main__":
    sys.exit(main())

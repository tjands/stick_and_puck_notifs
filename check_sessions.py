#!/usr/bin/env python3
"""
O'Brien Icehouse – Stick & Puck Session Notifier  (v2)
-------------------------------------------------------
Calls the PerfectGym FacilityCalendar API directly — no browser needed.

Usage:
  python check_sessions.py          # normal run
  python check_sessions.py --debug  # print raw API response for troubleshooting
"""

import argparse
import json
import os
import sys
import urllib.request
import urllib.parse
from datetime import datetime, date, timedelta, timezone
from pathlib import Path

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
FLOW_ID         = "38ab6b431"
CLUB_ID         = 1
DAYS_PER_PAGE   = 5                  # how many days per API call (matches what the page uses)
WEEKS_TO_CHECK  = 8                  # how far ahead to scan
STATE_FILE      = Path("seen_sessions.json")
DISCORD_WEBHOOK_URL = os.environ.get("DISCORD_WEBHOOK_URL", "")

BOOKING_URL = f"https://icehouse.perfectgym.com.au/ClientPortal2/ecommerce/{FLOW_ID}"
CALENDAR_API = "https://icehouse.perfectgym.com.au/ClientPortal2/api/ECommerce/FacilityCalendar/GetCalendar"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept":     "application/json, text/plain, */*",
    "Referer":    BOOKING_URL,
}


# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
def log(msg: str) -> None:
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------
def fetch_calendar(for_date: date) -> dict | list:
    """Fetch one page of the FacilityCalendar for a given start date."""
    params = urllib.parse.urlencode({
        "flowId":     FLOW_ID,
        "lang":       "en",
        "clubId":     str(CLUB_ID),
        "date":       for_date.isoformat(),
        "daysPerPage": str(DAYS_PER_PAGE),
    })
    url = f"{CALENDAR_API}?{params}"
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read())


def scrape_all_sessions(debug: bool = False) -> dict:
    """
    Page through WEEKS_TO_CHECK weeks of the FacilityCalendar and return
    every session found, keyed by a unique session ID.
    """
    sessions: dict = {}
    today = date.today()
    total_days = WEEKS_TO_CHECK * 7

    log(f"Scanning {WEEKS_TO_CHECK} weeks ({total_days} days) from {today}…")

    for offset in range(0, total_days, DAYS_PER_PAGE):
        check_date = today + timedelta(days=offset)
        try:
            data = fetch_calendar(check_date)

            if debug and offset == 0:
                log("=== RAW API RESPONSE (first page) ===")
                print(json.dumps(data, indent=2))
                log("=== END RAW RESPONSE ===")

            found = parse_calendar(data)
            log(f"  {check_date}: {len(found)} session(s)")
            sessions.update(found)

        except Exception as exc:
            log(f"  {check_date}: ERROR – {exc}")

    return sessions


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------
def _first(*values):
    """Return the first non-None value from args."""
    return next((v for v in values if v is not None), None)


def parse_calendar(data) -> dict:
    """
    Extract sessions from a FacilityCalendar GetCalendar response.

    We don't have the schema documented, so we try every known pattern.
    The debug flag will dump the raw response so we can refine if needed.
    """
    sessions: dict = {}

    # Normalise: the root might be a list or a dict wrapping a list
    if isinstance(data, list):
        day_items = data
    elif isinstance(data, dict):
        day_items = _first(
            data.get("days"),
            data.get("calendarDays"),
            data.get("dates"),
            data.get("items"),
            data.get("slots"),
        ) or []
        # Some responses are a single flat day object
        if not day_items and ("timeSlots" in data or "slots" in data or "hours" in data):
            day_items = [data]
    else:
        return sessions

    for item in day_items:
        if not isinstance(item, dict):
            continue

        # ── Pattern A: day container with nested slots ──────────────────────
        day_date = _first(
            item.get("date"),
            item.get("day"),
            item.get("calendarDate"),
            item.get("startDate"),
        )
        sub_slots = _first(
            item.get("timeSlots"),
            item.get("slots"),
            item.get("hours"),
            item.get("sessions"),
            item.get("bookings"),
        )

        if day_date and isinstance(sub_slots, list):
            for slot in sub_slots:
                if isinstance(slot, dict):
                    result = _slot_to_session(slot, str(day_date))
                    if result:
                        sid, s = result
                        sessions[sid] = s
            continue

        # ── Pattern B: item IS a flat session ──────────────────────────────
        result = _slot_to_session(item, "")
        if result:
            sid, s = result
            sessions[sid] = s

    return sessions


def _slot_to_session(item: dict, day_date: str):
    """Try to pull a bookable session out of a dict. Returns (sid, session) or None."""

    # Find a start time / datetime
    start = _first(
        item.get("startDate"),
        item.get("startTime"),
        item.get("start"),
        item.get("time"),
        item.get("from"),
        item.get("dateFrom"),
    )
    if not start:
        return None

    start = str(start)

    # Build a full ISO-style key
    if "T" in start or (len(start) >= 10 and start[4] == "-" and start[7] == "-"):
        full_start = start                         # already a full datetime
    elif day_date:
        full_start = f"{day_date}T{start}"        # combine date + time
    else:
        full_start = start

    # Require something date-shaped
    if len(full_start) < 8:
        return None

    # Availability (any of several possible field names)
    avail = _first(
        item.get("availableSlots"),
        item.get("remainingSlots"),
        item.get("freeSlots"),
        item.get("spotsAvailable"),
        item.get("slotsLeft"),
        item.get("availableCount"),
        item.get("available"),
    )

    sid = str(_first(
        item.get("id"),
        item.get("slotId"),
        item.get("sessionId"),
        item.get("facilityBookingId"),
        full_start,
    ))

    return sid, {
        "start":     full_start,
        "end":       str(_first(item.get("endDate"), item.get("endTime"), item.get("end"), item.get("to"), "") or ""),
        "available": avail,
        "name":      _first(item.get("name"), item.get("facilityName"), "Stick & Puck"),
    }


# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------
def load_state() -> dict:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text())
        except Exception as exc:
            log(f"Warning: could not read state file – {exc}")
    return {}


def save_state(state: dict) -> None:
    today_str = date.today().isoformat()
    pruned = {sid: s for sid, s in state.items() if str(s.get("start", ""))[:10] >= today_str}
    STATE_FILE.write_text(json.dumps(pruned, indent=2, sort_keys=True))
    log(f"State saved – {len(pruned)} upcoming sessions tracked")


# ---------------------------------------------------------------------------
# Discord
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
        suffix = f"  ({avail} spots)" if isinstance(avail, int) else ""
        lines.append(f"🏒 **{label}**{suffix}")

    description = "\n".join(lines) or "New sessions just dropped!"

    embed = {
        "title":       "🧊  New Stick & Puck Sessions Available!",
        "description": description + f"\n\n[**Book now →**]({BOOKING_URL})",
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
                        help="Print raw API response to diagnose parse failures")
    args = parser.parse_args()

    log("=== O'Brien Icehouse – Stick & Puck Checker (v2) ===")

    current = scrape_all_sessions(debug=args.debug)

    if not current:
        log("⚠️  No sessions found across any dates.")
        log("   Run with --debug to see the raw API response and diagnose the issue.")
        return 0

    seen         = load_state()
    new_sessions = {sid: current[sid] for sid in set(current) - set(seen)}

    if new_sessions:
        log(f"🎉 {len(new_sessions)} new session(s) found!")
        for sid, s in sorted(new_sessions.items(), key=lambda x: x[1]["start"]):
            log(f"   {s['start']}  available={s.get('available')}")
        send_discord_notification(new_sessions)
    else:
        log(f"No new sessions (tracking {len(current)} upcoming sessions)")

    save_state({**seen, **current})
    return len(new_sessions)


if __name__ == "__main__":
    sys.exit(main())

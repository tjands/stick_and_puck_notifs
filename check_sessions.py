#!/usr/bin/env python3
"""
O'Brien Icehouse – Stick & Puck Session Notifier  (v3)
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
import urllib.error
from datetime import datetime, date, timedelta, timezone
from pathlib import Path

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
FLOW_ID         = "38ab6b431"
CLUB_ID         = 1
DAYS_PER_PAGE   = 5
WEEKS_TO_CHECK  = 8
STATE_FILE      = Path("seen_sessions.json")
DISCORD_WEBHOOK_URL = os.environ.get("DISCORD_WEBHOOK_URL", "")

# Max sessions to list individually in a Discord embed before summarising.
# Keeps the description under Discord's 4096-char limit.
DISCORD_MAX_LIST = 25

BOOKING_URL  = f"https://icehouse.perfectgym.com.au/ClientPortal2/ecommerce/{FLOW_ID}"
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
    params = urllib.parse.urlencode({
        "flowId":      FLOW_ID,
        "lang":        "en",
        "clubId":      str(CLUB_ID),
        "date":        for_date.isoformat(),
        "daysPerPage": str(DAYS_PER_PAGE),
    })
    url = f"{CALENDAR_API}?{params}"
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read())


def scrape_all_sessions(debug: bool = False) -> dict:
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


def _extract_datetime(raw) -> str | None:
    """
    PerfectGym FacilityCalendar wraps datetimes in structured objects:
      {"name": "9:00 AM", "value": "2026-06-16T09:00:00", "format": "ShortTime"}
    Extract the .value if it's a dict, otherwise stringify directly.
    """
    if raw is None:
        return None
    if isinstance(raw, dict):
        v = raw.get("value")
        return str(v) if v else None
    return str(raw)


def parse_calendar(data) -> dict:
    sessions: dict = {}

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
        if not day_items and any(k in data for k in ("timeSlots", "slots", "hours")):
            day_items = [data]
    else:
        return sessions

    for item in day_items:
        if not isinstance(item, dict):
            continue

        # ── Pattern A: day container with nested time slots ─────────────────
        day_date = _extract_datetime(_first(
            item.get("date"),
            item.get("day"),
            item.get("calendarDate"),
            item.get("startDate"),
        ))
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
                    result = _slot_to_session(slot, day_date[:10])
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
    """
    Extract a bookable session from a dict. Returns (sid, session) or None.

    PerfectGym FacilityCalendar represents times as structured objects:
      {"name": "9:00 AM", "value": "2026-06-16T09:00:00", "format": "ShortTime"}
    _extract_datetime() handles both this form and plain strings.
    """
    start = _extract_datetime(_first(
        item.get("startDate"),
        item.get("startTime"),
        item.get("start"),
        item.get("time"),
        item.get("from"),
        item.get("dateFrom"),
    ))
    if not start:
        return None

    # Build a full ISO-style key
    if "T" in start and len(start) >= 16:
        full_start = start                   # already a full datetime
    elif day_date:
        full_start = f"{day_date}T{start}"  # combine date + time-only string
    else:
        full_start = start

    # Require something datetime-shaped
    if len(full_start) < 10:
        return None

    # Availability — PerfectGym may use isAvailable (bool) or a count field
    avail = _first(
        item.get("isAvailable"),
        item.get("availableSlots"),
        item.get("remainingSlots"),
        item.get("freeSlots"),
        item.get("spotsAvailable"),
        item.get("slotsLeft"),
        item.get("availableCount"),
        item.get("available"),
    )

    # Session ID
    sid = str(_first(
        item.get("id"),
        item.get("slotId"),
        item.get("sessionId"),
        item.get("facilityBookingId"),
        full_start,
    ))

    # Session name — ignore display-only time strings like "9:00 AM"
    raw_name = _first(item.get("name"), item.get("facilityName"))
    if isinstance(raw_name, str) and ("AM" in raw_name or "PM" in raw_name):
        raw_name = None   # just a time label, not a session name

    end_raw = _extract_datetime(_first(
        item.get("endDate"),
        item.get("endTime"),
        item.get("end"),
        item.get("to"),
    ))

    return sid, {
        "start":     full_start,
        "end":       end_raw or "",
        "available": avail,
        "name":      raw_name or "Stick & Puck",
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

    total = len(new_sessions)
    sorted_sessions = sorted(new_sessions.items(), key=lambda x: x[1]["start"])

    lines = []
    for sid, s in sorted_sessions[:DISCORD_MAX_LIST]:
        try:
            dt = datetime.fromisoformat(s["start"].replace("Z", "+00:00"))
            label = dt.strftime("%a %-d %b at %-I:%M %p")
        except Exception:
            label = s["start"]

        avail = s.get("available")
        if isinstance(avail, int):
            suffix = f"  ({avail} spots)"
        elif avail is True:
            suffix = "  (available)"
        else:
            suffix = ""
        lines.append(f"🏒 **{label}**{suffix}")

    if total > DISCORD_MAX_LIST:
        lines.append(f"…and **{total - DISCORD_MAX_LIST}** more. Check the booking page!")

    description = "\n".join(lines) or "New sessions just dropped!"
    description += f"\n\n[**Book now →**]({BOOKING_URL})"

    # Stay well under Discord's 4096-char embed description limit
    if len(description) > 4000:
        description = description[:3990] + "…"

    embed = {
        "title":       f"🧊  {total} New Stick & Puck Session{'s' if total != 1 else ''} Available!",
        "description": description,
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
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            log(f"Discord webhook: {r.status} OK")
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        log(f"Discord webhook error {e.code} {e.reason}: {body[:300]}")
        raise


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def main() -> int:
    parser = argparse.ArgumentParser(description="Icehouse Stick & Puck notifier")
    parser.add_argument("--debug", action="store_true",
                        help="Print raw API response to diagnose parse failures")
    args = parser.parse_args()

    log("=== O'Brien Icehouse – Stick & Puck Checker (v3) ===")

    current = scrape_all_sessions(debug=args.debug)

    if not current:
        log("⚠️  No sessions found across any dates.")
        log("   Run with --debug to see the raw API response.")
        return 0

    seen         = load_state()
    new_sessions = {sid: current[sid] for sid in set(current) - set(seen)}

    if new_sessions:
        log(f"🎉 {len(new_sessions)} new session(s) found!")
        for sid, s in sorted(new_sessions.items(), key=lambda x: x[1]["start"])[:10]:
            log(f"   {s['start']}  available={s.get('available')}")
        if len(new_sessions) > 10:
            log(f"   … and {len(new_sessions) - 10} more")
        send_discord_notification(new_sessions)
    else:
        log(f"No new sessions (tracking {len(current)} upcoming sessions)")

    save_state({**seen, **current})
    return len(new_sessions)


if __name__ == "__main__":
    sys.exit(main())

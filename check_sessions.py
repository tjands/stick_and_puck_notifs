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

# Only sessions whose zone name contains this text (case-insensitive) are
# tracked. Empty = track every zone.
ZONE_FILTER = os.environ.get("ZONE_FILTER", "Stick")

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
            if debug:
                zones = sorted({z.get("name") for d in data.get("days") or []
                                for h in d.get("hours") or []
                                for z in h.get("clubZones") or []})
                log(f"    zones on calendar: {zones}")
            sessions.update(found)

        except Exception as exc:
            log(f"  {check_date}: ERROR – {exc}")

    return sessions


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------
def _extract_datetime(raw) -> str | None:
    """
    PerfectGym wraps times in structured objects:
      {"name": "9:00 AM", "value": "2026-06-16T09:00:00", "format": "ShortTime"}
    Extract .value from a dict, otherwise stringify directly.
    """
    if raw is None:
        return None
    if isinstance(raw, dict):
        v = raw.get("value")
        return str(v) if v else None
    return str(raw)


def parse_calendar(data) -> dict:
    """
    GetCalendar response shape:
      {"paging": {...},
       "days": [{"date": {"date": "2026-11-28", ...},
                 "hours": [{"startTime": {"value": "2026-11-28T14:00:00", ...},
                            "intervalInMinutes": 60,
                            "inPast": false,
                            "clubZones": [{"name": "Public Skating",
                                           "isAvailable": true,
                                           "occupancy": 12}]}]}]}
    Each (hour, zone) pair is one bookable session.
    """
    sessions: dict = {}
    if not isinstance(data, dict):
        return sessions

    for day in data.get("days") or []:
        for hour in day.get("hours") or []:
            start = _extract_datetime(hour.get("startTime"))
            if not start or hour.get("inPast"):
                continue

            end = ""
            minutes = hour.get("intervalInMinutes")
            if isinstance(minutes, int):
                try:
                    end = (datetime.fromisoformat(start) + timedelta(minutes=minutes)).isoformat()
                except ValueError:
                    pass

            for zone in hour.get("clubZones") or []:
                name = str(zone.get("name") or "").strip()
                if not zone.get("isAvailable"):
                    continue
                if ZONE_FILTER and ZONE_FILTER.lower() not in name.lower():
                    continue
                sessions[f"{start}|{name}"] = {
                    "start":     start,
                    "end":       end,
                    "available": True,
                    "occupancy": zone.get("occupancy"),
                    "name":      name or "Session",
                }

    return sessions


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

        occ = s.get("occupancy")
        suffix = f"  ({occ}% full)" if isinstance(occ, int) else ""
        lines.append(f"🏒 **{label}** – {s['name']}{suffix}")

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
            log(f"   {s['start']}  {s['name']}  occupancy={s.get('occupancy')}")
        if len(new_sessions) > 10:
            log(f"   … and {len(new_sessions) - 10} more")
        send_discord_notification(new_sessions)
    else:
        log(f"No new sessions (tracking {len(current)} upcoming sessions)")

    save_state({**seen, **current})
    return 0


if __name__ == "__main__":
    sys.exit(main())

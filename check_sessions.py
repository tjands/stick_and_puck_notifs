#!/usr/bin/env python3
"""
O'Brien Icehouse – Stick & Puck Session Notifier  (v3)
-------------------------------------------------------
Calls the PerfectGym ClientPortal2 Classes API directly — no browser needed.

Usage:
  python check_sessions.py          # normal run
  python check_sessions.py --debug  # list every class name seen (checks the filter)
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
CLUB_ID         = 1
WEEKS_TO_CHECK  = 8
STATE_FILE      = Path("seen_sessions.json")
PING_STATE_FILE = Path("ping_state.json")

# After an @everyone alert, later alerts still post but without the ping
# until this many hours have passed.
PING_COOLDOWN_HOURS = 24
DISCORD_WEBHOOK_URL = os.environ.get("DISCORD_WEBHOOK_URL", "")

# Display name for the bot's messages (overrides the webhook's own name).
DISCORD_USERNAME = os.environ.get("DISCORD_USERNAME", "Tim's Icehouse Bot")

# Only classes whose name contains this text (case-insensitive) are tracked.
CLASS_FILTER = os.environ.get("CLASS_FILTER", "stick")

# Max sessions to list individually in a Discord embed before summarising.
# Keeps the description under Discord's 4096-char limit.
DISCORD_MAX_LIST = 25

PORTAL      = "https://icehouse.perfectgym.com.au/ClientPortal2"
BOOKING_URL = f"{PORTAL}/#/Classes/{CLUB_ID}/List"
CLASSES_API = f"{PORTAL}/Classes/ClassCalendar/WeeklyClasses"

HEADERS = {
    "User-Agent":       "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept":           "application/json, text/plain, */*",
    "Content-Type":     "application/json",
    "Referer":          f"{PORTAL}/",
    "X-Requested-With": "XMLHttpRequest",
}


# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
def log(msg: str) -> None:
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------
def fetch_week(for_date: date) -> dict:
    body = json.dumps({
        "clubId":      CLUB_ID,
        "date":        for_date.isoformat(),
        "categoryId":  None,
        "timeTableId": None,
        "trainerId":   None,
        "zoneId":      None,
    }).encode()
    req = urllib.request.Request(CLASSES_API, data=body, headers=HEADERS, method="POST")
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())


def scrape_all_sessions(debug: bool = False) -> tuple[dict, int, list]:
    """Returns (matching bookable sessions, failed request count, all matching classes)."""
    sessions: dict = {}
    matching: dict = {}
    all_names: dict = {}
    errors = 0
    today = date.today()

    log(f"Scanning {WEEKS_TO_CHECK} weeks from {today} for classes matching '{CLASS_FILTER}'…")

    for week in range(WEEKS_TO_CHECK):
        check_date = today + timedelta(weeks=week)
        try:
            data = fetch_week(check_date)
            classes = list(iter_classes(data))
            for c in classes:
                all_names[c.get("Name")] = all_names.get(c.get("Name"), 0) + 1
            found = {sid: s for sid, s in map(class_to_session, classes) if sid}
            for c in classes:
                if CLASS_FILTER.lower() in str(c.get("Name") or "").lower():
                    matching[c["Id"]] = c
            log(f"  week of {check_date}: {len(classes)} class(es), {len(found)} matching & bookable")
            sessions.update(found)
        except Exception as exc:
            errors += 1
            log(f"  week of {check_date}: ERROR – {exc}")

    if debug:
        log("=== CLASS NAMES SEEN (name: count) ===")
        for name, n in sorted(all_names.items(), key=lambda x: -x[1]):
            log(f"    {name}: {n}")

    return sessions, errors, sorted(matching.values(), key=lambda c: str(c.get("StartTime")))


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------
def iter_classes(node):
    """
    WeeklyClasses nests classes as
      CalendarData[] -> ClassesPerHour[] -> ClassesPerDay[][] -> {class}
    (DailyClasses uses CalendarData[] -> Classes[]). Walk the tree and yield
    every dict that looks like a class, so either shape works.
    """
    if isinstance(node, dict):
        if "Id" in node and "StartTime" in node and "Name" in node:
            yield node
            return
        for v in node.values():
            yield from iter_classes(v)
    elif isinstance(node, list):
        for v in node:
            yield from iter_classes(v)


def _parse_duration(iso: str) -> timedelta | None:
    """Parse simple ISO-8601 durations like PT1H, PT1H30M, PT45M."""
    if not isinstance(iso, str) or not iso.startswith("PT"):
        return None
    hours = minutes = 0
    num = ""
    for ch in iso[2:]:
        if ch.isdigit():
            num += ch
        elif ch == "H":
            hours, num = int(num or 0), ""
        elif ch == "M":
            minutes, num = int(num or 0), ""
        else:
            num = ""
    return timedelta(hours=hours, minutes=minutes)


def class_to_session(c: dict):
    name = str(c.get("Name") or "")
    if CLASS_FILTER and CLASS_FILTER.lower() not in name.lower():
        return None, None
    if c.get("Status") != "Bookable":
        return None, None

    start = str(c.get("StartTime") or "")
    end = ""
    dur = _parse_duration(c.get("Duration"))
    if dur and start:
        try:
            end = (datetime.fromisoformat(start) + dur).isoformat()
        except ValueError:
            pass

    bi = c.get("BookingIndicator") or {}
    return str(c["Id"]), {
        "start":     start,
        "end":       end,
        "name":      name,
        "available": bi.get("Available"),
        "limit":     bi.get("Limit"),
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


def load_last_ping() -> datetime | None:
    try:
        raw = json.loads(PING_STATE_FILE.read_text()).get("last_everyone_ping")
        return datetime.fromisoformat(raw) if raw else None
    except FileNotFoundError:
        return None
    except Exception as exc:
        log(f"Warning: could not read ping state – {exc}")
        return None


def save_last_ping(when: datetime) -> None:
    PING_STATE_FILE.write_text(json.dumps({"last_everyone_ping": when.isoformat()}, indent=2) + "\n")


def should_ping(now: datetime) -> bool:
    last = load_last_ping()
    if last is None:
        return True
    elapsed = now - last
    if elapsed >= timedelta(hours=PING_COOLDOWN_HOURS):
        return True
    remaining = timedelta(hours=PING_COOLDOWN_HOURS) - elapsed
    log(f"@everyone on cooldown – last ping {last:%Y-%m-%d %H:%M} UTC, "
        f"{remaining.total_seconds() / 3600:.1f}h remaining")
    return False


# ---------------------------------------------------------------------------
# Discord
# ---------------------------------------------------------------------------
def send_discord_notification(new_sessions: dict) -> None:
    if not DISCORD_WEBHOOK_URL:
        log("DISCORD_WEBHOOK_URL not set – skipping Discord notification")
        return

    now = datetime.now(timezone.utc)
    ping = should_ping(now)

    total = len(new_sessions)
    sorted_sessions = sorted(new_sessions.items(), key=lambda x: x[1]["start"])

    lines = []
    for sid, s in sorted_sessions[:DISCORD_MAX_LIST]:
        try:
            dt = datetime.fromisoformat(s["start"].replace("Z", "+00:00"))
            label = dt.strftime("%a %-d %b at %-I:%M %p")
        except Exception:
            label = s["start"]

        avail, limit = s.get("available"), s.get("limit")
        if isinstance(avail, int) and isinstance(limit, int):
            suffix = f"  ({avail}/{limit} spots left)"
        elif isinstance(avail, int):
            suffix = f"  ({avail} spots left)"
        else:
            suffix = ""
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

    _post_embed(embed, ping_everyone=ping)
    if ping:
        save_last_ping(now)   # only after Discord accepted the message
        log(f"@everyone sent – next ping allowed after {now + timedelta(hours=PING_COOLDOWN_HOURS):%Y-%m-%d %H:%M} UTC")


def _post_embed(embed: dict, ping_everyone: bool = False) -> None:
    message = {"username": DISCORD_USERNAME, "embeds": [embed]}
    if ping_everyone:
        # Mentions only fire from message content, not from embeds.
        message["content"] = "@everyone New Stick & Puck session(s) just opened! 🏒"
        message["allowed_mentions"] = {"parse": ["everyone"]}
    else:
        message["allowed_mentions"] = {"parse": []}
    payload = json.dumps(message).encode()
    req = urllib.request.Request(
        DISCORD_WEBHOOK_URL,
        data=payload,
        headers={"Content-Type": "application/json", "User-Agent": HEADERS["User-Agent"]},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            log(f"Discord webhook: {r.status} OK")
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        log(f"Discord webhook error {e.code} {e.reason}: {body[:300]}")
        raise


def send_discord_summary(classes: list, heartbeat: bool = False) -> None:
    """Post every upcoming matching class, whatever its status. Never pings."""
    if not DISCORD_WEBHOOK_URL:
        log("DISCORD_WEBHOOK_URL not set – skipping Discord summary")
        return

    lines = []
    for c in classes[:DISCORD_MAX_LIST]:
        try:
            label = datetime.fromisoformat(str(c["StartTime"])).strftime("%a %-d %b at %-I:%M %p")
        except Exception:
            label = str(c.get("StartTime"))
        bi = c.get("BookingIndicator") or {}
        status = c.get("Status") or "Unknown"
        if status == "Bookable" and isinstance(bi.get("Available"), int):
            detail = f"✅ {bi['Available']}/{bi.get('Limit')} spots left"
        elif isinstance(bi.get("Available"), int):
            detail = f"⛔ {status} ({bi['Available']}/{bi.get('Limit')} spots)"
        else:
            detail = f"⛔ {status}"
        lines.append(f"🏒 **{label}** – {detail}")

    if not lines:
        lines.append(f"No '{CLASS_FILTER}' classes on the timetable for the next {WEEKS_TO_CHECK} weeks.")
    elif len(classes) > DISCORD_MAX_LIST:
        lines.append(f"…and **{len(classes) - DISCORD_MAX_LIST}** more.")

    description = "\n".join(lines) + f"\n\n[**Open timetable →**]({BOOKING_URL})"
    if heartbeat:
        title  = "✅  Daily check-in – bot is running, no new sessions"
        footer = "O'Brien Icehouse  •  Daily status update (checks run hourly)"
        color  = 0x57F287
    else:
        title  = f"📋  Stick & Puck schedule – next {WEEKS_TO_CHECK} weeks"
        footer = "O'Brien Icehouse  •  Summary requested manually"
        color  = 0x00A8FF
    _post_embed({
        "title":       title,
        "description": description[:4000],
        "color":       color,
        "footer":      {"text": footer},
        "timestamp":   datetime.now(timezone.utc).isoformat(),
    })


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def main() -> int:
    parser = argparse.ArgumentParser(description="Icehouse Stick & Puck notifier")
    parser.add_argument("--debug", action="store_true",
                        help="List every class name seen, to check the filter")
    parser.add_argument("--summary", action="store_true",
                        help="Post the full current schedule to Discord, then exit")
    parser.add_argument("--heartbeat", action="store_true",
                        help="Normal run, plus a no-ping status post if nothing new was found")
    args = parser.parse_args()

    log("=== O'Brien Icehouse – Stick & Puck Checker (v3) ===")

    current, errors, matching = scrape_all_sessions(debug=args.debug)

    if args.summary:
        if errors == WEEKS_TO_CHECK:
            log("❌ Every request failed – not posting a summary.")
            return 1
        log(f"Posting summary of {len(matching)} matching class(es) to Discord")
        send_discord_summary(matching)
        return 0

    if errors == WEEKS_TO_CHECK:
        log("❌ Every request failed – the API may be down or have moved.")
        return 1

    if not current:
        log("No matching bookable sessions found right now.")
        if args.debug:
            return 0

    seen         = load_state()
    new_sessions = {sid: current[sid] for sid in set(current) - set(seen)}

    if new_sessions:
        log(f"🎉 {len(new_sessions)} new session(s) found!")
        for sid, s in sorted(new_sessions.items(), key=lambda x: x[1]["start"])[:10]:
            log(f"   {s['start']}  {s['name']}  spots={s.get('available')}/{s.get('limit')}")
        if len(new_sessions) > 10:
            log(f"   … and {len(new_sessions) - 10} more")
        send_discord_notification(new_sessions)
    else:
        log(f"No new sessions (tracking {len(current)} upcoming sessions)")
        if args.heartbeat:
            log("Posting daily status update to Discord")
            send_discord_summary(matching, heartbeat=True)

    save_state({**seen, **current})
    return 0


if __name__ == "__main__":
    sys.exit(main())

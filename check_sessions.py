#!/usr/bin/env python3
"""
Stick & Puck Session Notifier  (v4 – multiple rinks)
----------------------------------------------------
Checks each rink's booking system directly (plain HTTP, no browser) and posts
new Stick & Puck sessions to Discord.

Rinks:
  icehouse – O'Brien Icehouse, PerfectGym ClientPortal2 Classes API
  icehq    – IceHQ, Squarespace store product (each session is a variant)

Usage:
  python check_sessions.py              # normal run
  python check_sessions.py --debug      # list what each rink returned (checks filters)
  python check_sessions.py --summary    # post the current schedule to Discord, then exit
  python check_sessions.py --heartbeat  # normal run + no-ping status post if nothing new
  python check_sessions.py --auto-heartbeat  # as --heartbeat, but only once a day after 8:30am Melbourne
"""

import argparse
import json
import os
import re
import sys
import urllib.request
import urllib.error
from datetime import datetime, date, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
STATE_FILE      = Path("seen_sessions.json")
PING_STATE_FILE = Path("ping_state.json")

# After an @everyone alert for a rink, later alerts for that rink still post
# but without the ping until this many hours have passed.
PING_COOLDOWN_HOURS = 24

DISCORD_WEBHOOK_URL = os.environ.get("DISCORD_WEBHOOK_URL", "")

# --auto-heartbeat posts the daily check-in on the first run after this
# Melbourne time each day (the last one posted is kept in ping_state.json).
LOCAL_TZ       = ZoneInfo("Australia/Melbourne")
HEARTBEAT_TIME = time(8, 30)


# Max sessions to list individually in a Discord embed before summarising.
# Keeps the description under Discord's 4096-char limit.
DISCORD_MAX_LIST = 25

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"

# ── O'Brien Icehouse (PerfectGym) ──────────────────────────────────────────
ICEHOUSE_CLUB_ID      = 1
ICEHOUSE_WEEKS        = 8
ICEHOUSE_CLASS_FILTER = os.environ.get("CLASS_FILTER", "stick")
ICEHOUSE_PORTAL       = "https://icehouse.perfectgym.com.au/ClientPortal2"
ICEHOUSE_BOOKING_URL  = f"{ICEHOUSE_PORTAL}/#/Classes/{ICEHOUSE_CLUB_ID}/List"
ICEHOUSE_API          = f"{ICEHOUSE_PORTAL}/Classes/ClassCalendar/WeeklyClasses"

# ── IceHQ (Squarespace) ─────────────────────────────────────────────────────
ICEHQ_BOOKING_URL = "https://www.icehq.com.au/purchase-page/stick-and-puck"


# ---------------------------------------------------------------------------
# Logging / HTTP
# ---------------------------------------------------------------------------
def log(msg: str) -> None:
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)


def http_json(url: str, body: dict | None = None, headers: dict | None = None):
    h = {"User-Agent": USER_AGENT, "Accept": "application/json, text/plain, */*"}
    h.update(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=h,
                                 method="POST" if body is not None else "GET")
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())


def fmt_start(iso: str) -> str | None:
    try:
        return datetime.fromisoformat(iso).strftime("%a %-d %b at %-I:%M %p")
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Rink: O'Brien Icehouse
# ---------------------------------------------------------------------------
def _iter_classes(node):
    """
    WeeklyClasses nests classes as
      CalendarData[] -> ClassesPerHour[] -> ClassesPerDay[][] -> {class}
    Walk the tree and yield every dict that looks like a class.
    """
    if isinstance(node, dict):
        if "Id" in node and "StartTime" in node and "Name" in node:
            yield node
            return
        for v in node.values():
            yield from _iter_classes(v)
    elif isinstance(node, list):
        for v in node:
            yield from _iter_classes(v)


def _parse_duration(iso: str) -> timedelta | None:
    """Parse simple ISO-8601 durations like PT1H, PT1H30M, PT45M."""
    m = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?", iso or "")
    if not m:
        return None
    return timedelta(hours=int(m[1] or 0), minutes=int(m[2] or 0))


def fetch_icehouse(debug: bool = False) -> list[dict]:
    """Every matching Stick & Puck class over the next few weeks, any status."""
    found: dict = {}
    names: dict = {}
    errors = 0
    today = date.today()

    for week in range(ICEHOUSE_WEEKS):
        check_date = today + timedelta(weeks=week)
        try:
            data = http_json(
                ICEHOUSE_API,
                body={"clubId": ICEHOUSE_CLUB_ID, "date": check_date.isoformat(),
                      "categoryId": None, "timeTableId": None,
                      "trainerId": None, "zoneId": None},
                headers={"Referer": f"{ICEHOUSE_PORTAL}/", "X-Requested-With": "XMLHttpRequest"},
            )
        except Exception as exc:
            errors += 1
            log(f"  [icehouse] week of {check_date}: ERROR – {exc}")
            continue

        classes = list(_iter_classes(data))
        hits = 0
        for c in classes:
            name = str(c.get("Name") or "")
            names[name] = names.get(name, 0) + 1
            if ICEHOUSE_CLASS_FILTER.lower() not in name.lower():
                continue
            hits += 1
            start = str(c.get("StartTime") or "")
            end = ""
            dur = _parse_duration(c.get("Duration"))
            if dur and start:
                try:
                    end = (datetime.fromisoformat(start) + dur).isoformat()
                except ValueError:
                    pass
            bi = c.get("BookingIndicator") or {}
            found[str(c["Id"])] = {
                "id":        str(c["Id"]),
                "start":     start,
                "end":       end,
                "label":     fmt_start(start) or start,
                "name":      name,
                "bookable":  c.get("Status") == "Bookable",
                "status":    c.get("Status") or "Unknown",
                "available": bi.get("Available"),
                "limit":     bi.get("Limit"),
            }
        log(f"  [icehouse] week of {check_date}: {len(classes)} class(es), {hits} Stick & Puck")

    if debug:
        log("  [icehouse] class names seen:")
        for name, n in sorted(names.items(), key=lambda x: -x[1]):
            log(f"      {name}: {n}")

    if errors == ICEHOUSE_WEEKS:
        raise RuntimeError("every Icehouse request failed")
    return sorted(found.values(), key=lambda s: s["start"])


# ---------------------------------------------------------------------------
# Rink: IceHQ
# ---------------------------------------------------------------------------
_MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july",
     "august", "september", "october", "november", "december"], start=1)}


def parse_icehq_label(label: str, today: date | None = None) -> str:
    """
    Turn a variant label like "Monday 30th November 10am-11:15am" into an ISO
    start time. The label has no year, so pick the year that puts the date
    closest to today (a December label read in January is last year's, a
    January label read in December is next year's). Returns "" if unparseable.
    """
    today = today or date.today()
    m = re.search(r"(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]+)", label)
    if not m:
        return ""
    day = int(m[1])
    month = next((n for name, n in _MONTHS.items() if name.startswith(m[2].lower()[:3])), None)
    if not month:
        return ""

    t = re.search(r"(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm)", label[m.end():], re.I)
    hour, minute = 0, 0
    if t:
        hour = int(t[1]) % 12 + (12 if t[3].lower() == "pm" else 0)
        minute = int(t[2] or 0)

    candidates = []
    for year in (today.year - 1, today.year, today.year + 1):
        try:
            candidates.append(datetime(year, month, day, hour, minute))
        except ValueError:
            pass
    if not candidates:
        return ""
    best = min(candidates, key=lambda d: abs(d.date() - today))
    return best.isoformat()


def fetch_icehq(debug: bool = False) -> list[dict]:
    """Every session variant on the Stick & Puck product, sold out or not."""
    data = http_json(f"{ICEHQ_BOOKING_URL}?format=json")
    item = data.get("item") or {}
    variants = item.get("variants") or (item.get("structuredContent") or {}).get("variants") or []
    if not variants:
        raise RuntimeError("no variants on the IceHQ Stick & Puck product")

    sessions = []
    for v in variants:
        label = " ".join(str(x) for x in (v.get("attributes") or {}).values()).strip()
        start = parse_icehq_label(label)
        in_stock = bool(v.get("unlimited")) or (v.get("qtyInStock") or 0) > 0
        sessions.append({
            "id":        str(v.get("id") or v.get("sku") or label),
            "start":     start,
            "end":       "",
            "label":     label or "(unnamed session)",
            "name":      "Stick & Puck",
            "bookable":  in_stock,
            "status":    "Bookable" if in_stock else "Sold out",
            "available": None if v.get("unlimited") else v.get("qtyInStock"),
            "limit":     None,
        })
        if debug:
            log(f"  [icehq] {label!r} -> start={start or '?'} qty={v.get('qtyInStock')} "
                f"unlimited={v.get('unlimited')}")

    log(f"  [icehq] {len(sessions)} session(s) listed, "
        f"{sum(s['bookable'] for s in sessions)} with spots")
    return sorted(sessions, key=lambda s: s["start"] or "9999")


# ---------------------------------------------------------------------------
# Rink registry
# ---------------------------------------------------------------------------
RINKS = [
    # "bot" is the display name each rink's Discord posts use.
    {"key": "icehouse", "name": "O'Brien Icehouse", "url": ICEHOUSE_BOOKING_URL,
     "fetch": fetch_icehouse, "emoji": "🧊", "bot": "Tim's Icehouse Bot"},
    {"key": "icehq",    "name": "IceHQ",            "url": ICEHQ_BOOKING_URL,
     "fetch": fetch_icehq,    "emoji": "🥅", "bot": "Tim's IceHQ Bot"},
]


# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------
def load_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return {}
    except Exception as exc:
        log(f"Warning: could not read {path} – {exc}")
        return {}


def save_state(state: dict) -> None:
    """Drop sessions that are in the past. Keep ones whose date we couldn't
    read, so they don't get re-announced every run."""
    today_str = date.today().isoformat()
    pruned = {sid: s for sid, s in state.items()
              if not s.get("start") or str(s["start"])[:10] >= today_str}
    STATE_FILE.write_text(json.dumps(pruned, indent=2, sort_keys=True) + "\n")
    log(f"State saved – {len(pruned)} upcoming sessions tracked")


def load_ping_state() -> dict:
    state = load_json(PING_STATE_FILE)
    if "last_everyone_ping" in state:            # v3 format: Icehouse only
        state = {"icehouse": state["last_everyone_ping"]}
    return state


def should_ping(ping_state: dict, rink: str, now: datetime) -> bool:
    raw = ping_state.get(rink)
    if not raw:
        return True
    try:
        last = datetime.fromisoformat(raw)
    except ValueError:
        return True
    elapsed = now - last
    if elapsed >= timedelta(hours=PING_COOLDOWN_HOURS):
        return True
    remaining = timedelta(hours=PING_COOLDOWN_HOURS) - elapsed
    log(f"[{rink}] @everyone on cooldown – last ping {last:%Y-%m-%d %H:%M} UTC, "
        f"{remaining.total_seconds() / 3600:.1f}h remaining")
    return False


# ---------------------------------------------------------------------------
# Discord
# ---------------------------------------------------------------------------
def post_discord(rink: dict, embeds: list[dict], ping_text: str | None = None) -> None:
    message = {"username": rink["bot"], "embeds": embeds}
    if ping_text:
        # Mentions only fire from message content, not from embeds.
        message["content"] = ping_text
        message["allowed_mentions"] = {"parse": ["everyone"]}
    else:
        message["allowed_mentions"] = {"parse": []}
    req = urllib.request.Request(
        DISCORD_WEBHOOK_URL,
        data=json.dumps(message).encode(),
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            log(f"Discord webhook: {r.status} OK")
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        log(f"Discord webhook error {e.code} {e.reason}: {body[:300]}")
        raise


def _spots(s: dict) -> str:
    avail, limit = s.get("available"), s.get("limit")
    if isinstance(avail, int) and isinstance(limit, int):
        return f"{avail}/{limit} spots left"
    if isinstance(avail, int):
        return f"{avail} spots left"
    return "spots available"


def _clip(text: str) -> str:
    return text if len(text) <= 4000 else text[:3990] + "…"


def send_new_sessions_alert(rink: dict, sessions: list[dict], ping: bool) -> None:
    total = len(sessions)
    lines = [f"🏒 **{s['label']}**  ({_spots(s)})" for s in sessions[:DISCORD_MAX_LIST]]
    if total > DISCORD_MAX_LIST:
        lines.append(f"…and **{total - DISCORD_MAX_LIST}** more. Check the booking page!")
    lines.append(f"\n[**Book now →**]({rink['url']})")

    embed = {
        "title":       f"{rink['emoji']}  {total} New Stick & Puck Session{'s' if total != 1 else ''} at {rink['name']}!",
        "description": _clip("\n".join(lines)),
        "color":       0x00A8FF,
        "footer":      {"text": f"{rink['name']}  •  Lace up before they fill!"},
        "timestamp":   datetime.now(timezone.utc).isoformat(),
    }
    ping_text = f"@everyone New Stick & Puck session(s) just opened at {rink['name']}! 🏒" if ping else None
    post_discord(rink, [embed], ping_text)


def send_schedule(rink: dict, res, heartbeat: bool) -> None:
    """One post for one rink, listing every session it has. Never pings."""
    if isinstance(res, Exception):
        body = f"⚠️ Couldn't check this rink: {res}"
    else:
        lines = []
        for s in res[:DISCORD_MAX_LIST]:
            if s["bookable"]:
                lines.append(f"🏒 **{s['label']}** – ✅ {_spots(s)}")
            else:
                extra = f" ({s['available']}/{s['limit']} spots)" if isinstance(s.get("limit"), int) else ""
                lines.append(f"🏒 **{s['label']}** – ⛔ {s['status']}{extra}")
        if not lines:
            lines.append("No Stick & Puck sessions listed right now.")
        elif len(res) > DISCORD_MAX_LIST:
            lines.append(f"…and **{len(res) - DISCORD_MAX_LIST}** more.")
        body = "\n".join(lines)
    body += f"\n\n[**Open booking page →**]({rink['url']})"

    if heartbeat and isinstance(res, Exception):
        title  = f"⚠️  {rink['name']} – daily check-in: couldn't reach the booking site"
        footer = f"{rink['name']}  •  Daily status update (checks run hourly)"
        color  = 0xFEE75C
    elif heartbeat:
        title  = f"✅  {rink['name']} – daily check-in, no new sessions"
        footer = f"{rink['name']}  •  Daily status update (checks run hourly)"
        color  = 0x57F287
    else:
        title  = f"📋  {rink['name']} – Stick & Puck schedule"
        footer = f"{rink['name']}  •  Summary requested manually"
        color  = 0x00A8FF
    post_discord(rink, [{
        "title":       title,
        "description": _clip(body),
        "color":       color,
        "footer":      {"text": footer},
        "timestamp":   datetime.now(timezone.utc).isoformat(),
    }])


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def main() -> int:
    parser = argparse.ArgumentParser(description="Stick & Puck notifier")
    parser.add_argument("--debug", action="store_true",
                        help="Log what each rink returned; no Discord, no state changes")
    parser.add_argument("--summary", action="store_true",
                        help="Post the full current schedule to Discord, then exit")
    parser.add_argument("--heartbeat", action="store_true",
                        help="Normal run, plus a no-ping status post if nothing new was found")
    parser.add_argument("--auto-heartbeat", action="store_true",
                        help="Like --heartbeat, but only on the first run after "
                             "HEARTBEAT_TIME (Melbourne) each day")
    args = parser.parse_args()

    log("=== Stick & Puck Checker (v4) ===")

    results: dict = {}
    for rink in RINKS:
        log(f"Checking {rink['name']}…")
        try:
            results[rink["key"]] = rink["fetch"](debug=args.debug)
        except Exception as exc:
            log(f"❌ {rink['name']}: {exc}")
            results[rink["key"]] = exc

    failed = [r["name"] for r in RINKS if isinstance(results[r["key"]], Exception)]
    if len(failed) == len(RINKS):
        log("❌ Every rink failed – not posting anything.")
        return 1

    if args.debug:
        return 0

    if args.summary:
        if DISCORD_WEBHOOK_URL:
            for rink in RINKS:
                send_schedule(rink, results[rink["key"]], heartbeat=False)
        return 0

    seen = load_json(STATE_FILE)
    ping_state = load_ping_state()
    now = datetime.now(timezone.utc)
    alerted: set = set()

    for rink in RINKS:
        res = results[rink["key"]]
        if isinstance(res, Exception):
            continue
        bookable = {f"{rink['key']}:{s['id']}": s for s in res if s["bookable"]}
        new_ids = [sid for sid in bookable if sid not in seen]
        new = sorted((bookable[sid] for sid in new_ids), key=lambda s: s["start"] or "9999")

        if not new:
            log(f"[{rink['key']}] no new sessions ({len(bookable)} bookable, already seen)")
        else:
            log(f"[{rink['key']}] 🎉 {len(new)} new session(s): " + "; ".join(s["label"] for s in new[:5]))
            if DISCORD_WEBHOOK_URL:
                ping = should_ping(ping_state, rink["key"], now)
                send_new_sessions_alert(rink, new, ping)
                alerted.add(rink["key"])
                if ping:   # only after Discord accepted the message
                    ping_state[rink["key"]] = now.isoformat()
                    PING_STATE_FILE.write_text(json.dumps(ping_state, indent=2, sort_keys=True) + "\n")
            else:
                log("DISCORD_WEBHOOK_URL not set – skipping alert")

        for sid, s in bookable.items():
            seen[sid] = {"start": s["start"], "label": s["label"]}

    # Daily check-in: one post per rink, skipped for a rink that just alerted
    # (the alert already shows it's running).
    local_now = now.astimezone(LOCAL_TZ)
    heartbeat_due = args.heartbeat or (
        args.auto_heartbeat
        and local_now.time() >= HEARTBEAT_TIME
        and ping_state.get("last_heartbeat_date") != local_now.date().isoformat()
    )
    if heartbeat_due and DISCORD_WEBHOOK_URL:
        for rink in RINKS:
            if rink["key"] not in alerted:
                log(f"[{rink['key']}] posting daily status update")
                send_schedule(rink, results[rink["key"]], heartbeat=True)
        ping_state["last_heartbeat_date"] = local_now.date().isoformat()
        PING_STATE_FILE.write_text(json.dumps(ping_state, indent=2, sort_keys=True) + "\n")

    save_state(seen)

    if failed:
        log(f"❌ Couldn't check: {', '.join(failed)}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

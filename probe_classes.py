#!/usr/bin/env python3
"""Temporary probe: find the PerfectGym ClientPortal2 Classes endpoint and its response shape."""
import json
import urllib.request
import urllib.error

BASE = "https://icehouse.perfectgym.com.au/ClientPortal2"
DATE = "2026-12-04"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept": "application/json, text/plain, */*",
    "Content-Type": "application/json",
    "Referer": f"{BASE}/",
    "X-Requested-With": "XMLHttpRequest",
}
BODY = {"clubId": 1, "date": DATE, "categoryId": None, "timeTableId": None,
        "trainerId": None, "zoneId": None}

ATTEMPTS = [
    ("POST", "/Classes/ClassCalendar/WeeklyClasses", BODY),
    ("POST", "/Classes/ClassCalendar/DailyClasses", BODY),
    ("POST", "/api/Classes/ClassCalendar/WeeklyClasses", BODY),
    ("POST", "/api/Classes/ClassCalendar/DailyClasses", BODY),
    ("GET",  f"/Classes/ClassCalendar/WeeklyClasses?clubId=1&date={DATE}", None),
    ("GET",  "/Classes/ClassCalendar/GetFilters?clubId=1", None),
    ("POST", "/Classes/ClassCalendar/GetFilters", {"clubId": 1}),
]

for method, path, body in ATTEMPTS:
    url = BASE + path
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers=HEADERS, method=method)
    print(f"\n##### {method} {path}")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            text = r.read().decode("utf-8", errors="replace")
            print(f"STATUS {r.status}  content-type={r.headers.get('Content-Type')}  len={len(text)}")
            try:
                print(json.dumps(json.loads(text), indent=1)[:6000])
            except ValueError:
                print(text[:800])
    except urllib.error.HTTPError as e:
        print(f"HTTP {e.code}: {e.read().decode('utf-8', errors='replace')[:400]}")
    except Exception as e:  # noqa: BLE001
        print(f"ERROR {e}")

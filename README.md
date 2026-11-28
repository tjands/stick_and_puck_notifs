# 🧊 O'Brien Icehouse – Stick & Puck Notifier

Automatically checks the [O'Brien Icehouse class schedule](https://icehouse.perfectgym.com.au/ClientPortal2/#/Classes/1/List)
for new **Stick & Puck** sessions and sends a **Discord** notification the moment they appear.

Runs on **GitHub Actions free tier** — no server needed.

---

## How it works

1. A GitHub Actions workflow runs **4× per day** (roughly 10am, 2pm, 6pm, midnight AEST)
2. It calls PerfectGym's `Classes/ClassCalendar/WeeklyClasses` endpoint for each of the next 8 weeks (plain HTTP, no browser)
3. It keeps bookable classes whose name contains `CLASS_FILTER` (default `stick`)
4. Any class ID not already in `seen_sessions.json` → Discord notification fires
5. The state file is committed back to the repo so the next run knows what's already been seen

---

## Setup (one-time, ~5 minutes)

### 1 · Create a new GitHub repository

Make it **private** (recommended) or public.
Upload all files from this folder, preserving the `.github/workflows/` path.

### 2 · Create a Discord Webhook

1. In Discord, open **Server Settings → Integrations → Webhooks**
2. Click **New Webhook**, give it a name (e.g. *Icehouse Bot*), pick a channel
3. Click **Copy Webhook URL** and keep it handy

### 3 · Add the webhook URL as a GitHub Secret

1. In your repo go to **Settings → Secrets and variables → Actions**
2. Click **New repository secret**
3. Name: `DISCORD_WEBHOOK_URL`  
   Value: the URL you copied above

### 4 · Enable Actions (if needed)

Go to the **Actions** tab in your repo — if you see a banner asking you to enable workflows, click it.

### 5 · Run it manually to test

**Actions → Icehouse – Stick & Puck Checker → Run workflow → Run workflow**

Check the logs — if sessions are found you'll see them listed. You should also get a Discord message!

---

## Troubleshooting

### Nothing is being picked up

Run the workflow manually with **debug** ticked (**Actions → Run workflow → debug**).
It lists every class name on the schedule and skips Discord and the state commit,
so you can check `CLASS_FILTER` still matches what Icehouse calls the session.

Locally: `python check_sessions.py --debug` (stdlib only, nothing to install).

### Adjusting the schedule

Edit the `cron:` lines in `.github/workflows/check_icehouse.yml`.
Times are in **UTC**. Melbourne is UTC+10 (AEST) or UTC+11 (AEDT).

```
'0  0 * * *'  →  10:00 AM AEST
'0  4 * * *'  →   2:00 PM AEST
'0  8 * * *'  →   6:00 PM AEST
'0 14 * * *'  →  12:00 AM AEST (midnight)
```

### GitHub Actions free tier

The free tier gives **2 000 minutes/month** on private repos (unlimited on public).
Each run takes well under a minute, so usage is tiny.

---

## Files

| File | Purpose |
|---|---|
| `check_sessions.py` | Main scraper + notifier |
| `seen_sessions.json` | Persisted session state (auto-updated by the workflow) |
| `.github/workflows/check_icehouse.yml` | Scheduled GitHub Actions workflow |
| `requirements.txt` | Python dependencies |

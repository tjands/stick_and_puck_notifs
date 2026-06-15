# 🧊 O'Brien Icehouse – Stick & Puck Notifier

Automatically checks the [O'Brien Icehouse booking portal](https://icehouse.perfectgym.com.au/ClientPortal2/ecommerce/38ab6b431)
for new **Stick & Puck** sessions and sends a **Discord** notification the moment they appear.

Runs on **GitHub Actions free tier** — no server needed.

---

## How it works

1. A GitHub Actions workflow runs **4× per day** (roughly 10am, 2pm, 6pm, midnight AEST)
2. It launches a headless Chromium browser, opens the booking page, and intercepts the API calls PerfectGym makes
3. It navigates 8 weeks ahead to check for newly released sessions
4. If any sessions aren't in `seen_sessions.json` yet → Discord notification fires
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

### "No sessions were found"

The page is a JavaScript SPA; sometimes the API calls aren't intercepted on the first load.
Run with debug mode to get a screenshot and raw API dump:

```bash
pip install -r requirements.txt
playwright install chromium
DISCORD_WEBHOOK_URL=your_url python check_sessions.py --debug
```

This saves `debug_week_0.png` (and subsequent weeks), plus `debug_api_dump.json`.
Open the PNG to see what the browser actually rendered.
If the page shows "Please log in", the booking page may have moved behind a login wall
— check the current URL on the Icehouse website and update `ECOMMERCE_URL` in `check_sessions.py`.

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
Each run takes roughly 4–6 minutes, so 4 runs/day × 5 min × 30 days ≈ **600 min/month** — well within limits.

---

## Files

| File | Purpose |
|---|---|
| `check_sessions.py` | Main scraper + notifier |
| `seen_sessions.json` | Persisted session state (auto-updated by the workflow) |
| `.github/workflows/check_icehouse.yml` | Scheduled GitHub Actions workflow |
| `requirements.txt` | Python dependencies |

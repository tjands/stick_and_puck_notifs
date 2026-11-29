# 🧊 Stick & Puck Notifier – O'Brien Icehouse + IceHQ

Automatically checks the [O'Brien Icehouse class schedule](https://icehouse.perfectgym.com.au/ClientPortal2/#/Classes/1/List)
and the [IceHQ Stick & Puck page](https://www.icehq.com.au/purchase-page/stick-and-puck)
for new **Stick & Puck** sessions and sends a **Discord** notification the moment they appear.

Runs on **GitHub Actions free tier** — no server needed.

---

## How it works

1. A GitHub Actions workflow runs **every hour** (at :17 past, though GitHub often starts scheduled runs late), plus a daily check-in post (~8:40am Melbourne) so you know it's still alive
2. **Icehouse:** calls PerfectGym's `Classes/ClassCalendar/WeeklyClasses` for each of the next 8 weeks and keeps bookable classes whose name contains `CLASS_FILTER` (default `stick`)
3. **IceHQ:** reads the Squarespace product as JSON (`?format=json`); each "Date and Time" option is a session, bookable while `qtyInStock > 0`
4. Any class ID not already in `seen_sessions.json` → a separate Discord post for that rink (*Tim's Icehouse Bot* / *Tim's IceHQ Bot*). The first alert for a rink pings **@everyone**; further alerts for that rink within 24 hours still post, without the ping (tracked per rink in `ping_state.json`)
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

Edit the `cron:` line in `.github/workflows/check_icehouse.yml`.
Times are in **UTC**. The default `'17 * * * *'` runs hourly at 17 minutes past.

### GitHub Actions free tier

The free tier gives **2 000 minutes/month** on private repos (unlimited on public).
Each run takes well under a minute (billed as 1 min), so hourly is about **720 min/month**, well within limits.

---

## Files

| File | Purpose |
|---|---|
| `check_sessions.py` | Main scraper + notifier |
| `seen_sessions.json` | Persisted session state (auto-updated by the workflow) |
| `ping_state.json` | When @everyone was last used, for the 24-hour cooldown (auto-created) |
| `.github/workflows/check_icehouse.yml` | Scheduled GitHub Actions workflow |
| `requirements.txt` | Python dependencies |

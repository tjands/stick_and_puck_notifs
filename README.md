# 🧊 Stick & Puck Notifier – O'Brien Icehouse + IceHQ

Automatically checks the [O'Brien Icehouse class schedule](https://icehouse.perfectgym.com.au/ClientPortal2/#/Classes/1/List)
and the [IceHQ Stick & Puck page](https://www.icehq.com.au/purchase-page/stick-and-puck)
for new **Stick & Puck** sessions and sends a **Discord** notification the moment they appear.

Runs on **GitHub Actions free tier** — no server needed.

---

## How it works

1. A GitHub Actions run acts as a **watcher**: `watch.sh` checks both rinks **every 30 minutes** for ~5.5 hours, then the run starts the next watcher itself, so checks continue around the clock. GitHub's own cron is unreliable on the free tier, so it's only a backup (every 3 hours) that restarts the chain if it breaks. This needs a **public** repo, where Actions minutes are unlimited
2. **Icehouse:** calls PerfectGym's `Classes/ClassCalendar/WeeklyClasses` for each of the next 8 weeks and keeps bookable classes whose name contains `CLASS_FILTER` (default `stick`)
3. **IceHQ:** reads the Squarespace product as JSON (`?format=json`); each "Date and Time" option is a session, bookable while `qtyInStock > 0`
4. Any class ID not already in `seen_sessions.json` → a separate Discord post for that rink (*Tim's Icehouse Bot* / *Tim's IceHQ Bot*). The first alert for a rink pings **@everyone**; further alerts for that rink within 24 hours still post, without the ping (tracked per rink in `ping_state.json`)
5. State is committed back to the repo after each check, so later checks know what's already been seen
6. Once a day (first check after 8:30am Melbourne) each rink posts a no-ping check-in so you know the bot is alive

---

## Setup (one-time, ~5 minutes)

### 1 · Create a new GitHub repository

Make it **public**: the watcher runs around the clock, which only fits in the free tier because public repos get unlimited Actions minutes. (The Discord webhook stays private as a repository secret.)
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

**Actions → Stick & Puck Checker → Run workflow → Run workflow** (this starts the first watcher)

Check the logs — if sessions are found you'll see them listed. You should also get a Discord message!

---

## Troubleshooting

### Nothing is being picked up

Run the workflow manually with **debug** ticked (**Actions → Run workflow → debug**).
It lists every class name on the schedule and skips Discord and the state commit,
so you can check `CLASS_FILTER` still matches what Icehouse calls the session.

Locally: `python check_sessions.py --debug` (stdlib only, nothing to install).

### Adjusting how often it checks

`INTERVAL_SECONDS` (default 1800, i.e. every 30 minutes) and `WATCH_MINUTES` (default 330) at the top of `watch.sh`.
Code changes merged to `main` are picked up by the running watcher at its next state push,
or by the next watcher at the latest (~5.5 hours).

### Stopping it

**Actions → Stick & Puck Checker → ⋯ → Disable workflow.** Cancel the in-progress run too if you want it to stop immediately.

### Is it still running?

The **Actions** tab should always show one run in progress. If the chain ever breaks, the backup cron
restarts it within about 3 hours, or you can start one with **Run workflow**.

---

## Files

| File | Purpose |
|---|---|
| `check_sessions.py` | Main scraper + notifier |
| `seen_sessions.json` | Persisted session state (auto-updated by the workflow) |
| `ping_state.json` | When @everyone was last used per rink (24-hour cooldown) and the last daily check-in date |
| `watch.sh` | Watcher loop: check every 30 minutes, commit state |
| `.github/workflows/check_icehouse.yml` | Runs the watcher and chains the next one |
| `requirements.txt` | Python dependencies |

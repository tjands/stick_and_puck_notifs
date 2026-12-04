#!/usr/bin/env bash
# Run the checker every INTERVAL_SECONDS for WATCH_MINUTES, committing state
# after each pass. The workflow then starts the next watcher, so checks keep
# going around the clock without relying on GitHub's cron scheduler.
set -u

WATCH_MINUTES="${WATCH_MINUTES:-330}"     # GitHub kills jobs at 6h; leave headroom
INTERVAL_SECONDS="${INTERVAL_SECONDS:-1800}"   # 30 minutes

git config user.name  "github-actions[bot]"
git config user.email "github-actions[bot]@users.noreply.github.com"

commit_state() {
  git add seen_sessions.json ping_state.json 2>/dev/null || git add seen_sessions.json
  if git diff --staged --quiet; then
    return
  fi
  git commit -q -m "chore: update session state [skip ci]"
  # Pick up anything pushed to main meanwhile (e.g. a code change), then push.
  for attempt in 1 2 3; do
    if git pull -q --rebase origin main && git push -q origin HEAD:main; then
      echo "State committed and pushed"
      return
    fi
    echo "Push attempt $attempt failed; retrying in 10s"
    sleep 10
  done
  echo "::warning::Could not push state; will retry after the next check"
}

end=$((SECONDS + WATCH_MINUTES * 60))
pass=0
while [ "$SECONDS" -lt "$end" ]; do
  pass=$((pass + 1))
  echo "::group::Check #$pass ($(TZ=Australia/Melbourne date '+%a %d %b %H:%M %Z'))"
  python check_sessions.py --auto-heartbeat || echo "::warning::Check #$pass exited with $?"
  commit_state
  echo "::endgroup::"

  remaining=$((end - SECONDS))
  [ "$remaining" -le 0 ] && break
  sleep $(( remaining < INTERVAL_SECONDS ? remaining : INTERVAL_SECONDS ))
done

echo "Watched for $((SECONDS / 60)) minutes ($pass checks)"

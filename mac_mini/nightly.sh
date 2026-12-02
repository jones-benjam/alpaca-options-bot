#!/bin/zsh
# The Mac mini's daily job. Safe to run by hand, and safe to run twice.
#
#   1. Fetch the latest code and Midas's records from GitHub. GitHub's own daily
#      job writes those (STRATEGY_LOG.md, memory/*.csv, REVIEW.md, docs/); this
#      Mac never commits them, so the two can never conflict.
#   2. Save the day's market archive if the desk run missed it.
#   3. Have Dionysus write his diary, picks and notes.
#   4. Load all of it into his database (memory/dionysus.db), back it up, and
#      send his latest outputs to the Fly app's inbox.
#   5. Commit only this Mac's own files: memory/log/ (the audit trail), archive/ and data/earnings.json.
set -e
cd "$(dirname "$0")/.."
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
echo "=== $(date '+%Y-%m-%d %H:%M:%S') nightly run ==="

# Never save a file that still holds git conflict markers (it happened on Nov 24).
no_conflicts() {
  if git diff --cached -U0 | grep -qE '^\+(<<<<<<<|=======|>>>>>>>)'; then
    echo "Refusing to save: conflict markers found. Resetting to GitHub's copy; the next run redoes this."
    git reset -q --hard origin/main
    exit 1
  fi
}
# Put aside this Mac's own leftover edits (they are all rebuilt by the scripts),
# instead of git's --autostash, which leaves conflict markers in place without failing.
set_aside() {
  if ! git diff --quiet || ! git diff --cached --quiet; then
    git stash push -q -m "mac mini leftovers $(date '+%Y-%m-%d %H:%M')" && echo "Put aside local leftovers (git stash list)."
  fi
}

set_aside
git pull --rebase -q origin main

if [ -f .env ]; then
  python3 archive.py --late || echo "market archive failed; carrying on"   # only if the desk run missed the day
  python3 events.py weekly  || echo "earnings dates not refreshed; carrying on"   # Alpha Vantage, once a week
fi

if python3 trader.py check; then
  # A failure here must not stop the memory load, backup and inbox push below.
  python3 trader.py nightly || echo "His nightly writing failed (see above); carrying on with the rest."
else
  echo "The model is not ready, so the trader wrote nothing today."
fi

python3 dionysus_memory.py ingest || echo "memory load failed; carrying on"
python3 dionysus_memory.py export || echo "memory export failed; carrying on"
python3 dionysus_memory.py backup || echo "memory backup failed; carrying on"
python3 dionysus_memory.py push desk heartbeat memory || echo "could not reach the inbox; the desk run retries"

git add memory/log archive data/earnings.json 2>/dev/null || git add memory/log archive
if git diff --cached --quiet; then
  echo "Nothing new to save."
  exit 0
fi
no_conflicts
git commit -q -m "Dionysus: memory log, $(date +%Y-%m-%d)"
if ! git pull --rebase -q origin main; then
  # Should not happen now that each side writes its own files. If it does,
  # drop this run's copy: the database still has everything, and the next
  # run's export rewrites the log.
  git rebase --abort 2>/dev/null || true
  git reset -q --hard origin/main
  echo "GitHub updated the same lines first. Will redo on the next run."
  exit 0
fi
git push -q origin main
echo "Saved to GitHub."

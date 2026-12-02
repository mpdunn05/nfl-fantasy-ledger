#!/bin/bash
# Pull the latest nflverse stats for the current NFL season and load them into MySQL.
# Then refresh every imported team from its platform.
# Run by cron each morning; output goes to ~/update_stats.log.
cd /var/www/html/cse30246/ndcommunity/data/new_seasons || exit 1
set -a; . ../../.env; set +a
SEASON=$(( 10#$(date +%m) >= 8 ? $(date +%Y) : $(date +%Y) - 1 ))
echo "=== $(date) season $SEASON ==="
~/nflenv/bin/python ../export_nfl.py "$SEASON" &&
~/nflenv/bin/python ../load_nfl.py &&
~/nflenv/bin/python ../load_expected.py
echo "=== stats finished $(date), exit $? ==="
# Then refresh every imported team (scores, records, weekly chart), even if the stats step failed
~/nd-venv/bin/python3 ../refresh_teams.py
echo "=== teams finished $(date), exit $? ==="

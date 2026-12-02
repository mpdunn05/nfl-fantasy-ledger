"""
Download nflverse data as CSVs into the current folder (needs Python 3.10+ with nflreadpy).

    python export_nfl.py              every season from 2006 through the current one
    python export_nfl.py 2025 2026    only those seasons (player/team/ID lists are always complete)

To add new seasons without overwriting the full CSVs, run it from a new folder, e.g.
    mkdir new_seasons && cd new_seasons && python ../export_nfl.py 2025 2026
then run ../load_nfl.py (and ../load_playerids.py) from that same folder.
"""
import datetime
import sys

import nflreadpy as nfl

today = datetime.date.today()
current = today.year if today.month >= 8 else today.year - 1     # NFL season that started last September
seasons = [int(s) for s in sys.argv[1:]] or list(range(2006, current + 1))
print("Seasons:", seasons)

nfl.load_teams().write_csv("teams.csv")
nfl.load_schedules(seasons).write_csv("games.csv")
nfl.load_players().write_csv("players.csv")
nfl.load_rosters(seasons).write_csv("rosters.csv")
nfl.load_player_stats(seasons, summary_level="reg").write_csv("player_season_stats.csv")
nfl.load_player_stats(seasons).write_csv("player_week_stats.csv")
nfl.load_ff_playerids().write_csv("ff_playerids.csv")   # ESPN/Yahoo/Sleeper -> gsis_id map
try:
    # expected fantasy points come from a separate project and can lag behind for new seasons
    nfl.load_ff_opportunity(seasons).write_csv("ff_opportunity.csv")
except Exception as e:
    print("ff_opportunity not available for", seasons, "-", e)
print("done")

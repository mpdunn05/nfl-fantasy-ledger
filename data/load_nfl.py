"""
Load nflverse CSVs into the team database (awrobel).

Fills the tables nfl_players and player_week_stats (created by schema.sql)
from players.csv and player_week_stats.csv (made by export_nfl.py).

Run from the data folder, with the nflenv environment active:
    pip install pymysql              (first time only)
    python load_nfl.py --dry-run     (reads the CSVs, prints counts, touches nothing)
    python load_nfl.py               (loads into MySQL)

Re-running is safe: rows that already exist are updated in place (picks up stat
corrections and final scores), new rows are added.
"""
import csv
import getpass
import os
import sys

DB_NAME = "awrobel"
DB_USER = "awrobel"
DB_HOST = "localhost"

csv.field_size_limit(10_000_000)
MISSING = {"", "NA", "NaN", "nan", "None", "null"}


def val(x, maxlen=None):
    if x is None:
        return None
    x = x.strip()
    if x in MISSING:
        return None
    return x[:maxlen] if maxlen else x


def num(x, cast=int):
    x = val(x)
    if x is None:
        return None
    try:
        return cast(float(x))
    except ValueError:
        return None


def read(name):
    with open(name, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def build_rows():
    print("Reading CSVs...")
    players_csv = read("players.csv")
    weekly_csv = read("player_week_stats.csv")

    # ---- nfl_players: full list, plus anyone who only shows up in weekly stats
    players = {}
    for p in players_csv:
        pid = val(p["gsis_id"])
        if not pid:
            continue
        players[pid] = (pid, val(p["display_name"], 100) or pid, val(p["position"], 5),
                        val(p["latest_team"], 5), num(p["last_season"]))
    for w in weekly_csv:
        pid = val(w["player_id"])
        if pid and pid not in players:
            players[pid] = (pid, val(w.get("player_display_name"), 100) or pid,
                            val(w.get("position"), 5),
                            val(w.get("team") or w.get("recent_team"), 5), None)

    # ---- player_week_stats: each player's fantasy points every game (plus kicking, which
    # nflverse doesn't score, so the site scores kickers from field goals and extra points)
    weekly = []
    for w in weekly_csv:
        pid = val(w["player_id"])
        stype = val(w.get("season_type"))
        if not pid or stype not in ("REG", "POST") or num(w.get("week")) is None:
            continue
        weekly.append((
            pid, num(w["season"]), num(w["week"]), stype,
            val(w.get("team") or w.get("recent_team"), 5),
            num(w.get("fg_made")), num(w.get("pat_made")),
            num(w.get("fantasy_points"), float), num(w.get("fantasy_points_ppr"), float),
        ))

    return {
        "nfl_players": (["player_id", "full_name", "position", "latest_team", "last_season"],
                        list(players.values())),
        "player_week_stats": (["player_id", "season", "week", "season_type", "team",
                               "fg_made", "pat_made", "fantasy_points", "fantasy_points_ppr"], weekly),
    }


ORDER = ["nfl_players", "player_week_stats"]   # players first: stats point at them


def main():
    data = build_rows()
    print("\nRows ready to load:")
    for t in ORDER:
        print(f"  {t:<18} {len(data[t][1]):>8,}")

    if "--dry-run" in sys.argv:
        print("\nDry run only: nothing was written to MySQL.")
        return

    import pymysql
    conn = pymysql.connect(host=DB_HOST, user=DB_USER,
                           password=os.environ.get("DB_PASSWORD") or getpass.getpass("\nMySQL password: "),
                           database=DB_NAME, charset="utf8mb4", autocommit=False)
    cur = conn.cursor()

    print("Inserting...")
    for t in ORDER:
        cols, rows = data[t]
        # "Upsert": insert new rows; a row whose key already exists gets its columns updated.
        # For nfl_players the finished SQL looks like:
        #   INSERT INTO nfl_players (player_id, full_name, ...) VALUES (%s, %s, ...)
        #   ON DUPLICATE KEY UPDATE player_id=VALUES(player_id), full_name=VALUES(full_name), ...
        sql = "INSERT INTO {} ({}) VALUES ({}) ON DUPLICATE KEY UPDATE {}".format(
            t, ", ".join(cols), ", ".join(["%s"] * len(cols)),
            ", ".join("{0}=VALUES({0})".format(c) for c in cols))
        for i in range(0, len(rows), 1000):         # 1,000 rows at a time
            cur.executemany(sql, rows[i:i + 1000])
        conn.commit()
        print(f"  {t}: done")

    print("\nRows now in each table:")
    total = 0
    for t in ORDER:
        cur.execute(f"SELECT COUNT(*) FROM {t}")
        n = cur.fetchone()[0]
        total += n
        print(f"  {t:<18} {n:>8,}")
    print(f"  {'TOTAL':<18} {total:>8,}")
    cur.close()
    conn.close()


if __name__ == "__main__":
    main()

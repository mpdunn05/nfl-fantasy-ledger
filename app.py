#!/var/www/html/cse30246/nfl_fantasy_ledger/.venv/bin/python3

import datetime
import math
import os
import secrets
from functools import wraps
from flask import Flask, render_template, request, redirect, url_for, flash, session
from werkzeug.security import generate_password_hash, check_password_hash
import pymysql
import pymysql.cursors

import espn
import sleeper
import weekly
import yahoo


# Load KEY=VALUE pairs from .env (next to this file) into os.environ.
# Secrets live in .env, which is gitignored -- see .env.example.
def load_env(path=os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")):
    if not os.path.exists(path):
        return
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))

load_env()

app = Flask(__name__)
app.secret_key = os.environ["SECRET_KEY"]   # needed for flash() messages


@app.context_processor
def season_context():
    return {"current_season": espn.current_season()}


@app.template_filter("ago")
def ago(when):
    """UTC datetime -> '5 minutes ago', '3 hours ago', 'yesterday', '4 days ago'."""
    secs = (datetime.datetime.utcnow() - when).total_seconds()
    if secs < 90:
        return "just now"
    for size, unit in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if secs >= size:
            n = int(secs // size)
            return "yesterday" if unit == "day" and n == 1 else "{} {}{} ago".format(n, unit, "" if n == 1 else "s")


@app.template_filter("ordinal")
def ordinal(n):
    """1 -> '1st', 2 -> '2nd', 11 -> '11th', 23 -> '23rd'."""
    n = int(n)
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return "{}{}".format(n, suffix)

# Seasons offered in dropdowns: 2006 through the current NFL season (the one that started last September)
SEASONS = list(range(espn.current_season(), 2006, -1))
POSITIONS = ["QB", "RB", "WR", "TE", "K"]
FORMATS = ["standard", "half_ppr", "ppr"]

# ---------------------------------------------------------------- database helpers
# Every query in this file uses %s placeholders for values (pymysql fills them in safely),
# never string formatting with user input, so SQL injection isn't possible.
def get_conn():
    """Open a new connection to the MySQL database. Rows come back as dicts: row["column_name"]."""
    return pymysql.connect(
        host=os.environ.get("DB_HOST", "localhost"),
        user=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
        database=os.environ["DB_NAME"],
        cursorclass=pymysql.cursors.DictCursor,
        autocommit=False)

def query(sql, args=()):
    """Run a SELECT and return its rows as a list of dicts."""
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, args)
            # pymysql returns an empty tuple (not a list) when there are no rows; always hand back a list
            return list(cur.fetchall())
    finally:
        conn.close()

def modify(sql, args=()):
    """Run one INSERT, UPDATE or DELETE and save it. Returns the new row's id after an INSERT."""
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, args)
            new_id = cur.lastrowid
        conn.commit()
        return new_id
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def newest_stats_season():
    """The most recent season we have NFL stats for (e.g. 2026)."""
    return query("SELECT MAX(season) AS newest FROM player_week_stats")[0]["newest"]


# ---------------------------------------------------------------- existing pages
TABLES = [
    ("player_week_stats",    "Weekly fantasy stats per player"),
    ("player_week_expected", "Expected fantasy points per player-week"),
    ("nfl_players",          "Every NFL player"),
    ("nfl_games",            "Game results and schedules"),
    ("nfl_teams",            "NFL teams"),
    ("users",                "App users"),
    ("fantasy_teams",        "Fantasy teams created in the app"),
    ("roster_entries",       "Players on fantasy rosters"),
]

# Main Page
@app.route("/cse30246/nfl_fantasy_ledger")
def index():
    """Home page: how many rows are in each table."""
    counts = []
    for name, desc in TABLES:          # table names come from the TABLES list above, not from users
        try:
            n = query("SELECT COUNT(*) AS n FROM " + name)[0]["n"]
        except pymysql.err.ProgrammingError:   # table doesn't exist yet
            continue
        counts.append({"name": name, "desc": desc, "n": n})
    total = sum(c["n"] for c in counts)
    return render_template("home.html", counts=counts, total=total)


# Project Pages
@app.route("/cse30246/nfl_fantasy_ledger/project")
def project():
    return render_template("project.html")


@app.route("/cse30246/nfl_fantasy_ledger/devplan")
def devplan():
    return render_template("devplan.html")


@app.route("/cse30246/nfl_fantasy_ledger/demo")
def demo():
    return render_template("demo.html")



# ---------------------------------------------------------------- accounts
def current_user_id():
    return session.get("user_id")


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not current_user_id():
            flash("Please sign in first.", "error")
            return redirect(url_for("login", next=request.path))
        return view(*args, **kwargs)
    return wrapped


def owns_team(team_id):
    """True if the signed-in user owns this team (checked in SQL every time)."""
    return bool(query("""
        SELECT team_id
        FROM fantasy_teams
        WHERE team_id = %s AND user_id = %s""", (team_id, current_user_id())))


@app.route("/cse30246/nfl_fantasy_ledger/signup", methods=["GET", "POST"])
def signup():
    if request.method == "POST":
        f = request.form
        username = f.get("username", "").strip()
        email = f.get("email", "").strip()
        password = f.get("password", "")
        if not (username and email and password):
            flash("Username, email and password are required.", "error")
        elif len(password) < 6:
            flash("Password must be at least 6 characters.", "error")
        elif password != f.get("confirm", ""):
            flash("Passwords do not match.", "error")
        else:
            try:
                user_id = modify("""
                    INSERT INTO users (username, email, password_hash)
                    VALUES (%s, %s, %s)""", (username, email, generate_password_hash(password)))
            except pymysql.err.IntegrityError:
                flash("That username or email is already taken.", "error")
            else:
                session["user_id"], session["username"] = user_id, username
                flash("Welcome, {}! Your account is ready.".format(username), "ok")
                return redirect(url_for("account"))
    return render_template("signup.html")


@app.route("/cse30246/nfl_fantasy_ledger/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        rows = query("""
            SELECT user_id, username, password_hash
            FROM users
            WHERE username = %s""", (username,))
        if rows and check_password_hash(rows[0]["password_hash"], request.form.get("password", "")):
            session["user_id"], session["username"] = rows[0]["user_id"], rows[0]["username"]
            flash("Signed in as {}.".format(rows[0]["username"]), "ok")
            nxt = request.args.get("next", "")
            return redirect(nxt if nxt.startswith("/cse30246/") else url_for("account"))
        flash("Wrong username or password.", "error")
    return render_template("login.html")


@app.route("/cse30246/nfl_fantasy_ledger/logout", methods=["POST"])
def logout():
    session.clear()
    flash("Signed out.", "ok")
    return redirect(url_for("index"))


@app.route("/cse30246/nfl_fantasy_ledger/account")
@login_required
def account():
    me = query("""
        SELECT username, email, created_at
        FROM users
        WHERE user_id = %s""", (current_user_id(),))
    if not me:                       # account was deleted out from under the session
        session.clear()
        return redirect(url_for("login"))

    # The user's teams, newest first, with how many players are on each.
    # LEFT JOIN keeps teams that have no players yet (they get a count of 0).
    rows = query("""
        SELECT teams.team_id, teams.team_name, teams.league_name, teams.season, teams.scoring_format,
               COUNT(roster.roster_entry_id) AS num_players
        FROM fantasy_teams AS teams
        LEFT JOIN roster_entries AS roster ON roster.team_id = teams.team_id
        WHERE teams.user_id = %s
        GROUP BY teams.team_id
        ORDER BY teams.created_at DESC""", (current_user_id(),))
    return render_template("account.html", me=me[0], rows=rows,
                           seasons=SEASONS, formats=FORMATS)


# ---------------------------------------------------------------- SEARCH (players)
@app.route("/cse30246/nfl_fantasy_ledger/players")
def players():
    q = request.args.get("q", "").strip()
    position = request.args.get("position", "")
    season = request.args.get("season", "")
    if not season.isdigit():                     # default: newest season that has stats loaded
        season = str(newest_stats_season() or SEASONS[0])

    # Season totals for every player whose name contains the search text, best PPR scorers first.
    # A player traded mid-season played for two teams, so their teams are joined like "NYJ/DAL".
    # Leaving the position blank matches every position.
    rows = query("""
        SELECT players.player_id, players.full_name, players.position,
               GROUP_CONCAT(DISTINCT stats.team SEPARATOR '/') AS team,
               COUNT(stats.week)                       AS games,
               ROUND(SUM(stats.fantasy_points), 1)     AS std_pts,
               ROUND(SUM(stats.fantasy_points_ppr), 1) AS ppr_pts,
               ROUND(AVG(stats.fantasy_points_ppr), 1) AS ppr_per_game
        FROM nfl_players AS players
        JOIN player_week_stats AS stats ON stats.player_id = players.player_id
        WHERE stats.season = %(season)s
          AND stats.season_type = 'REG'                -- regular season only
          AND players.full_name LIKE %(name)s
          AND (%(position)s = '' OR players.position = %(position)s)
        GROUP BY players.player_id
        ORDER BY ppr_pts DESC
        LIMIT 100""",
        {"season": int(season), "name": "%" + q + "%",
         "position": position if position in POSITIONS else ""})
    return render_template("players.html", rows=rows, q=q, position=position,
                           season=int(season), seasons=SEASONS, positions=POSITIONS)


# ---------------------------------------------------------------- fantasy teams list
@app.route("/cse30246/nfl_fantasy_ledger/teams")
def teams():
    # Every team on the site with its owner and player count, newest first
    rows = query("""
        SELECT teams.team_id, teams.user_id, teams.team_name, teams.league_name, teams.season,
               teams.scoring_format, users.username,
               COUNT(roster.roster_entry_id) AS num_players
        FROM fantasy_teams AS teams
        JOIN users ON users.user_id = teams.user_id
        LEFT JOIN roster_entries AS roster ON roster.team_id = teams.team_id
        GROUP BY teams.team_id
        ORDER BY teams.created_at DESC""")
    return render_template("teams.html", rows=rows)


# ---------------------------------------------------------------- INSERT (create team)
@app.route("/cse30246/nfl_fantasy_ledger/teams/create", methods=["POST"])
@login_required
def create_team():
    f = request.form
    team_name = f.get("team_name", "").strip()
    if not team_name:
        flash("Team name is required.", "error")
        return redirect(url_for("account"))
    try:
        team_id = modify("""
            INSERT INTO fantasy_teams (user_id, season, team_name, league_name, scoring_format)
            VALUES (%s, %s, %s, %s, %s)""",
            (current_user_id(), int(f.get("season", 2024)), team_name,
             f.get("league_name", "").strip() or None,
             f.get("scoring_format") if f.get("scoring_format") in FORMATS else "ppr"))
    except pymysql.err.IntegrityError:
        flash("You already have a team called '{}' that season.".format(team_name), "error")
        return redirect(url_for("account"))
    flash("Created team '{}'.".format(team_name), "ok")
    return redirect(url_for("team_detail", team_id=team_id))


# ---------------------------------------------------------------- end-of-season ranks
def season_ranks(season, scoring_format):
    """
    End-of-regular-season finish for every QB/RB/WR/TE/K in a season, in the team's scoring format.
    Returns {player_id: {"pts", "pos_rank", "overall_rank", "position"}}.
    pos_rank:     rank among players at the same position (WR3 = 3rd-best WR)
    overall_rank: rank among all QB/RB/WR/TE (kickers excluded, as fantasy sites usually do)
    nflverse doesn't score kicking, so kickers are ranked by 3 x FG made + 1 x PAT made.
    """
    rows = query("""
        WITH
        -- Step 1: each player's total points for the regular season
        totals AS (
            SELECT stats.player_id,
                   players.position,
                   SUM(CASE
                         WHEN players.position = 'K'    THEN 3 * COALESCE(stats.fg_made, 0)
                                                             + COALESCE(stats.pat_made, 0)
                         WHEN %(format)s = 'ppr'        THEN stats.fantasy_points_ppr
                         WHEN %(format)s = 'half_ppr'   THEN (stats.fantasy_points + stats.fantasy_points_ppr) / 2
                         ELSE stats.fantasy_points       -- standard scoring
                       END) AS pts
            FROM player_week_stats AS stats
            JOIN nfl_players AS players ON players.player_id = stats.player_id
            WHERE stats.season = %(season)s
              AND stats.season_type = 'REG'
              AND players.position IN ('QB', 'RB', 'WR', 'TE', 'K')
            GROUP BY stats.player_id, players.position
        ),

        -- Step 2: rank players within their position (WR3 = 3rd-most points among WRs)
        position_ranks AS (
            SELECT player_id, position, pts,
                   RANK() OVER (PARTITION BY position ORDER BY pts DESC) AS pos_rank
            FROM totals
        ),

        -- Step 3: rank all non-kickers together (overall rank)
        overall_ranks AS (
            SELECT player_id,
                   RANK() OVER (ORDER BY pts DESC) AS overall_rank
            FROM totals
            WHERE position <> 'K'
        )

        -- Put both ranks side by side (kickers have no overall rank, so LEFT JOIN keeps them)
        SELECT position_ranks.player_id, position_ranks.position,
               ROUND(position_ranks.pts, 1) AS pts,
               position_ranks.pos_rank,
               overall_ranks.overall_rank
        FROM position_ranks
        LEFT JOIN overall_ranks ON overall_ranks.player_id = position_ranks.player_id""",
        {"format": scoring_format, "season": season})
    return {r["player_id"]: r for r in rows}


# How a pick is graded: compare where the player was taken at their position (5th RB drafted)
# with where they finished at that position (RB2). The score is a log ratio so moving up 5 spots
# counts for more near the top (RB8 -> RB3) than deep in the draft (RB40 -> RB35).
# SMOOTHING keeps tiny differences among the very top picks (QB1 -> QB2) from looking dramatic.
GRADE_SMOOTHING = 3
GRADES = [  # (minimum score, css class, label)
    (0.8,  "g2", "Steal"),
    (0.25, "g1", "Good value"),
    (-0.25, "n", "Fair"),
    (-0.8, "r1", "Bad value"),
]
BUST = ("r2", "Bust")


def draft_grade(pos_draft_rank, finish, season_has_stats):
    """Grade one pick. Returns {"cls", "label", "diff"} or None when it can't be graded."""
    if not pos_draft_rank or not season_has_stats:
        return None
    if not finish:                                   # drafted but never played that season
        return {"cls": BUST[0], "label": "Bust (no stats)", "diff": None, "score": NO_STATS_SCORE}
    s = GRADE_SMOOTHING
    score = math.log((pos_draft_rank + s) / (finish["pos_rank"] + s))
    diff = pos_draft_rank - finish["pos_rank"]
    for minimum, cls, label in GRADES:
        if score >= minimum:
            return {"cls": cls, "label": label, "diff": diff, "score": score}
    return {"cls": BUST[0], "label": BUST[1], "diff": diff, "score": score}


# Whole-draft letter grade = weighted average of the pick scores above. Early picks count more
# (weight 1/sqrt(round): round 1 = 1.0, round 4 = 0.5, round 16 = 0.25).
# Calibrated by simulating 12-team snake drafts for 2021-2024 (draft order from the previous
# season, finishes from the actual season): a typical team averages about -0.45 with a spread
# of 0.24, because players usually finish a bit worse than where they're drafted (injuries,
# regression). So an average draft lands around B-/C+ and only the top ~10% get an A.
NO_STATS_SCORE = -1.2
MIN_GRADED_PICKS = 5
DRAFT_SCORE_MEAN, DRAFT_SCORE_SD = -0.45, 0.24
LETTERS = [  # (minimum weighted score, letter)
    (0.00, "A+"), (-0.15, "A"), (-0.23, "A-"),
    (-0.31, "B+"), (-0.38, "B"), (-0.45, "B-"),
    (-0.53, "C+"), (-0.62, "C"), (-0.70, "C-"),
    (-0.82, "D"),
]
LETTER_COLORS = {"A": "g2", "B": "g1", "C": "n", "D": "r1", "F": "r2"}


def team_draft_grade(draft):
    """Letter grade + summary for a team's whole draft, or None if too few picks can be graded."""
    graded = [d for d in draft if d.get("grade")]
    if len(graded) < MIN_GRADED_PICKS:
        return None
    num = den = 0.0
    for d in graded:
        w = 1 / math.sqrt(d["draft_round"] or 1)
        num += w * d["grade"]["score"]
        den += w
    score = num / den
    letter = next((l for minimum, l in LETTERS if score >= minimum), "F")
    # share of typical drafts this one beats (normal approximation of the simulation above)
    z = (score - DRAFT_SCORE_MEAN) / DRAFT_SCORE_SD
    beats = int(round(50 * (1 + math.erf(z / math.sqrt(2)))))
    by_score = sorted(graded, key=lambda d: d["grade"]["score"])
    return {
        "letter": letter,
        "cls": LETTER_COLORS[letter[0]],
        "score": score,
        "beats": max(1, min(99, beats)),
        "graded": len(graded),
        "steals": sum(1 for d in graded if d["grade"]["cls"] == "g2"),
        "busts": sum(1 for d in graded if d["grade"]["cls"] == "r2"),
        "best": by_score[-1],
        "worst": by_score[0],
    }


# ---------------------------------------------------------------- roster sorting
# Lineup order for the default "position" sort; anything else (FB, D/ST, ...) goes last
POSITION_ORDER = {"QB": 0, "RB": 1, "WR": 2, "TE": 3, "K": 4}
# Direction used the first time a column is clicked: big numbers first for stats, A-Z for text
SORT_DEFAULT_DIR = {"position": "asc", "name": "asc", "team": "asc",
                    "finish": "asc", "games": "desc", "points": "desc"}


def sort_roster(roster, sort, direction):
    """Sort roster rows in place. Returns the (sort, direction) actually used."""
    sort = sort if sort in SORT_DEFAULT_DIR else "position"
    direction = direction if direction in ("asc", "desc") else SORT_DEFAULT_DIR[sort]
    desc = direction == "desc"

    def pts(r):
        return float(r["pts"]) if r["pts"] is not None else None

    def pos(r):
        return POSITION_ORDER.get(r["position"], len(POSITION_ORDER))

    def by_points_then_name(r):          # tie-breaker: most points first, then A-Z
        return (-(pts(r) or 0), r["full_name"].lower())

    # (value to sort on, is the value missing?) for each column
    columns = {
        "position": lambda r: (pos(r), False),
        "name":     lambda r: (r["full_name"].lower(), False),
        "team":     lambda r: (r["season_team"] or "", not r["season_team"]),
        "finish":   lambda r: ((r["finish"]["pos_rank"], pos(r)) if r.get("finish") else 0, not r.get("finish")),
        "games":    lambda r: (r["games"] or 0, False),
        "points":   lambda r: (pts(r) or 0, pts(r) is None),
    }
    value = columns[sort]

    # Rows missing the value (no stats, didn't play) always go to the bottom, in either direction
    has = [r for r in roster if not value(r)[1]]
    blank = [r for r in roster if value(r)[1]]
    # Ties: most points first, then A-Z. Python's sort is stable, so sort by the tie-breaker first.
    has.sort(key=by_points_then_name)
    has.sort(key=lambda r: value(r)[0], reverse=desc)
    blank.sort(key=by_points_then_name)
    roster[:] = has + blank
    return sort, direction


# ---------------------------------------------------------------- weekly scores (team page chart)
# Both queries below start from the same step: every team's score in every finished
# regular-season week of one league (rows in league_week_scores, saved when a team is imported).
LEAGUE_SCORES = """
    scores AS (
        SELECT week,
               external_team_id AS team,
               team_name,
               points,
               opponent_team_id AS opponent,     -- NULL on a bye week
               best_points                       -- best possible lineup that week
        FROM league_week_scores
        WHERE platform = %(platform)s
          AND external_league_id = %(league)s
          AND season = %(season)s
    )"""

# One row per week for one team: its score, its opponent, the league median/low/high,
# where it ranked that week and its all-play record that week.
WEEKLY_SQL = """
    WITH
    -- Step 1: every team's score each week (see LEAGUE_SCORES)
    """ + LEAGUE_SCORES + """,

    -- Step 2: rank the scores within each week
    ranked AS (
        SELECT scores.*,
               RANK()       OVER (PARTITION BY week ORDER BY points DESC) AS week_rank,     -- 1 = top score
               ROW_NUMBER() OVER (PARTITION BY week ORDER BY points)      AS low_to_high,   -- 1 = low score
               COUNT(*)     OVER (PARTITION BY week)                      AS teams_that_week
        FROM scores
    ),

    -- Step 3: the league's low, high and median score each week.
    -- MySQL has no MEDIAN(), so we average the middle score (or the middle two with an even
    -- number of teams): with 12 teams that's the 6th and 7th lowest.
    league AS (
        SELECT week,
               MIN(points) AS low,
               MAX(points) AS high,
               AVG(CASE WHEN low_to_high IN (FLOOR((teams_that_week + 1) / 2),
                                             CEIL((teams_that_week + 1) / 2))
                        THEN points END) AS median,
               MAX(teams_that_week) AS teams
        FROM ranked
        GROUP BY week
    ),

    -- Step 4: all-play record, i.e. this team against every other team each week.
    -- (In MySQL a comparison like a < b is 1 when true and 0 when false, so SUM counts them.)
    all_play AS (
        SELECT mine.week,
               SUM(other.points < mine.points) AS wins,
               SUM(other.points > mine.points) AS losses,
               SUM(other.points = mine.points) AS ties
        FROM scores AS mine
        JOIN scores AS other ON other.week = mine.week AND other.team <> mine.team
        WHERE mine.team = %(team)s
        GROUP BY mine.week
    )

    -- Put it together for this team
    SELECT me.week, me.points, me.best_points, me.week_rank,
           opp.points    AS opp_points,
           opp.team_name AS opp_name,
           league.median, league.low, league.high, league.teams,
           all_play.wins, all_play.losses, all_play.ties
    FROM ranked AS me
    JOIN league   ON league.week = me.week
    JOIN all_play ON all_play.week = me.week
    LEFT JOIN scores AS opp ON opp.week = me.week AND opp.team = me.opponent   -- LEFT: bye weeks have none
    WHERE me.team = %(team)s
    ORDER BY me.week"""

# Season totals for one team, ranked against the rest of its league:
#   luck   = actual wins - expected wins. Expected wins come from the all-play record: a team that
#            outscored 9 of 11 opponents in a week "should" win that week 9/11 = 0.82 of the time.
#   bench  = points left on the bench (best possible lineup - actual score).
LUCK_SQL = """
    WITH
    -- Step 1: every team's score each week (see LEAGUE_SCORES)
    """ + LEAGUE_SCORES + """,

    -- Step 2: for every team and week, its expected win (share of the league it outscored,
    -- ties count half) and its actual result (1 = win, 0 = loss, 0.5 = tie, NULL = no game)
    team_weeks AS (
        SELECT mine.team, mine.week, mine.points, mine.best_points,
               (SUM(other.points < mine.points) + 0.5 * SUM(other.points = mine.points))
                   / COUNT(*) AS expected_win,
               CASE WHEN opp.points IS NULL       THEN NULL
                    WHEN mine.points > opp.points THEN 1
                    WHEN mine.points < opp.points THEN 0
                    ELSE 0.5
               END AS actual_win
        FROM scores AS mine
        JOIN scores AS other    ON other.week = mine.week AND other.team <> mine.team
        LEFT JOIN scores AS opp ON opp.week = mine.week AND opp.team = mine.opponent
        GROUP BY mine.team, mine.week, mine.points, mine.best_points, opp.points
    ),

    -- Step 3: add up each team's season (only weeks with a game count toward luck)
    season_totals AS (
        SELECT team,
               SUM(actual_win) AS actual_wins,
               SUM(CASE WHEN actual_win IS NOT NULL THEN expected_win END) AS expected_wins,
               SUM(best_points - points) AS bench_points
        FROM team_weeks
        GROUP BY team
    ),

    -- Step 4: rank every team in the league
    league_ranks AS (
        SELECT team, actual_wins, expected_wins, bench_points,
               actual_wins - expected_wins AS luck,
               RANK() OVER (ORDER BY actual_wins - expected_wins DESC) AS luck_rank,  -- 1 = luckiest
               RANK() OVER (ORDER BY bench_points)                     AS bench_rank, -- 1 = fewest left on bench
               COUNT(*) OVER ()                                        AS teams
        FROM season_totals
    )

    SELECT * FROM league_ranks WHERE team = %(team)s"""


def weekly_summary(team):
    """Week-by-week chart data and the season's luck numbers for an imported team (None if not stored)."""
    if team["platform"] not in PLATFORMS or not team["external_league_id"]:
        return None
    args = {"platform": team["platform"], "league": team["external_league_id"],
            "season": team["season"], "team": team["external_team_id"]}
    rows = query(WEEKLY_SQL, args)
    if not rows:
        return None

    def num(v):
        return None if v is None else round(float(v), 2)

    weeks = []
    for r in rows:
        opp = num(r["opp_points"])
        pts = num(r["points"])
        weeks.append({
            "week": r["week"], "points": pts, "best": num(r["best_points"]),
            "opp_points": opp, "opp_name": r["opp_name"],
            "result": None if opp is None else ("W" if pts > opp else ("L" if pts < opp else "T")),
            "median": num(r["median"]), "low": num(r["low"]), "high": num(r["high"]),
            "rank": r["week_rank"], "teams": r["teams"],
            "ap_w": int(r["wins"]), "ap_l": int(r["losses"]), "ap_t": int(r["ties"]),
        })

    luck = (query(LUCK_SQL, args) or [None])[0]
    has_best = all(w["best"] is not None for w in weeks)
    ap = [sum(w[k] for w in weeks) for k in ("ap_w", "ap_l", "ap_t")]
    played = [w for w in weeks if w["result"]]
    return {
        "weeks": weeks,
        "has_best": has_best,
        "allplay": {"w": ap[0], "l": ap[1], "t": ap[2],
                    "pct": (ap[0] + 0.5 * ap[2]) / sum(ap) if sum(ap) else None},
        "median_record": {"w": sum(1 for w in weeks if w["points"] > w["median"]),
                          "l": sum(1 for w in weeks if w["points"] < w["median"])},
        "actual": {"w": sum(1 for w in played if w["result"] == "W"),
                   "l": sum(1 for w in played if w["result"] == "L"),
                   "t": sum(1 for w in played if w["result"] == "T")},
        "luck": num(luck["luck"]) if luck else None,
        "expected_wins": num(luck["expected_wins"]) if luck else None,
        "luck_rank": luck["luck_rank"] if luck else None,
        "teams": luck["teams"] if luck else None,
        "bench": num(luck["bench_points"]) if luck and has_best else None,
        "bench_rank": luck["bench_rank"] if luck and has_best else None,
        "efficiency": (sum(w["points"] for w in weeks) / sum(w["best"] for w in weeks))
                      if has_best and sum(w["best"] for w in weeks) else None,
    }


# ---------------------------------------------------------------- team page
@app.route("/cse30246/nfl_fantasy_ledger/teams/<int:team_id>")
def team_detail(team_id):
    found = query("""
        SELECT teams.*, users.username
        FROM fantasy_teams AS teams
        JOIN users ON users.user_id = teams.user_id
        WHERE teams.team_id = %s""", (team_id,))
    if not found:
        flash("That team no longer exists.", "error")
        return redirect(url_for("teams"))
    team = found[0]

    # Every player on the roster with their games and points that season, in the team's
    # scoring format. LEFT JOIN keeps players with no stats that season (0 games).
    roster = query("""
        SELECT roster.roster_entry_id, players.player_id, players.full_name, players.position,
               roster.draft_round, roster.draft_pick,
               GROUP_CONCAT(DISTINCT stats.team SEPARATOR '/') AS season_team,
               COUNT(stats.week) AS games,
               ROUND(SUM(CASE %(format)s
                           WHEN 'ppr'      THEN stats.fantasy_points_ppr
                           WHEN 'half_ppr' THEN (stats.fantasy_points + stats.fantasy_points_ppr) / 2
                           ELSE stats.fantasy_points       -- standard scoring
                         END), 1) AS pts
        FROM roster_entries AS roster
        JOIN nfl_players AS players ON players.player_id = roster.player_id
        LEFT JOIN player_week_stats AS stats
               ON stats.player_id = roster.player_id
              AND stats.season = %(season)s
              AND stats.season_type = 'REG'
        WHERE roster.team_id = %(team_id)s
        GROUP BY roster.roster_entry_id
        ORDER BY pts DESC""",
        {"format": team["scoring_format"], "season": team["season"], "team_id": team_id})

    # End-of-season finish (e.g. WR3, #12 overall) for rostered and drafted players
    ranks = season_ranks(team["season"], team["scoring_format"])
    for r in roster:
        r["finish"] = ranks.get(r["player_id"])

    draft = query("""
        SELECT overall_pick, draft_round, round_pick, bid_amount, keeper,
               player_id, player_name, position, pos_draft_rank
        FROM draft_picks
        WHERE team_id = %s
        ORDER BY overall_pick""", (team_id,))
    has_stats = bool(ranks)
    on_roster = {r["player_id"] for r in roster}
    for d in draft:
        d["finish"] = ranks.get(d["player_id"])
        d["on_roster"] = d["player_id"] in on_roster
        # team defenses aren't in our stats, so they can't be graded
        d["grade"] = None if d["position"] == "D/ST" or not d["player_id"] else \
            draft_grade(d["pos_draft_rank"], d["finish"], has_stats)
    needs_reimport = bool(draft) and all(d["pos_draft_rank"] is None for d in draft)
    overall_grade = team_draft_grade(draft)

    is_owner = team["user_id"] == current_user_id()
    q = request.args.get("q", "").strip()
    matches = []
    if q and is_owner:
        # Players to add: name matches the search and not already on this roster.
        # Most recently active players first (players with no last season go last).
        matches = query("""
            SELECT player_id, full_name, position, latest_team, last_season
            FROM nfl_players
            WHERE full_name LIKE %s
              AND player_id NOT IN (SELECT player_id FROM roster_entries WHERE team_id = %s)
            ORDER BY last_season IS NULL, last_season DESC, full_name
            LIMIT 15""", ("%" + q + "%", team_id))

    sort, direction = sort_roster(roster, request.args.get("sort"), request.args.get("dir"))
    total = sum(r["pts"] or 0 for r in roster)
    return render_template("team.html", team=team, weekly=weekly_summary(team), roster=roster, matches=matches,
                           q=q, total=total, formats=FORMATS, is_owner=is_owner,
                           draft=draft, has_stats=has_stats, needs_reimport=needs_reimport,
                           overall_grade=overall_grade, sort=sort, direction=direction,
                           sort_defaults=SORT_DEFAULT_DIR)


# ---------------------------------------------------------------- INSERT (add player)
@app.route("/cse30246/nfl_fantasy_ledger/teams/<int:team_id>/add", methods=["POST"])
@login_required
def add_player(team_id):
    if not owns_team(team_id):
        flash("You can only change your own teams.", "error")
        return redirect(url_for("team_detail", team_id=team_id))
    player_id = request.form.get("player_id", "")
    try:
        modify("INSERT INTO roster_entries (team_id, player_id) VALUES (%s, %s)",
               (team_id, player_id))
        flash("Player added to roster.", "ok")
    except pymysql.err.IntegrityError as e:
        flash("Could not add player: " + str(e.args[1]), "error")
    return redirect(url_for("team_detail", team_id=team_id))


# ---------------------------------------------------------------- UPDATE (team settings)
@app.route("/cse30246/nfl_fantasy_ledger/teams/<int:team_id>/update", methods=["POST"])
@login_required
def update_team(team_id):
    if not owns_team(team_id):
        flash("You can only change your own teams.", "error")
        return redirect(url_for("team_detail", team_id=team_id))
    name = request.form.get("team_name", "").strip()
    fmt = request.form.get("scoring_format", "ppr")
    if not name or fmt not in FORMATS:
        flash("Team name and a valid scoring format are required.", "error")
    else:
        try:
            modify("""
                UPDATE fantasy_teams
                SET team_name = %s, scoring_format = %s
                WHERE team_id = %s AND user_id = %s""",
                   (name, fmt, team_id, current_user_id()))
            flash("Team updated.", "ok")
        except pymysql.err.IntegrityError:
            flash("You already have a team called '{}' that season.".format(name), "error")
    return redirect(url_for("team_detail", team_id=team_id))


# ---------------------------------------------------------------- DELETE (drop player)
@app.route("/cse30246/nfl_fantasy_ledger/teams/<int:team_id>/remove/<int:entry_id>", methods=["POST"])
@login_required
def remove_player(team_id, entry_id):
    if not owns_team(team_id):
        flash("You can only change your own teams.", "error")
        return redirect(url_for("team_detail", team_id=team_id))
    modify("""
        DELETE FROM roster_entries
        WHERE roster_entry_id = %s AND team_id = %s""", (entry_id, team_id))
    flash("Player removed from roster.", "ok")
    return redirect(url_for("team_detail", team_id=team_id))


# ---------------------------------------------------------------- DELETE (whole team)
@app.route("/cse30246/nfl_fantasy_ledger/teams/<int:team_id>/delete", methods=["POST"])
@login_required
def delete_team(team_id):
    if not owns_team(team_id):
        flash("You can only delete your own teams.", "error")
        return redirect(url_for("team_detail", team_id=team_id))
    # ON DELETE CASCADE in schema.sql also deletes the team's roster and draft picks
    modify("DELETE FROM fantasy_teams WHERE team_id = %s AND user_id = %s",
           (team_id, current_user_id()))
    flash("Team deleted.", "ok")
    return redirect(url_for("account"))


# ---------------------------------------------------------------- IMPORT (ESPN / Yahoo / Sleeper league)
# Each platform module returns leagues in the same shape (see espn.parse_league), with each
# player's platform id in "ext_id". player_id_map links those ids to our player ids.
PLATFORMS = {
    "espn":    {"label": "ESPN",    "id_column": "espn_id"},
    "yahoo":   {"label": "Yahoo",   "id_column": "yahoo_id"},
    "sleeper": {"label": "Sleeper", "id_column": "sleeper_id"},
}


# Yahoo sign-in: each user's tokens live in yahoo_tokens (see yahoo.py for the steps)
def save_yahoo_token(uid, tok):
    # Insert the user's row, or replace it if they already have one ("upsert")
    modify("""
        INSERT INTO yahoo_tokens (user_id, access_token, refresh_token, expires_at, yahoo_guid)
        VALUES (%s, %s, %s, %s, %s)
        ON DUPLICATE KEY UPDATE
            access_token  = VALUES(access_token),
            refresh_token = VALUES(refresh_token),
            expires_at    = VALUES(expires_at),
            yahoo_guid    = VALUES(yahoo_guid)""",
           (uid, tok["access_token"], tok["refresh_token"], tok["expires_at"], tok["yahoo_guid"]))


def yahoo_token(uid):
    """A working access token for this user, refreshed if it's about to expire.
    Raises yahoo.NeedsSignIn if they haven't connected Yahoo (or the sign-in stopped working)."""
    rows = query("""
        SELECT access_token, refresh_token, expires_at
        FROM yahoo_tokens
        WHERE user_id = %s""", (uid,))
    if not rows:
        raise yahoo.NeedsSignIn("Connect your Yahoo account first.")
    row = rows[0]
    if row["expires_at"] > datetime.datetime.utcnow() + datetime.timedelta(minutes=5):
        return row["access_token"]
    try:
        tok = yahoo.refresh(row["refresh_token"])
    except yahoo.NeedsSignIn:
        modify("DELETE FROM yahoo_tokens WHERE user_id = %s", (uid,))
        raise yahoo.NeedsSignIn("Your Yahoo sign-in has expired. Connect Yahoo again.")
    save_yahoo_token(uid, tok)
    return tok["access_token"]


def yahoo_connected(uid):
    return bool(query("SELECT 1 FROM yahoo_tokens WHERE user_id = %s", (uid,)))


@app.route("/cse30246/nfl_fantasy_ledger/teams/import/yahoo/connect")
@login_required
def yahoo_connect():
    """Send the user to Yahoo's sign-in page (opened in a new tab from the import page)."""
    if not yahoo.configured():
        flash("Yahoo import isn't set up on this server yet.", "error")
        return redirect(url_for("import_league", platform="yahoo"))
    session["yahoo_state"] = secrets.token_urlsafe(16)
    return redirect(yahoo.auth_url(session["yahoo_state"]))


@app.route("/cse30246/nfl_fantasy_ledger/teams/import/yahoo/code", methods=["POST"])
@login_required
def yahoo_code():
    """The user pastes the address Yahoo sent them to; trade its code for tokens."""
    back = redirect(url_for("import_league", platform="yahoo"))
    try:
        code, state = yahoo.parse_code(request.form.get("code"))
        # state proves this sign-in was started from this browser session (stops forged links)
        if state is not None and state != session.get("yahoo_state"):
            raise yahoo.YahooError("That sign-in was started somewhere else. Click Connect Yahoo and try again.")
        tok = yahoo.exchange_code(code)
    except yahoo.YahooError as e:
        flash(str(e), "error")
        return back
    session.pop("yahoo_state", None)
    save_yahoo_token(current_user_id(), tok)
    flash("Yahoo connected. Pick a league below.", "ok")
    return back


@app.route("/cse30246/nfl_fantasy_ledger/teams/import/yahoo/disconnect", methods=["POST"])
@login_required
def yahoo_disconnect():
    modify("DELETE FROM yahoo_tokens WHERE user_id = %s", (current_user_id(),))
    flash("Yahoo disconnected. Teams you already imported stay.", "ok")
    return redirect(url_for("import_league", platform="yahoo"))


def map_rows(platform, ext_ids):
    """
    Look up platform player ids (e.g. ESPN ids) in player_id_map.
    Returns {platform id as a string: row}, where each row has:
      gsis_id, name, position  - from player_id_map
      our_player_id            - the player's id in nfl_players, or None if we don't have them
    """
    ext_ids = sorted({str(i) for i in ext_ids})
    if not ext_ids:
        return {}
    id_column = PLATFORMS[platform]["id_column"]    # espn_id / yahoo_id / sleeper_id (never user input)
    placeholders = ", ".join(["%s"] * len(ext_ids))  # one %s per id: "%s, %s, %s"
    rows = query("""
        SELECT map.{id_column} AS ext_id, map.gsis_id, map.name, map.position,
               players.player_id AS our_player_id
        FROM player_id_map AS map
        LEFT JOIN nfl_players AS players ON players.player_id = map.gsis_id
        WHERE map.{id_column} IN ({placeholders})
        ORDER BY players.player_id IS NOT NULL   -- if an id is listed twice, the row we know wins
        """.format(id_column=id_column, placeholders=placeholders), ext_ids)
    return {str(r["ext_id"]): r for r in rows}


def match_players(players, platform):
    """
    Map platform players to our nfl_players ids.
    1) by platform id through player_id_map, 2) by name + position for anyone left over.
    Returns ({ext_id: gsis_id}, [players that couldn't be matched]).
    """
    known = map_rows(platform, [p["ext_id"] for p in players])
    found = {ext_id: r["our_player_id"] for ext_id, r in known.items() if r["our_player_id"]}

    left = [p for p in players if p["ext_id"] not in found and p["position"] != "D/ST" and p["name"]]
    if left:
        placeholders = ", ".join(["%s"] * len(left))
        rows = query("""
            SELECT player_id, full_name, position
            FROM nfl_players
            WHERE full_name IN ({})
            ORDER BY last_season IS NULL, last_season DESC""".format(placeholders),
            [p["name"] for p in left])
        by_name = {}
        for r in rows:
            by_name.setdefault((espn.name_key(r["full_name"]), r["position"]), []).append(r["player_id"])
        for p in left:
            cands = by_name.get((espn.name_key(p["name"]), p["position"]), [])
            if cands:                  # most recent player with that name and position
                found[p["ext_id"]] = cands[0]

    missing = [p for p in players if p["ext_id"] not in found]
    return found, missing


def fill_player_names(items, platform):
    """Players/picks that arrive without a name or position (e.g. ESPN picks since dropped,
    Sleeper roster ids) get them from player_id_map."""
    known = map_rows(platform, [d["ext_id"] for d in items if not d["name"] or not d["position"]])
    label = PLATFORMS[platform]["label"]
    for d in items:
        r = known.get(d["ext_id"])
        if not d["name"]:
            d["name"] = (r["name"] if r else None) or "{} player #{}".format(label, d["ext_id"])
        if not d["position"] and r and r["position"]:
            d["position"] = "K" if r["position"] == "PK" else r["position"]
    return items


def espn_form_args(f):
    return (f.get("espn_s2", "").strip() or None, f.get("swid", "").strip() or None)


# ESPN cookies a user chose to save ("Keep my team updated"), so private leagues can refresh on their own
def saved_espn_cookies(uid):
    rows = query("""
        SELECT espn_s2, swid
        FROM espn_credentials
        WHERE user_id = %s""", (uid,))
    return (rows[0]["espn_s2"], rows[0]["swid"]) if rows else (None, None)


def save_espn_cookies(uid, espn_s2, swid):
    # Insert the user's row, or replace it if they already have one ("upsert")
    modify("""
        INSERT INTO espn_credentials (user_id, espn_s2, swid)
        VALUES (%s, %s, %s)
        ON DUPLICATE KEY UPDATE
            espn_s2 = VALUES(espn_s2),
            swid    = VALUES(swid)""",
           (uid, espn_s2, espn.clean_swid(swid)))


def espn_cookies(uid, f=None):
    """Cookies typed into the form win; otherwise the user's saved ones (or none, for public leagues)."""
    espn_s2, swid = espn_form_args(f) if f is not None else (None, None)
    if espn_s2 or swid:
        return espn_s2, swid
    return saved_espn_cookies(uid)


def fetch_any_league(platform, league_id, season, uid, cookies=(None, None)):
    """Download a league from any platform (raises EspnError / SleeperError / YahooError with a
    user-facing message). uid = whose Yahoo sign-in to use; cookies = ESPN (espn_s2, swid)."""
    if platform == "sleeper":
        return sleeper.fetch_league(league_id, season)
    if platform == "yahoo":
        return yahoo.fetch_league(yahoo_token(uid), league_id)
    return espn.fetch_league(league_id, season, *cookies)


def fetch_any_weekly(platform, league_id, season, uid, cookies=(None, None)):
    """Every team's weekly scores (and best possible lineups) for a league; see weekly.py."""
    if platform == "sleeper":
        data = sleeper.fetch_weekly(league_id)
        # Sleeper doesn't send positions with weekly scores: look them up to know which slots
        # each player could have started in (team defenses use the team code, e.g. "DET")
        ids = {p["ext_id"] for w in data["weeks"] for p in w["players"]}
        known = map_rows("sleeper", [i for i in ids if i.isdigit()])
        for w in data["weeks"]:
            for p in w["players"]:
                r = known.get(p["ext_id"])
                pos = "D/ST" if not p["ext_id"].isdigit() else ("K" if r and r["position"] == "PK"
                                                               else (r["position"] if r else None))
                p["slots"] = weekly.sleeper_slots(pos, data["slots"])
    elif platform == "yahoo":
        data = yahoo.fetch_weekly(yahoo_token(uid), league_id)
    else:
        data = espn.fetch_weekly(league_id, season, *cookies)
    return weekly.add_best_lineups(data)


def save_weekly(cur, platform, league, data):
    """Replace the league's weekly scores (shared by everyone who imports this league)."""
    names = {t["team_id"]: t["name"] for t in league["teams"]}
    cur.execute("""
        DELETE FROM league_week_scores
        WHERE platform = %s AND external_league_id = %s AND season = %s""",
        (platform, league["league_id"], league["season"]))
    # executemany runs the INSERT once per row in the list
    cur.executemany("""
        INSERT INTO league_week_scores
            (platform, external_league_id, season, week, external_team_id, team_name,
             points, opponent_team_id, best_points)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                    [(platform, league["league_id"], league["season"], w["week"], w["team_id"],
                      names.get(w["team_id"]), w["points"], w["opponent_id"], w["best_points"])
                     for w in data["weeks"]])


@app.route("/cse30246/nfl_fantasy_ledger/teams/import", methods=["GET", "POST"])
@login_required
def import_league():
    """Step 1: paste a link (or Sleeper username) -> show the league's teams so the user can pick theirs."""
    platform = (request.values.get("platform") or "espn").lower()
    if platform not in PLATFORMS:
        platform = "espn"
    page = dict(platform=platform, platforms=PLATFORMS, league=None, leagues=None, link="", season=None,
                espn_s2="", swid="", selected=None, yahoo_ready=yahoo.configured(), yahoo_connected=False,
                # season dropdowns: Sleeper started in 2017; ESPN's API covers older seasons too
                season_choices={"sleeper": sleeper.seasons(),
                                "espn": list(range(espn.current_season(), 2009, -1))})
    page["has_saved_espn"] = page["remember_espn"] = saved_espn_cookies(current_user_id())[0] is not None
    if platform == "yahoo":
        page["yahoo_connected"] = yahoo_connected(current_user_id())
    if request.method == "GET":
        if page["yahoo_connected"]:            # signed in: list their leagues right away
            try:
                page["leagues"] = yahoo.user_leagues(yahoo_token(current_user_id()))
                if not page["leagues"]["leagues"]:
                    flash("Your Yahoo account has no NFL fantasy leagues.", "error")
            except yahoo.YahooError as e:
                flash(str(e), "error")
                page["yahoo_connected"] = yahoo_connected(current_user_id())
        return render_template("import.html", **page)

    f = request.form
    link = f.get("link", "").strip()
    season = int(f["season"]) if f.get("season", "").isdigit() else None
    espn_s2, swid = espn_form_args(f)
    page.update(link=link, season=season or "", espn_s2=espn_s2 or "", swid=swid or "",
                remember_espn=bool(f.get("remember_espn")) or page["has_saved_espn"])
    try:
        if platform == "sleeper":
            kind, value = sleeper.parse_input(link)
            if kind == "user":                         # username -> list their leagues to pick from
                page["leagues"] = sleeper.user_leagues(value, season)
                if not page["leagues"]["leagues"]:
                    flash("{} has no Sleeper NFL leagues{}.".format(
                        page["leagues"]["username"],
                        " in {}. Try \"All seasons\"".format(season) if season else ""), "error")
                return render_template("import.html", **page)
            league = sleeper.fetch_league(value, season)
            team_id = None
        elif platform == "yahoo":
            league = yahoo.fetch_league(yahoo_token(current_user_id()), link)
            team_id = next((t["team_id"] for t in league["teams"] if t.get("mine")), None)
        else:
            league_id, link_season, team_id = espn.parse_league_link(link)
            league = espn.fetch_league(league_id, season or link_season, *espn_cookies(current_user_id(), f))
    except espn.EspnError as e:          # SleeperError and YahooError are kinds of EspnError
        flash(str(e), "error")
        if platform == "yahoo":
            return redirect(url_for("import_league", platform="yahoo"))
        return render_template("import.html", **page)

    page.update(league=league, season=league["season"], selected=team_id)
    return render_template("import.html", **page)


class TeamNotInLeague(Exception):
    """The team id isn't in the league any more (or was never picked)."""


def sync_team(uid, platform, league_id, season, ext_team_id, cookies=(None, None), cache=None):
    """
    Download a league and save one team from it: roster, draft, record and every team's weekly
    scores. Used by the import page, the team page's Refresh now button and the nightly refresh
    (data/refresh_teams.py), so all three do exactly the same thing.

    cache: optional dict; the nightly refresh passes one so a league with several imported teams
    is only downloaded once.
    Returns a summary dict; raises EspnError (any platform) if the league can't be read and
    TeamNotInLeague if the team isn't in it.
    """
    key = (platform, str(league_id), int(season or 0))
    if cache is not None and key in cache:
        league, week_data = cache[key]
    else:
        league = fetch_any_league(platform, league_id, season, uid, cookies)
        # Week-by-week scores are a bonus: if they can't be read, still save the team
        try:
            week_data = fetch_any_weekly(platform, league["league_id"], league["season"], uid, cookies)
        except espn.EspnError:
            week_data = None
        # Name every pick in the league, then number picks within each position league-wide
        # (5th RB taken = 5) so each team's picks can be graded against their positional finish
        fill_player_names(league["draft"], platform)
        espn.add_positional_draft_ranks(league["draft"])
        for t in league["teams"]:
            fill_player_names(t["players"], platform)
        if cache is not None:
            cache[key] = (league, week_data)

    team = next((t for t in league["teams"] if t["team_id"] == str(ext_team_id)), None)
    if team is None:
        raise TeamNotInLeague()

    found, missing = match_players(team["players"], platform)
    draft = team["draft"]
    draft_found, _ = match_players(draft, platform)

    conn = get_conn()
    try:
        with conn.cursor() as cur:
            # 1. Was this team imported before? Then update it instead of making a duplicate.
            cur.execute("""
                SELECT team_id
                FROM fantasy_teams
                WHERE user_id = %s AND platform = %s AND season = %s
                  AND external_league_id = %s AND external_team_id = %s""",
                (uid, platform, league["season"], league["league_id"], team["team_id"]))
            existing = cur.fetchone()

            # 2. Team names must be unique per user and season. If the user already has a
            #    different team with this name, add the platform: "Team Name (ESPN)".
            name = team["name"]
            cur.execute("""
                SELECT team_id
                FROM fantasy_teams
                WHERE user_id = %s AND season = %s AND team_name = %s""",
                (uid, league["season"], name))
            clash = cur.fetchone()
            if clash and (not existing or clash["team_id"] != existing["team_id"]):
                label = PLATFORMS[platform]["label"]
                name = name[:100 - len(label) - 3] + " ({})".format(label)

            # 3. New team: create its row (the details are filled in by step 4)
            if existing:
                team_id = existing["team_id"]
            else:
                cur.execute("""
                    INSERT INTO fantasy_teams
                        (user_id, season, team_name, platform, external_league_id, external_team_id)
                    VALUES (%s, %s, %s, %s, %s, %s)""",
                    (uid, league["season"], name, platform, league["league_id"], team["team_id"]))
                team_id = cur.lastrowid

            # 4. Team details and season results: record, standing, points for/against and
            #    where those rank in the league
            rec = team["record"]
            cur.execute("""
                UPDATE fantasy_teams
                SET team_name = %s, league_name = %s, scoring_format = %s,
                    wins = %s, losses = %s, ties = %s,
                    points_for = %s, points_against = %s, pf_rank = %s, pa_rank = %s,
                    playoff_seed = %s, final_rank = %s, league_size = %s,
                    last_synced_at = UTC_TIMESTAMP(), sync_error = NULL
                WHERE team_id = %s""",
                (name, league["league_name"], league["scoring_format"],
                 rec["wins"], rec["losses"], rec["ties"],
                 rec["points_for"], rec["points_against"], rec["pf_rank"], rec["pa_rank"],
                 rec["playoff_seed"], rec["final_rank"], rec["league_size"], team_id))

            # 5. Roster: replace it with the current one (each player once)
            roster_rows, added = [], set()
            for p in team["players"]:
                player_id = found.get(p["ext_id"])
                if player_id and player_id not in added:
                    added.add(player_id)
                    roster_rows.append((team_id, player_id, p["draft_round"], p["draft_pick"]))
            cur.execute("DELETE FROM roster_entries WHERE team_id = %s", (team_id,))
            cur.executemany("""
                INSERT INTO roster_entries (team_id, player_id, draft_round, draft_pick)
                VALUES (%s, %s, %s, %s)""", roster_rows)

            # 6. Full draft, including players since traded or dropped
            cur.execute("DELETE FROM draft_picks WHERE team_id = %s", (team_id,))
            cur.executemany("""
                INSERT INTO draft_picks
                    (team_id, overall_pick, draft_round, round_pick, bid_amount, keeper,
                     player_id, player_name, position, pos_draft_rank)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                [(team_id, d["overall"], d["round"], d["round_pick"], d["bid"], d["keeper"],
                  draft_found.get(d["ext_id"]), d["name"][:100], d["position"] or None, d.get("pos_rank"))
                 for d in draft])

            # 7. Every team's weekly scores in this league (for the weekly chart)

            if week_data is not None:
                save_weekly(cur, platform, league, week_data)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    return {"team_id": team_id, "name": name, "existing": bool(existing), "league": league,
            "players": len(roster_rows), "draft": len(draft), "missing": missing,
            "weekly_ok": week_data is not None, "empty": not team["players"] and not draft}


def sync_error_message(platform, err, cookies):
    """Why a refresh failed, worded for the team page (not the import page)."""
    if platform == "espn" and not cookies[0] and "private" in str(err):
        return ("This ESPN league is private. Re-import it with your espn_s2 and SWID cookies and "
                "tick \"Keep my team updated\".")
    return str(err)


def mark_sync_failed(team_id, message):
    """Remember why a refresh failed; the team page shows it to the owner."""
    modify("""
        UPDATE fantasy_teams
        SET sync_error = %s
        WHERE team_id = %s""", ((message or "Unknown error")[:255], team_id))


def flash_stats_heads_up(season):
    newest = newest_stats_season()
    if newest and season > newest:
        flash("Heads up: our stats database currently goes through the {} season, so points for "
              "{} will show once that data is loaded.".format(newest, season), "ok")


@app.route("/cse30246/nfl_fantasy_ledger/teams/import/save", methods=["POST"])
@login_required
def import_league_save():
    """Step 2: re-download the league (don't trust the browser) and save the chosen team."""
    f = request.form
    platform = f.get("platform", "espn")
    if platform not in PLATFORMS:
        platform = "espn"
    back = url_for("import_league", platform=platform)
    uid = current_user_id()
    cookies = espn_cookies(uid, f) if platform == "espn" else (None, None)
    try:
        res = sync_team(uid, platform, f.get("league_id", ""), int(f.get("season", 0) or 0),
                        f.get("team_id", ""), cookies)
    except (espn.EspnError, ValueError) as e:
        flash(str(e) if isinstance(e, espn.EspnError) else "Bad season.", "error")
        return redirect(back)
    except TeamNotInLeague:
        flash("Pick your team from the list.", "error")
        return redirect(back)

    # "Keep my team updated": save the ESPN cookies that just worked, so the nightly refresh can use them
    typed_s2, typed_swid = espn_form_args(f)
    if platform == "espn" and f.get("remember_espn") and typed_s2 and typed_swid:
        save_espn_cookies(uid, typed_s2, typed_swid)

    msg = "{} '{}' from {}: {} players{}.".format(
        "Updated" if res["existing"] else "Imported", res["name"], res["league"]["league_name"], res["players"],
        " and {} draft picks".format(res["draft"]) if res["draft"] else "")
    if res["missing"]:
        msg += " Not imported: {}.".format(", ".join(
            "{} ({})".format(p["name"], p["position"] or "?") for p in res["missing"]))
    flash(msg, "ok")
    if not res["weekly_ok"]:
        flash("Couldn't load week-by-week scores this time, so the weekly chart may be missing or "
              "out of date. Import again later to fill it in.", "error")
    if res["empty"]:
        flash("This league hasn't drafted yet, so there are no players to import. "
              "Import it again after your draft to bring in your roster.", "ok")
    flash_stats_heads_up(res["league"]["season"])
    return redirect(url_for("team_detail", team_id=res["team_id"]))


@app.route("/cse30246/nfl_fantasy_ledger/teams/<int:team_id>/refresh", methods=["POST"])
@login_required
def refresh_team(team_id):
    """Owner's Refresh now button: pull the latest from the platform, same as the nightly refresh."""
    rows = query("""
        SELECT *
        FROM fantasy_teams
        WHERE team_id = %s AND user_id = %s""", (team_id, current_user_id()))
    if not rows or rows[0]["platform"] == "manual":
        flash("Only imported teams you own can be refreshed.", "error")
        return redirect(url_for("team_detail", team_id=team_id))
    t = rows[0]
    uid = t["user_id"]
    cookies = saved_espn_cookies(uid) if t["platform"] == "espn" else (None, None)
    try:
        sync_team(uid, t["platform"], t["external_league_id"], t["season"], t["external_team_id"], cookies)
        flash("Updated from {} just now.".format(PLATFORMS[t["platform"]]["label"]), "ok")
    except espn.EspnError as e:
        msg = sync_error_message(t["platform"], e, cookies)
        mark_sync_failed(team_id, msg)
        flash("Couldn't refresh: {}".format(msg), "error")
    except TeamNotInLeague:
        mark_sync_failed(team_id, "This team is no longer in that league.")
        flash("This team is no longer in that league.", "error")
    return redirect(url_for("team_detail", team_id=team_id))


@app.route("/cse30246/nfl_fantasy_ledger/teams/import/espn/forget", methods=["POST"])
@login_required
def forget_espn_cookies():
    modify("DELETE FROM espn_credentials WHERE user_id = %s", (current_user_id(),))
    flash("Your saved ESPN cookies are deleted. Private ESPN teams won't update on their own until you "
          "re-import with cookies.", "ok")
    return redirect(url_for("import_league", platform="espn"))


if __name__ == "__main__":
    app.run("0.0.0.0", port=int(os.environ.get("PORT", 5015)),
            debug=os.environ.get("FLASK_DEBUG", "0") == "1")

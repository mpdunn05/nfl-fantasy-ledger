"""
Read a Sleeper fantasy football league.

Sleeper has a free, official, read-only API that needs no login or keys:
https://docs.sleeper.com. Every league can be read by its ID, so there is no
public/private distinction like ESPN. Users can paste a league link, a league
ID, or their Sleeper username (we then list their leagues for a season).

Returns leagues in the same shape as espn.fetch_league() so the import code
can treat both platforms the same way. Only the standard library is used.
"""
import json
import re
from concurrent.futures import ThreadPoolExecutor
import urllib.error
import urllib.parse
import urllib.request

from espn import EspnError as ImportProblem, current_season, add_points_ranks

API = "https://api.sleeper.app/v1"
POSITIONS = {"QB": "QB", "RB": "RB", "WR": "WR", "TE": "TE", "K": "K", "DEF": "D/ST"}


class SleeperError(ImportProblem):
    """A problem the user can fix (bad link, unknown username, ...). The message is shown to them."""


def _get(path, timeout=15):
    req = urllib.request.Request(API + path, headers={
        "User-Agent": "NFL Fantasy Ledger class project", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        if e.code == 429:
            raise SleeperError("Sleeper is limiting requests right now. Try again in a minute.")
        raise SleeperError("Sleeper returned an error ({}). Try again in a minute.".format(e.code))
    except (urllib.error.URLError, OSError):
        raise SleeperError("Couldn't reach Sleeper. Try again in a minute.")
    except ValueError:
        raise SleeperError("Sleeper sent back something unexpected. Try again in a minute.")


def parse_input(text):
    """
    Work out what the user pasted:
      https://sleeper.com/leagues/1048338213461676032/team  -> ("league", "1048338213461676032")
      1048338213461676032                                   -> ("league", "1048338213461676032")
      mysleepername                                         -> ("user", "mysleepername")
    """
    text = (text or "").strip()
    if not text:
        raise SleeperError("Paste your Sleeper league link, league ID, or Sleeper username.")
    m = re.search(r"/leagues?/(\d{6,})", text)
    if m:
        return "league", m.group(1)
    if "://" in text or "/" in text:
        raise SleeperError("Couldn't find a league ID in that link. Open your league on sleeper.com "
                           "and copy the address. It should contain '/leagues/' followed by a long number.")
    if text.isdigit() and len(text) >= 15:      # league ids are ~18-19 digits; shorter = a numeric username
        return "league", text
    if not re.match(r"^[A-Za-z0-9_.\-]{2,40}$", text):
        raise SleeperError("That doesn't look like a Sleeper username or league link.")
    return "user", text


FIRST_SEASON = 2017   # Sleeper launched fantasy football in 2017


def seasons():
    """Every season Sleeper could have leagues for, newest first."""
    return list(range(current_season(), FIRST_SEASON - 1, -1))


def user_leagues(username, season=None):
    """
    List a user's NFL leagues: {"username", "season", "leagues": [{"league_id", "name", "season", "teams"}]}.
    With a season, only that season; without one, every season since 2017 (newest first),
    fetched in parallel since Sleeper's API takes one season per request.
    """
    user = _get("/user/" + urllib.parse.quote(username))
    if not user or not user.get("user_id"):
        raise SleeperError("No Sleeper user named '{}'. Check the spelling (it's your username, "
                           "not your display name).".format(username))
    wanted = [int(season)] if season else seasons()

    def one(year):
        return year, _get("/user/{}/leagues/nfl/{}".format(user["user_id"], year)) or []

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = dict(pool.map(one, wanted))

    leagues = []
    for year in wanted:                      # newest season first
        for l in results.get(year, []):
            if l.get("league_id"):
                leagues.append({"league_id": l["league_id"], "name": l.get("name") or "League",
                                "season": int(l.get("season") or year), "teams": l.get("total_rosters")})
    return {
        "username": user.get("display_name") or username,
        "season": int(season) if season else None,
        "leagues": leagues,
    }


def scoring_format(league):
    rec = (league.get("scoring_settings") or {}).get("rec") or 0
    return "ppr" if rec >= 0.75 else ("half_ppr" if rec >= 0.25 else "standard")


def _points(settings, key):
    whole = settings.get(key)
    if whole is None:
        return None
    return round(float(whole) + float(settings.get(key + "_decimal") or 0) / 100, 2)


def _final_ranks(bracket, standings, complete):
    """
    Final finish per roster_id. Playoff places come from the winners bracket ("p" = place the
    match decides: p=1 is the title game, p=3 the 3rd-place game, ...). Teams that missed the
    playoffs are ranked after them by regular-season standing. Only set once the season is over.
    """
    if not complete:
        return {}
    final = {}
    for m in bracket or []:
        p = m.get("p")
        if p and m.get("w") is not None and m.get("l") is not None:
            final[m["w"]], final[m["l"]] = p, p + 1
    next_place = max(final.values()) + 1 if final else 1
    for rid in standings:
        if rid not in final:
            final[rid] = next_place
            next_place += 1
    return final


def fetch_league(league_id, season=None):
    """Download a Sleeper league and return it in the same shape as espn.fetch_league()."""
    league_id = str(league_id).strip()
    if not league_id.isdigit():
        raise SleeperError("Sleeper league IDs are long numbers, like 1048338213461676032.")
    league = _get("/league/" + league_id)
    if not league:
        raise SleeperError("Sleeper couldn't find that league. Check the link or ID.")
    if league.get("sport") not in (None, "nfl"):
        raise SleeperError("That Sleeper league isn't an NFL league.")

    rosters = _get("/league/{}/rosters".format(league_id)) or []
    users = {u["user_id"]: u for u in (_get("/league/{}/users".format(league_id)) or []) if u.get("user_id")}
    picks = _get("/draft/{}/picks".format(league["draft_id"])) if league.get("draft_id") else []
    complete = league.get("status") == "complete"
    bracket = _get("/league/{}/winners_bracket".format(league_id)) if complete else []
    if not rosters:
        raise SleeperError("That league has no teams yet.")

    n = len(rosters)
    by_roster = {r["roster_id"]: r for r in rosters}

    # Draft (names/positions come with each pick)
    drafts = {}
    for p in picks or []:
        meta = p.get("metadata") or {}
        pid, rid, overall = p.get("player_id"), p.get("roster_id"), p.get("pick_no")
        if not pid or rid is None or overall is None:
            continue
        pos = POSITIONS.get(meta.get("position"), meta.get("position") or "")
        name = " ".join(x for x in (meta.get("first_name"), meta.get("last_name")) if x).strip()
        if pos == "D/ST":
            name = "{} D/ST".format(meta.get("team") or pid)
        drafts.setdefault(rid, []).append({
            "team_id": str(rid),
            "ext_id": str(pid),
            "name": name or None,
            "position": pos,
            "overall": int(overall),
            "round": p.get("round"),
            "round_pick": ((int(overall) - 1) % n) + 1,
            "bid": (meta.get("amount") and int(float(meta["amount"]))) or None,   # auction drafts
            "keeper": bool(p.get("is_keeper")),
        })
    draft_names = {d["ext_id"]: (d["name"], d["position"]) for ds in drafts.values() for d in ds}

    teams = []
    for r in rosters:
        rid = r["roster_id"]
        owner = users.get(r.get("owner_id")) or {}
        owner_names = [u.get("display_name") for u in
                       [owner] + [users.get(c) or {} for c in (r.get("co_owners") or [])] if u.get("display_name")]
        name = ((owner.get("metadata") or {}).get("team_name") or owner.get("display_name")
                or "Team {}".format(rid))
        draft_by_player = {d["ext_id"]: d for d in drafts.get(rid, [])}
        players = []
        for pid in r.get("players") or []:
            pid = str(pid)
            nm, pos = draft_names.get(pid, (None, ""))
            if not pid.isdigit():                       # team defenses use the team code, e.g. "CHI"
                nm, pos = "{} D/ST".format(pid), "D/ST"
            d = draft_by_player.get(pid)
            players.append({"ext_id": pid, "name": nm, "position": pos,
                            "draft_round": d["round"] if d else None,
                            "draft_pick": d["overall"] if d else None})
        s = r.get("settings") or {}
        teams.append({
            "team_id": str(rid),
            "name": name[:100],
            "abbrev": "",
            "owners": ", ".join(owner_names),
            "players": players,
            "draft": sorted(drafts.get(rid, []), key=lambda d: d["overall"]),
            "record": {
                "wins": s.get("wins"), "losses": s.get("losses"), "ties": s.get("ties"),
                "points_for": _points(s, "fpts"), "points_against": _points(s, "fpts_against"),
            },
        })

    # Regular-season standing: wins, then points for (Sleeper's default tiebreaker)
    standings = sorted(teams, key=lambda t: (-(t["record"]["wins"] or 0) - 0.5 * (t["record"]["ties"] or 0),
                                             -(t["record"]["points_for"] or 0)))
    final = _final_ranks(bracket, [int(t["team_id"]) for t in standings], complete)
    has_games = any((t["record"]["wins"] or 0) + (t["record"]["losses"] or 0) + (t["record"]["ties"] or 0)
                    for t in teams)
    for seed, t in enumerate(standings, 1):
        t["record"]["playoff_seed"] = seed if has_games else None
        t["record"]["final_rank"] = final.get(int(t["team_id"]))
    add_points_ranks(teams)
    teams.sort(key=lambda t: t["name"].lower())

    return {
        "league_id": league_id,
        "season": int(league.get("season") or season or current_season()),
        "league_name": (league.get("name") or "Sleeper League")[:100],
        "scoring_format": scoring_format(league),
        "teams": teams,
        "draft": sorted((d for ds in drafts.values() for d in ds), key=lambda d: d["overall"]),
    }


def fetch_weekly(league_id):
    """
    Every team's score in every finished regular-season week, plus each team's players and their
    points that week. Same shape as espn.fetch_weekly() (see weekly.py), except each player's
    "slots" is None: Sleeper doesn't send positions here, so the import fills them in.
    """
    from weekly import SLEEPER_BENCH
    league_id = str(league_id).strip()
    league = _get("/league/" + league_id)
    if not league:
        raise SleeperError("Sleeper couldn't find that league.")
    settings = league.get("settings") or {}
    last_regular = (settings.get("playoff_week_start") or 15) - 1
    if league.get("status") == "complete":
        last_done = last_regular
    else:
        state = _get("/state/nfl") or {}
        same_season = str(state.get("season")) == str(league.get("season"))
        # state "week" is the week being played now, so the one before it is the last finished week
        last_done = min(last_regular, (state.get("week") or 1) - 1) if same_season else 0
        if league.get("status") in ("pre_draft", "drafting"):
            last_done = 0
    slots = {}
    for s in league.get("roster_positions") or []:
        if s not in SLEEPER_BENCH:
            slots[s] = slots.get(s, 0) + 1

    def one(week):
        return week, _get("/league/{}/matchups/{}".format(league_id, week)) or []

    with ThreadPoolExecutor(max_workers=6) as pool:
        by_week = dict(pool.map(one, range(1, last_done + 1)))

    rows = []
    for week in sorted(by_week):
        entries = by_week[week]
        if not any(e.get("points") for e in entries):
            continue                            # nobody scored: week not played
        opponents = {}
        for e in entries:
            if e.get("matchup_id") is not None:
                opponents.setdefault(e["matchup_id"], []).append(e["roster_id"])
        for e in entries:
            pair = opponents.get(e.get("matchup_id"), [])
            opp = next((r for r in pair if r != e["roster_id"]), None)
            pts = e.get("players_points") or {}
            rows.append({
                "week": week,
                "team_id": str(e["roster_id"]),
                "points": round(float(e.get("custom_points") or e.get("points") or 0), 2),
                "opponent_id": str(opp) if opp is not None else None,
                "players": [{"ext_id": str(pid), "points": float(p or 0), "slots": None}
                            for pid, p in pts.items()],
            })
    return {"slots": slots, "weeks": rows}

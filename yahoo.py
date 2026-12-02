"""
Read a Yahoo fantasy football league through Yahoo's official Fantasy Sports API.

Unlike ESPN and Sleeper, Yahoo needs every user to sign in with Yahoo (OAuth 2.0):
  1. auth_url() sends them to Yahoo's sign-in page.
  2. Yahoo redirects back to YAHOO_REDIRECT_URI with ?code=... in the address. Our app is
     served over plain http, which Yahoo won't redirect to, so the registered address is
     https://localhost:8080: the page doesn't load, and the user pastes that address into
     our import page instead (parse_code()).
  3. exchange_code() trades the code for an access token (good for an hour) and a refresh
     token (refresh() trades it for a new access token, so users don't sign in every time).
The app stores tokens in the yahoo_tokens table; this module just makes the calls.

API docs: https://developer.yahoo.com/fantasysports/guide/
Responses are read as XML (Yahoo's JSON is awkward to walk). Leagues come back in the same
shape as espn.fetch_league(), and weekly scores in the shape weekly.py expects. Only the
standard library is used, so it runs on the server's Python 3.6.
"""
import base64
import datetime
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from espn import EspnError as ImportProblem, add_points_ranks

AUTH_URL = "https://api.login.yahoo.com/oauth2/request_auth"
TOKEN_URL = "https://api.login.yahoo.com/oauth2/get_token"
API = "https://fantasysports.yahooapis.com/fantasy/v2"
FIRST_SEASON = 2001          # Yahoo's API keeps NFL leagues back to 2001
RECEPTION_STAT_ID = "11"     # "Rec" in a league's stat_modifiers = points per reception
BENCH = {"BN", "IR"}
POSITIONS = {"QB": "QB", "RB": "RB", "WR": "WR", "TE": "TE", "K": "K", "DEF": "D/ST"}
# Flex lineup slots -> positions allowed in them (straight slots like "RB" allow only themselves)
FLEX_SLOTS = {"W/R/T": {"WR", "RB", "TE"}, "W/R": {"WR", "RB"}, "W/T": {"WR", "TE"},
              "R/T": {"RB", "TE"}, "Q/W/R/T": {"QB", "WR", "RB", "TE"}}


class YahooError(ImportProblem):
    """A problem the user can fix. The message is shown to them."""


class NeedsSignIn(YahooError):
    """The saved Yahoo sign-in is gone or no longer works: the user has to connect Yahoo again."""


# ---------------------------------------------------------------- signing in (OAuth 2.0)
def configured():
    return all(os.environ.get(k) for k in ("YAHOO_CLIENT_ID", "YAHOO_CLIENT_SECRET", "YAHOO_REDIRECT_URI"))


def auth_url(state):
    """Yahoo's sign-in page. `state` is a random value we check when the code comes back."""
    return AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": os.environ["YAHOO_CLIENT_ID"],
        "redirect_uri": os.environ["YAHOO_REDIRECT_URI"],
        "response_type": "code",
        "state": state,
    })


def parse_code(text):
    """
    The user pastes the address Yahoo sent them to (https://localhost:8080/?code=abc&state=xyz),
    or just the code. Returns (code, state or None).
    """
    text = (text or "").strip()
    if not text:
        raise YahooError("Paste the address Yahoo sent you to after you clicked Agree.")
    if "code=" in text:
        q = urllib.parse.parse_qs(urllib.parse.urlparse(text if "://" in text else "https://x/?" + text).query)
        if q.get("error"):
            raise YahooError("Yahoo said: {}. Try connecting again.".format(q["error"][0]))
        code = (q.get("code") or [""])[0].strip()
        if code:
            return code, (q.get("state") or [None])[0]
    if "error=" in text:
        raise YahooError("Yahoo didn't give access. Try connecting again and click Agree.")
    if re.match(r"^[A-Za-z0-9._~\-]{4,200}$", text):
        return text, None
    raise YahooError("Couldn't find a code in that. Copy the whole address from the address bar "
                     "(it starts with {} and contains code=).".format(os.environ.get("YAHOO_REDIRECT_URI", "https://")))


def _token_request(fields):
    creds = "{}:{}".format(os.environ["YAHOO_CLIENT_ID"], os.environ["YAHOO_CLIENT_SECRET"])
    req = urllib.request.Request(TOKEN_URL, data=urllib.parse.urlencode(fields).encode(), headers={
        "Authorization": "Basic " + base64.b64encode(creds.encode()).decode(),
        "Content-Type": "application/x-www-form-urlencoded",
        "User-Agent": "NFL Fantasy Ledger class project",
    })
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code in (400, 401):
            raise NeedsSignIn("Yahoo didn't accept that sign-in (codes work once and expire after a few "
                              "minutes). Click Connect Yahoo and try again.")
        raise YahooError("Yahoo returned an error ({}). Try again in a minute.".format(e.code))
    except (urllib.error.URLError, OSError, ValueError):
        raise YahooError("Couldn't reach Yahoo. Try again in a minute.")
    if not data.get("access_token"):
        raise NeedsSignIn("Yahoo didn't send back a sign-in. Click Connect Yahoo and try again.")
    return {
        "access_token": data["access_token"],
        "refresh_token": data.get("refresh_token") or fields.get("refresh_token"),
        "expires_at": datetime.datetime.utcnow() + datetime.timedelta(seconds=int(data.get("expires_in") or 3600)),
        "yahoo_guid": data.get("xoauth_yahoo_guid"),
    }


def exchange_code(code):
    """One-time code from the sign-in page -> tokens."""
    return _token_request({"grant_type": "authorization_code", "code": code,
                           "redirect_uri": os.environ["YAHOO_REDIRECT_URI"]})


def refresh(refresh_token):
    """Refresh token -> new access token (and possibly a new refresh token)."""
    return _token_request({"grant_type": "refresh_token", "refresh_token": refresh_token,
                           "redirect_uri": os.environ["YAHOO_REDIRECT_URI"]})


# ---------------------------------------------------------------- API calls
def _get(token, path, timeout=20):
    """GET an API path and return the XML root, with namespaces stripped from tag names."""
    req = urllib.request.Request(API + path, headers={
        "Authorization": "Bearer " + token, "Accept": "application/xml",
        "User-Agent": "NFL Fantasy Ledger class project"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
    except urllib.error.HTTPError as e:
        if e.code == 401:
            raise NeedsSignIn("Your Yahoo sign-in has expired. Connect Yahoo again.")
        if e.code == 999:
            raise YahooError("Yahoo is limiting requests right now. Try again in a few minutes.")
        detail = ""
        try:
            detail = _text(_strip(ET.fromstring(e.read())), "description")
        except Exception:
            pass
        if e.code == 400 and "not allowed" in (detail or "").lower():
            raise YahooError("Your Yahoo account isn't in that league, so Yahoo won't share it.")
        raise YahooError("Yahoo returned an error ({}){}. Try again in a minute.".format(
            e.code, ": " + detail if detail else ""))
    except (urllib.error.URLError, OSError):
        raise YahooError("Couldn't reach Yahoo. Try again in a minute.")
    try:
        return _strip(ET.fromstring(body))
    except ET.ParseError:
        raise YahooError("Yahoo sent back something unexpected. Try again in a minute.")


def _strip(root):
    for el in root.iter():
        if isinstance(el.tag, str) and "}" in el.tag:
            el.tag = el.tag.split("}", 1)[1]
    return root


def _text(el, path, default=None):
    found = el.find(path) if el is not None else None
    return found.text.strip() if found is not None and found.text is not None else default


def _int(el, path):
    v = _text(el, path)
    try:
        return int(v) if v not in (None, "") else None
    except ValueError:
        return None


def _float(el, path):
    v = _text(el, path)
    try:
        return round(float(v), 2) if v not in (None, "") else None
    except ValueError:
        return None


def check_league_key(league_key):
    league_key = (league_key or "").strip()
    if not re.match(r"^\d+\.l\.\d+$", league_key):
        raise YahooError("That isn't a Yahoo league. Pick one from your list.")
    return league_key


def team_number(team_key):
    """'449.l.12345.t.3' -> '3'."""
    return (team_key or "").rsplit(".t.", 1)[-1]


# ---------------------------------------------------------------- leagues
def user_leagues(token, season=None):
    """The signed-in user's NFL leagues, same shape as sleeper.user_leagues()."""
    if season:
        seasons = [int(season)]
    else:
        today = datetime.date.today()
        newest = today.year if today.month >= 8 else today.year - 1
        seasons = list(range(newest, FIRST_SEASON - 1, -1))
    root = _get(token, "/users;use_login=1/games;game_codes=nfl;seasons={}/leagues".format(
        ",".join(str(s) for s in seasons)))
    leagues = []
    for game in root.iter("game"):
        for l in game.iter("league"):
            key = _text(l, "league_key")
            if key:
                leagues.append({"league_id": key, "name": _text(l, "name", "League"),
                                "season": _int(l, "season") or _int(game, "season"),
                                "teams": _int(l, "num_teams")})
    leagues.sort(key=lambda l: (-(l["season"] or 0), l["name"].lower()))
    return {"username": "Your Yahoo account", "season": int(season) if season else None, "leagues": leagues}


def _player(p):
    """A <player> element -> {"ext_id", "name", "position", ...}."""
    pos = _text(p, "primary_position") or _text(p, "display_position") or ""
    position = POSITIONS.get(pos, pos)
    name = _text(p, "name/full")
    if position == "D/ST":
        name = "{} D/ST".format((_text(p, "editorial_team_abbr") or name or "").upper())
    return {"ext_id": _text(p, "player_id"), "name": name, "position": position,
            "eligible": {e.text.strip() for e in p.findall("eligible_positions/position") if e.text},
            "selected": _text(p, "selected_position/position"),
            "points": _float(p, "player_points/total")}


def _settings(root):
    """League metadata and settings from a /league/{key};out=settings response."""
    league = root.find("league")
    s = league.find("settings")
    slots = {}
    for rp in s.findall("roster_positions/roster_position") if s is not None else []:
        pos, count = _text(rp, "position"), _int(rp, "count") or 0
        if pos and pos not in BENCH and count:
            slots[pos] = slots.get(pos, 0) + count
    ppr = 0.0
    for st in s.findall("stat_modifiers/stats/stat") if s is not None else []:
        if _text(st, "stat_id") == RECEPTION_STAT_ID:
            ppr = _float(st, "value") or 0.0
    uses_playoff = _text(s, "uses_playoff") == "1"
    return {
        "league": league,
        "name": _text(league, "name", "Yahoo League"),
        "season": _int(league, "season"),
        "teams": _int(league, "num_teams"),
        "start_week": _int(league, "start_week") or 1,
        "end_week": _int(league, "end_week") or 17,
        "current_week": _int(league, "current_week") or 1,
        "finished": _text(league, "is_finished") == "1",
        "last_regular": ((_int(s, "playoff_start_week") or 15) - 1) if uses_playoff else (_int(league, "end_week") or 17),
        "slots": slots,
        "scoring_format": "ppr" if ppr >= 0.75 else ("half_ppr" if ppr >= 0.25 else "standard"),
    }


def _lookup_players(token, league_key, player_ids):
    """Names/positions for players by id (draft picks no longer on any roster), 25 per request."""
    prefix = league_key.split(".l.")[0]
    ids = sorted(player_ids)
    batches = [ids[i:i + 25] for i in range(0, len(ids), 25)]

    def one(batch):
        keys = ",".join("{}.p.{}".format(prefix, i) for i in batch)
        try:
            return [_player(p) for p in _get(token, "/league/{}/players;player_keys={}".format(league_key, keys)).iter("player")]
        except NeedsSignIn:
            raise
        except YahooError:
            return []            # names are a nicety; fill_player_names() covers the rest

    with ThreadPoolExecutor(max_workers=4) as pool:
        return {p["ext_id"]: p for batch in pool.map(one, batches) for p in batch}


def fetch_league(token, league_key):
    """Download a Yahoo league and return it in the same shape as espn.fetch_league()."""
    league_key = check_league_key(league_key)
    with ThreadPoolExecutor(max_workers=3) as pool:
        main = pool.submit(_get, token, "/league/{};out=settings,standings,draftresults".format(league_key))
        rosters = pool.submit(_get, token, "/league/{}/teams/roster".format(league_key))
        root, roster_root = main.result(), rosters.result()
    info = _settings(root)
    league = info["league"]

    standings = {}
    for t in league.findall("standings/teams/team"):
        ts = t.find("team_standings")
        standings[_text(t, "team_key")] = {
            "wins": _int(ts, "outcome_totals/wins"), "losses": _int(ts, "outcome_totals/losses"),
            "ties": _int(ts, "outcome_totals/ties"),
            "points_for": _float(ts, "points_for"), "points_against": _float(ts, "points_against"),
            "rank": _int(ts, "rank"), "seed": _int(ts, "playoff_seed"),
        }

    roster_teams = roster_root.findall("league/teams/team")
    n = len(roster_teams) or info["teams"] or 1
    if not roster_teams:
        raise YahooError("That league has no teams yet.")

    known = {}                                   # player id -> player, from every roster
    team_players = {}
    for t in roster_teams:
        ps = [_player(p) for p in t.findall("roster/players/player")]
        team_players[_text(t, "team_key")] = ps
        known.update((p["ext_id"], p) for p in ps)

    picks = []
    for d in league.findall("draft_results/draft_result"):
        pkey, tkey, overall = _text(d, "player_key"), _text(d, "team_key"), _int(d, "pick")
        if not pkey or not tkey or not overall:
            continue                             # empty pick (draft not done yet)
        picks.append({"team_key": tkey, "ext_id": pkey.rsplit(".p.", 1)[-1], "overall": overall,
                      "round": _int(d, "round"), "cost": _int(d, "cost")})
    missing = {p["ext_id"] for p in picks if p["ext_id"] not in known}
    if missing:
        known.update(_lookup_players(token, league_key, missing))

    drafts = {}
    for p in picks:
        pl = known.get(p["ext_id"]) or {}
        drafts.setdefault(p["team_key"], []).append({
            "team_id": team_number(p["team_key"]),
            "ext_id": p["ext_id"],
            "name": pl.get("name"),              # None = look it up later from player_id_map
            "position": pl.get("position") or "",
            "overall": p["overall"],
            "round": p["round"],
            "round_pick": ((p["overall"] - 1) % n) + 1,
            "bid": p["cost"] or None,            # auction drafts
            "keeper": False,
        })

    teams = []
    for t in roster_teams:
        tkey = _text(t, "team_key")
        by_player = {d["ext_id"]: d for d in drafts.get(tkey, [])}
        rec = standings.get(tkey, {})
        teams.append({
            "team_id": team_number(tkey),
            "name": (_text(t, "name") or "Team {}".format(team_number(tkey)))[:100],
            "abbrev": "",
            "owners": ", ".join(m.text.strip() for m in t.findall("managers/manager/nickname")
                                if m.text and m.text.strip() != "--hidden--"),
            "mine": _text(t, "is_owned_by_current_login") == "1",
            "players": [{"ext_id": p["ext_id"], "name": p["name"], "position": p["position"],
                         "draft_round": by_player[p["ext_id"]]["round"] if p["ext_id"] in by_player else None,
                         "draft_pick": by_player[p["ext_id"]]["overall"] if p["ext_id"] in by_player else None}
                        for p in team_players.get(tkey, [])],
            "draft": sorted(drafts.get(tkey, []), key=lambda d: d["overall"]),
            "record": {k: rec.get(k) for k in ("wins", "losses", "ties", "points_for", "points_against")},
            "_rank": rec.get("rank"), "_seed": rec.get("seed"),
        })

    # Seeds: Yahoo gives playoff teams theirs; everyone else follows in standings order.
    # Once the season is over, Yahoo's standings rank is the final finish (playoffs included).
    has_games = any((t["record"]["wins"] or 0) + (t["record"]["losses"] or 0) + (t["record"]["ties"] or 0)
                    for t in teams)
    seeded = sorted(teams, key=lambda t: (t["_seed"] is None, t["_seed"] or 0,
                                          -(t["record"]["wins"] or 0) - 0.5 * (t["record"]["ties"] or 0),
                                          -(t["record"]["points_for"] or 0)))
    for seed, t in enumerate(seeded, 1):
        t["record"]["playoff_seed"] = (t["_seed"] or seed) if has_games else None
        t["record"]["final_rank"] = t["_rank"] if info["finished"] else None
        del t["_rank"], t["_seed"]
    add_points_ranks(teams)
    teams.sort(key=lambda t: t["name"].lower())

    return {
        "league_id": league_key,
        "season": info["season"],
        "league_name": info["name"][:100],
        "scoring_format": info["scoring_format"],
        "teams": teams,
        "draft": sorted((d for ds in drafts.values() for d in ds), key=lambda d: d["overall"]),
    }


# ---------------------------------------------------------------- week by week
def _slots_for(player, slot_names):
    """Lineup slots a player could have started in, from Yahoo's eligible positions."""
    pos = {"D/ST": "DEF"}.get(player["position"], player["position"])
    elig = player["eligible"] | {pos}
    return {s for s in slot_names if s in elig or (FLEX_SLOTS.get(s, set()) & elig)}


def fetch_weekly(token, league_key):
    """
    Every team's score in every finished regular-season week, plus each team's players and their
    points that week (for the best-possible-lineup calculation). Same shape as espn.fetch_weekly().
    """
    league_key = check_league_key(league_key)
    info = _settings(_get(token, "/league/{};out=settings".format(league_key)))
    last = info["last_regular"] if info["finished"] else min(info["last_regular"], info["current_week"])
    weeks = list(range(info["start_week"], last + 1))

    def scoreboard(week):
        root = _get(token, "/league/{}/scoreboard;week={}".format(league_key, week))
        games = []
        for m in root.iter("matchup"):
            if _text(m, "status") != "postevent" or _text(m, "is_playoffs") == "1":
                continue                          # not finished yet, or a playoff game
            sides = [(_text(t, "team_key"), _float(t, "team_points/total")) for t in m.findall("teams/team")]
            games.append(sides)
        return week, games

    def lineups(week):
        """Every team's players and their points that week: {team_id: [players]}."""
        path = "/league/{k}/teams/roster;week={w}/players/stats;type=week;week={w}".format(k=league_key, w=week)
        try:
            root = _get(token, path)
        except NeedsSignIn:
            raise
        except YahooError:
            return week, {}                       # best possible lineup is a bonus
        out = {}
        for t in root.iter("team"):
            ps = []
            for p in t.findall("roster/players/player"):
                pl = _player(p)
                ps.append({"ext_id": pl["ext_id"], "points": pl["points"] or 0.0,
                           "slots": _slots_for(pl, info["slots"])})
            if ps:
                out[team_number(_text(t, "team_key"))] = ps
        return week, out

    with ThreadPoolExecutor(max_workers=4) as pool:
        boards = dict(pool.map(scoreboard, weeks))
        played = [w for w in weeks if boards.get(w)]
        players = dict(pool.map(lineups, played))

    rows = []
    for week in played:
        for sides in boards[week]:
            for i, (tkey, pts) in enumerate(sides):
                if not tkey or pts is None:
                    continue
                opp = next((k for j, (k, _) in enumerate(sides) if j != i), None)
                tid = team_number(tkey)
                rows.append({"week": week, "team_id": tid, "points": pts,
                             "opponent_id": team_number(opp) if opp else None,
                             "players": players.get(week, {}).get(tid)})
    return {"slots": info["slots"], "weeks": rows}

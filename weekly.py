"""
Week-by-week scores for imported leagues, and each team's best possible lineup.

espn.fetch_weekly() and sleeper.fetch_weekly() both return:
  {"slots": {slot: count, ...},            # starting lineup, e.g. {"QB": 1, "RB": 2, "FLEX": 1, ...}
   "weeks": [{"week", "team_id", "points", "opponent_id",
              "players": [{"ext_id", "points", "slots": set of slots the player may fill or None}]}]}
Sleeper doesn't say which slots a player can fill, so the import fills those in from each
player's position (sleeper_slots) before calling best_lineup().

Only the standard library is used, so it runs on the server's Python 3.6.
"""

# Sleeper lineup slot -> positions allowed in it
SLEEPER_SLOT_POSITIONS = {
    "QB": {"QB"}, "RB": {"RB"}, "WR": {"WR"}, "TE": {"TE"}, "K": {"K"}, "DEF": {"D/ST"},
    "FLEX": {"RB", "WR", "TE"},
    "WRRB_FLEX": {"RB", "WR"},
    "REC_FLEX": {"WR", "TE"},
    "SUPER_FLEX": {"QB", "RB", "WR", "TE"},
    # defensive players (IDP): we don't track their positions, so these slots stay empty
    "DL": set(), "LB": set(), "DB": set(), "IDP_FLEX": set(),
}
SLEEPER_BENCH = {"BN", "IR", "TAXI"}


def sleeper_slots(position, slot_names):
    """The Sleeper lineup slots a player at this position can start in."""
    return {s for s in slot_names if position in SLEEPER_SLOT_POSITIONS.get(s, ())}


def best_lineup(slots, players):
    """
    Most points a team could have scored this week with its best possible starting lineup.

    slots:   {slot: number of starters in that slot}
    players: [{"points": float, "slots": set of slots the player is allowed to fill}]

    Exact answer by dynamic programming over "how many of each slot are still open". Rosters are
    small (about 15 players, 6-9 kinds of slots), so this is a few thousand states per team-week.
    A greedy pick can go wrong with flex spots (e.g. putting a WR in FLEX that was needed at WR).
    """
    kinds = sorted(s for s, n in slots.items() if n > 0)
    start = tuple(slots[k] for k in kinds)
    best = {start: 0.0}                       # open slots left -> most points so far
    for p in sorted(players, key=lambda p: -(p["points"] or 0)):
        pts = p["points"] or 0
        allowed = [i for i, k in enumerate(kinds) if k in (p["slots"] or ())]
        if pts <= 0 or not allowed:
            continue                          # never helps to start them
        nxt = dict(best)
        for state, total in best.items():
            for i in allowed:
                if state[i]:
                    s = state[:i] + (state[i] - 1,) + state[i + 1:]
                    if total + pts > nxt.get(s, -1):
                        nxt[s] = total + pts
        best = nxt
    return round(max(best.values()), 2)


def add_best_lineups(weekly):
    """Set "best_points" on every team-week. Never below what the team actually scored
    (covers players we couldn't place, such as defensive players in IDP leagues)."""
    for w in weekly["weeks"]:
        if w.get("players"):
            w["best_points"] = max(best_lineup(weekly["slots"], w["players"]), w["points"])
        else:
            w["best_points"] = None
    return weekly

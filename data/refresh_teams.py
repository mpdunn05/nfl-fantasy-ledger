"""
Refresh every imported team from the current season: roster, record, standings, draft and the
week-by-week scores. Run by cron every morning (see update_stats.sh); the team page's
"Refresh now" button does the same thing for one team.

Credentials come from what each team's owner saved:
  Sleeper / public ESPN leagues  - nothing needed
  Yahoo                          - the owner's Yahoo sign-in (yahoo_tokens)
  private ESPN leagues           - the owner's saved cookies (espn_credentials)
A team that can't be read keeps its old data, and the reason shows on its team page.

Usage:  ~/nd-venv/bin/python3 data/refresh_teams.py [team_id ...]
"""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import app as A   # noqa: E402  (loads .env and the database helpers)


def main(only_ids):
    season = A.espn.current_season()
    # Imported teams (not ones made by hand), grouped by league so each league downloads once.
    # Normally this season's teams; with team ids on the command line, just those teams.
    if only_ids:
        which, args = "team_id IN ({})".format(", ".join(["%s"] * len(only_ids))), only_ids
    else:
        which, args = "season = %s", [season]
    teams = A.query("""
        SELECT team_id, user_id, team_name, platform, season, external_league_id, external_team_id
        FROM fantasy_teams
        WHERE platform <> 'manual'
          AND external_league_id IS NOT NULL
          AND {}
        ORDER BY platform, external_league_id, team_id""".format(which), args)
    print("{} imported team(s) to refresh for {}".format(len(teams), season if not only_ids else "the given ids"))

    cache, ok, failed = {}, 0, 0
    for t in teams:
        cookies = A.saved_espn_cookies(t["user_id"]) if t["platform"] == "espn" else (None, None)
        start = time.time()
        try:
            res = A.sync_team(t["user_id"], t["platform"], t["external_league_id"], t["season"],
                              t["external_team_id"], cookies, cache=cache)
            ok += 1
            print("  ok    #{} {} ({}): {} players, weekly {} [{:.1f}s]".format(
                t["team_id"], t["team_name"], t["platform"], res["players"],
                "saved" if res["weekly_ok"] else "FAILED", time.time() - start))
        except A.espn.EspnError as e:
            failed += 1
            A.mark_sync_failed(t["team_id"], A.sync_error_message(t["platform"], e, cookies))
            print("  FAIL  #{} {} ({}): {}".format(t["team_id"], t["team_name"], t["platform"], e))
        except A.TeamNotInLeague:
            failed += 1
            A.mark_sync_failed(t["team_id"], "This team is no longer in that league.")
            print("  FAIL  #{} {}: team no longer in the league".format(t["team_id"], t["team_name"]))
        except Exception as e:          # keep going; one broken team shouldn't stop the rest
            failed += 1
            A.mark_sync_failed(t["team_id"], "Something went wrong on our side. Try Refresh now later.")
            print("  ERROR #{} {}: {!r}".format(t["team_id"], t["team_name"], e))
    print("done: {} updated, {} failed".format(ok, failed))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main([int(a) for a in sys.argv[1:] if a.isdigit()]))

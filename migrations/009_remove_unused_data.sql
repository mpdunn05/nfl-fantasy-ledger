-- Remove tables and columns the site never reads (December 2026 cleanup).
-- Everything here came from nflverse and can be downloaded again if a feature ever needs it.

-- Tables nothing on the site used (only counted on the home page)
DROP TABLE IF EXISTS player_week_expected;   -- expected fantasy points (only the deleted views read it)
DROP TABLE IF EXISTS nfl_games;              -- NFL schedule and scores
DROP TABLE IF EXISTS nfl_teams;              -- NFL team list

-- Raw stat lines: the site only uses fantasy points (plus field goals / extra points for kickers)
ALTER TABLE player_week_stats
  DROP COLUMN opponent_team,
  DROP COLUMN completions,
  DROP COLUMN attempts,
  DROP COLUMN passing_yards,
  DROP COLUMN passing_tds,
  DROP COLUMN passing_interceptions,
  DROP COLUMN carries,
  DROP COLUMN rushing_yards,
  DROP COLUMN rushing_tds,
  DROP COLUMN targets,
  DROP COLUMN receptions,
  DROP COLUMN receiving_yards,
  DROP COLUMN receiving_tds,
  DROP COLUMN fumbles_lost,
  DROP COLUMN fg_att;

ALTER TABLE nfl_players
  DROP COLUMN headshot_url,
  DROP COLUMN birth_date,
  DROP COLUMN rookie_season;

-- Draft info is shown from draft_picks, never from the roster
ALTER TABLE roster_entries
  DROP COLUMN draft_round,
  DROP COLUMN draft_pick;

-- Saved, never read
ALTER TABLE yahoo_tokens
  DROP COLUMN yahoo_guid,
  DROP COLUMN updated_at;

ALTER TABLE espn_credentials
  DROP COLUMN updated_at;

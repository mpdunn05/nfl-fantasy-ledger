-- Season results for imported fantasy teams (record, standings, points for/against),
-- shown in the summary at the top of a team page. Filled by the ESPN import.
-- Run once against an existing database:
--   mysql -u USER -p DBNAME < migrations/004_team_season_results.sql
-- Teams imported before this change need one re-import to fill these in.

ALTER TABLE fantasy_teams
  ADD COLUMN wins           TINYINT      NULL,
  ADD COLUMN losses         TINYINT      NULL,
  ADD COLUMN ties           TINYINT      NULL,
  ADD COLUMN points_for     DECIMAL(8,2) NULL,
  ADD COLUMN points_against DECIMAL(8,2) NULL,
  ADD COLUMN pf_rank        TINYINT      NULL,   -- 1 = most points scored in the league
  ADD COLUMN pa_rank        TINYINT      NULL,   -- 1 = most points scored against
  ADD COLUMN playoff_seed   TINYINT      NULL,   -- regular-season standing
  ADD COLUMN final_rank     TINYINT      NULL,   -- final finish after playoffs (NULL while the season is in progress)
  ADD COLUMN league_size    TINYINT      NULL;

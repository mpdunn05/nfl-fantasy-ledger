-- Week-by-week scores for every team in an imported league, used for the weekly chart,
-- league median/range, all-play record, luck and "points left on the bench" on team pages.
-- Stored per league (not per user team), so everyone who imports the same league shares the rows.
-- Run once against an existing database:
--   mysql -u USER -p DBNAME < migrations/005_league_week_scores.sql
-- Teams imported before this change need one re-import to fill it in.

CREATE TABLE IF NOT EXISTS league_week_scores (
  platform           ENUM('espn','yahoo','sleeper') NOT NULL,
  external_league_id VARCHAR(32)  NOT NULL,
  season             SMALLINT     NOT NULL,
  week               TINYINT      NOT NULL,
  external_team_id   VARCHAR(32)  NOT NULL,
  team_name          VARCHAR(100) NULL,
  points             DECIMAL(7,2) NOT NULL,
  opponent_team_id   VARCHAR(32)  NULL,          -- NULL = no matchup that week
  best_points        DECIMAL(7,2) NULL,          -- best possible lineup from that week's roster
  PRIMARY KEY (platform, external_league_id, season, external_team_id, week),
  KEY idx_league_week (platform, external_league_id, season, week)
);

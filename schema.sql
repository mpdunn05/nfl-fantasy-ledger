-- =====================================================================
-- NFL Fantasy Ledger: database schema (MySQL 8)
--
-- Builds every table the site uses. Run it once on an empty database:
--     mysql -u USER -p DBNAME < schema.sql
-- Changes made after the database was first built are also kept one at a
-- time in migrations/ (001, 002, ...); this file already includes all of them.
--
-- A few terms used below:
--   PRIMARY KEY  the column(s) that identify a row; no two rows can share it
--   FOREIGN KEY  a column that must match a row in another table
--   ON DELETE CASCADE  deleting the parent row also deletes these rows
--                      (e.g. deleting a team deletes its roster)
--   UNIQUE       no two rows can have the same value(s)
--   INDEX / KEY  makes searching on that column fast
--   NULL         the value can be left empty
-- =====================================================================


-- ---------------------------------------------------------------------
-- 1. Site tables: filled in by people using the site
-- ---------------------------------------------------------------------

-- One row per account
CREATE TABLE users (
  user_id       INT AUTO_INCREMENT PRIMARY KEY,
  username      VARCHAR(50)  NOT NULL UNIQUE,
  email         VARCHAR(255) NOT NULL UNIQUE,
  password_hash VARCHAR(255) NOT NULL,               -- never the password itself
  created_at    TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- One row per fantasy team. Teams are either made by hand on the site (platform = 'manual')
-- or imported from ESPN, Yahoo or Sleeper.
CREATE TABLE fantasy_teams (
  team_id        INT AUTO_INCREMENT PRIMARY KEY,
  user_id        INT          NOT NULL,              -- owner
  season         SMALLINT     NOT NULL,
  team_name      VARCHAR(100) NOT NULL,
  league_name    VARCHAR(100) NULL,
  scoring_format ENUM('standard','half_ppr','ppr') NOT NULL DEFAULT 'ppr',
  created_at     TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,

  -- Where an imported team came from, so importing it again updates this row
  platform           ENUM('manual','espn','yahoo','sleeper') NOT NULL DEFAULT 'manual',
  external_league_id VARCHAR(32) NULL,               -- the league's id on that platform
  external_team_id   VARCHAR(32) NULL,               -- the team's id within that league

  -- Season results for imported teams (shown at the top of the team page)
  wins           TINYINT      NULL,
  losses         TINYINT      NULL,
  ties           TINYINT      NULL,
  points_for     DECIMAL(8,2) NULL,
  points_against DECIMAL(8,2) NULL,
  pf_rank        TINYINT      NULL,                  -- 1 = most points scored in the league
  pa_rank        TINYINT      NULL,                  -- 1 = most points scored against
  playoff_seed   TINYINT      NULL,                  -- regular-season standing
  final_rank     TINYINT      NULL,                  -- finish after the playoffs (NULL until they end)
  league_size    TINYINT      NULL,

  -- Imported teams refresh every morning (data/refresh_teams.py) and with the Refresh now button
  last_synced_at DATETIME     NULL,
  sync_error     VARCHAR(255) NULL,                  -- why the last refresh failed, if it did

  CONSTRAINT fk_team_user FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE,
  CONSTRAINT uq_team UNIQUE (user_id, season, team_name),
  CONSTRAINT uq_external_team UNIQUE (user_id, platform, season, external_league_id, external_team_id)
);


-- ---------------------------------------------------------------------
-- 2. NFL data: loaded from nflverse every morning by data/update_stats.sh
-- ---------------------------------------------------------------------

-- One row per NFL team, including old abbreviations (OAK, SD, STL, ...)
CREATE TABLE nfl_teams (
  team_abbr     VARCHAR(5)   PRIMARY KEY,           -- e.g. 'KC'
  team_name     VARCHAR(50)  NULL,
  team_nick     VARCHAR(30)  NULL,
  conference    VARCHAR(5)   NULL,
  division      VARCHAR(20)  NULL,
  primary_color VARCHAR(10)  NULL,
  logo_url      VARCHAR(255) NULL
);

-- One row per NFL game
CREATE TABLE nfl_games (
  game_id    VARCHAR(20) PRIMARY KEY,               -- e.g. '2025_01_DAL_PHI'
  season     SMALLINT    NOT NULL,
  game_type  VARCHAR(5)  NULL,                      -- REG, WC, DIV, CON, SB
  week       TINYINT     NULL,
  gameday    DATE        NULL,
  away_team  VARCHAR(5)  NOT NULL,
  home_team  VARCHAR(5)  NOT NULL,
  away_score SMALLINT    NULL,                      -- NULL until the game is played
  home_score SMALLINT    NULL,
  overtime   TINYINT     NULL,
  stadium    VARCHAR(80) NULL,
  roof       VARCHAR(15) NULL,
  surface    VARCHAR(20) NULL,
  FOREIGN KEY (away_team) REFERENCES nfl_teams(team_abbr) ON UPDATE CASCADE,
  FOREIGN KEY (home_team) REFERENCES nfl_teams(team_abbr) ON UPDATE CASCADE
);

-- One row per NFL player
CREATE TABLE nfl_players (
  player_id     VARCHAR(12)  PRIMARY KEY,           -- nflverse gsis_id, e.g. '00-0033873'
  full_name     VARCHAR(100) NOT NULL,
  position      VARCHAR(5)   NULL,
  latest_team   VARCHAR(5)   NULL,
  headshot_url  VARCHAR(255) NULL,
  birth_date    DATE         NULL,
  rookie_season SMALLINT     NULL,
  last_season   SMALLINT     NULL,
  INDEX idx_player_name (full_name),
  INDEX idx_player_pos (position)
);

-- One row per player per game: their stats and fantasy points that week
CREATE TABLE player_week_stats (
  player_id         VARCHAR(12)  NOT NULL,
  season            SMALLINT     NOT NULL,
  week              TINYINT      NOT NULL,
  season_type       ENUM('REG','POST') NOT NULL,    -- regular season or playoffs
  team              VARCHAR(5)   NULL,
  opponent_team     VARCHAR(5)   NULL,
  completions       SMALLINT NULL,
  attempts          SMALLINT NULL,
  passing_yards     SMALLINT NULL,
  passing_tds       TINYINT  NULL,
  passing_interceptions TINYINT NULL,
  carries           SMALLINT NULL,
  rushing_yards     SMALLINT NULL,
  rushing_tds       TINYINT  NULL,
  targets           SMALLINT NULL,
  receptions        SMALLINT NULL,
  receiving_yards   SMALLINT NULL,
  receiving_tds     TINYINT  NULL,
  fumbles_lost      TINYINT  NULL,
  fg_made           TINYINT  NULL,
  fg_att            TINYINT  NULL,
  pat_made          TINYINT  NULL,
  fantasy_points     DECIMAL(6,2) NULL,             -- standard scoring
  fantasy_points_ppr DECIMAL(6,2) NULL,             -- full PPR (1 point per catch); half PPR is the average of the two
  PRIMARY KEY (player_id, season, week, season_type),
  INDEX idx_stats_season_week (season, week),
  CONSTRAINT fk_stats_player FOREIGN KEY (player_id) REFERENCES nfl_players(player_id)
);

-- One row per player per week: how many fantasy points a typical player would score with the
-- same opportunities (targets, carries, field position). From nflverse's ffopportunity model.
CREATE TABLE player_week_expected (
  player_id              VARCHAR(12)  NOT NULL,
  season                 SMALLINT     NOT NULL,
  week                   TINYINT      NOT NULL,
  team                   VARCHAR(5)   NULL,
  expected_points        DECIMAL(7,3) NULL,
  actual_points_model    DECIMAL(7,3) NULL,         -- actual points, scored the same way as the model
  points_diff            DECIMAL(7,3) NULL,         -- actual - expected
  pass_points_exp        DECIMAL(7,3) NULL,
  rush_points_exp        DECIMAL(7,3) NULL,
  rec_points_exp         DECIMAL(7,3) NULL,
  PRIMARY KEY (player_id, season, week),
  CONSTRAINT fk_exp_player FOREIGN KEY (player_id) REFERENCES nfl_players(player_id)
);

-- Links each fantasy platform's player ids to our player_id (loaded by data/load_playerids.py).
-- This is how an imported ESPN/Yahoo/Sleeper roster is matched to players in nfl_players.
CREATE TABLE player_id_map (
  gsis_id    VARCHAR(12)  PRIMARY KEY,              -- same as nfl_players.player_id
  espn_id    INT          NULL,
  yahoo_id   INT          NULL,
  sleeper_id VARCHAR(16)  NULL,
  name       VARCHAR(100) NULL,
  position   VARCHAR(5)   NULL,
  INDEX idx_map_espn (espn_id),
  INDEX idx_map_yahoo (yahoo_id),
  INDEX idx_map_sleeper (sleeper_id)
);


-- ---------------------------------------------------------------------
-- 3. What's on each fantasy team
-- ---------------------------------------------------------------------

-- One row per player on a fantasy team's roster
CREATE TABLE roster_entries (
  roster_entry_id INT AUTO_INCREMENT PRIMARY KEY,
  team_id         INT         NOT NULL,
  player_id       VARCHAR(12) NOT NULL,
  draft_round     TINYINT     NULL,                 -- NULL if the player wasn't drafted (picked up later)
  draft_pick      SMALLINT    NULL,
  CONSTRAINT fk_roster_team   FOREIGN KEY (team_id)   REFERENCES fantasy_teams(team_id) ON DELETE CASCADE,
  CONSTRAINT fk_roster_player FOREIGN KEY (player_id) REFERENCES nfl_players(player_id),
  CONSTRAINT uq_roster UNIQUE (team_id, player_id)  -- a player can only be on a team once
);

-- One row per draft pick an imported team made, including players later traded or dropped
CREATE TABLE draft_picks (
  team_id        INT          NOT NULL,
  overall_pick   SMALLINT     NOT NULL,             -- 1 = first pick of the draft
  draft_round    TINYINT      NULL,
  round_pick     TINYINT      NULL,                 -- pick number within the round
  bid_amount     SMALLINT     NULL,                 -- auction drafts only
  keeper         BOOLEAN      NOT NULL DEFAULT FALSE,
  player_id      VARCHAR(12)  NULL,                 -- NULL when the player isn't in nfl_players (e.g. D/ST)
  player_name    VARCHAR(100) NOT NULL,
  position       VARCHAR(5)   NULL,
  pos_draft_rank SMALLINT     NULL,                 -- order taken at this position league-wide (5 = 5th RB drafted)
  PRIMARY KEY (team_id, overall_pick),
  CONSTRAINT fk_draft_team   FOREIGN KEY (team_id)   REFERENCES fantasy_teams(team_id) ON DELETE CASCADE,
  CONSTRAINT fk_draft_player FOREIGN KEY (player_id) REFERENCES nfl_players(player_id)
);

-- One row per team per week in an imported league: its score, its opponent and its best possible
-- lineup. Used for the weekly chart, all-play record, luck and bench points. Rows belong to the
-- league (not one user), so everyone who imports the same league shares them.
CREATE TABLE league_week_scores (
  platform           ENUM('espn','yahoo','sleeper') NOT NULL,
  external_league_id VARCHAR(32)  NOT NULL,
  season             SMALLINT     NOT NULL,
  week               TINYINT      NOT NULL,
  external_team_id   VARCHAR(32)  NOT NULL,
  team_name          VARCHAR(100) NULL,
  points             DECIMAL(7,2) NOT NULL,
  opponent_team_id   VARCHAR(32)  NULL,             -- NULL = no game that week
  best_points        DECIMAL(7,2) NULL,             -- best possible lineup from that week's roster
  PRIMARY KEY (platform, external_league_id, season, external_team_id, week),
  KEY idx_league_week (platform, external_league_id, season, week)
);


-- ---------------------------------------------------------------------
-- 4. Saved sign-ins, so imported teams can refresh on their own
-- ---------------------------------------------------------------------

-- A user's Yahoo sign-in (Yahoo requires each user to sign in with Yahoo to read their leagues).
-- "Disconnect Yahoo" deletes the row.
CREATE TABLE yahoo_tokens (
  user_id        INT          NOT NULL PRIMARY KEY,
  access_token   TEXT         NOT NULL,             -- works for one hour
  refresh_token  VARCHAR(512) NOT NULL,             -- trades for a new access token
  expires_at     DATETIME     NOT NULL,
  yahoo_guid     VARCHAR(64)  NULL,
  updated_at     TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  CONSTRAINT fk_yahoo_tokens_user FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
);

-- A user's ESPN browser cookies, saved only if they ticked "Keep my team updated" (private ESPN
-- leagues can't be read without them). "Delete my saved ESPN cookies" deletes the row.
CREATE TABLE espn_credentials (
  user_id     INT          NOT NULL PRIMARY KEY,
  espn_s2     TEXT         NOT NULL,
  swid        VARCHAR(64)  NOT NULL,
  updated_at  TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  CONSTRAINT fk_espn_credentials_user FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
);

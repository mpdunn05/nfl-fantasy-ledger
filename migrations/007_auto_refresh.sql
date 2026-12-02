-- Keep imported teams up to date on their own (nightly refresh + a "Refresh now" button).

-- When each imported team was last refreshed from its platform, and why the last try failed (if it did)
ALTER TABLE fantasy_teams
  ADD COLUMN last_synced_at DATETIME     NULL,
  ADD COLUMN sync_error     VARCHAR(255) NULL;

-- ESPN private leagues can only be read with the user's espn_s2 + SWID browser cookies.
-- Users who tick "Keep my team updated" on the import page have them saved here so the
-- nightly refresh can read their league. "Forget" deletes the row; deleting the user does too.
CREATE TABLE IF NOT EXISTS espn_credentials (
  user_id     INT          NOT NULL PRIMARY KEY,
  espn_s2     TEXT         NOT NULL,
  swid        VARCHAR(64)  NOT NULL,
  updated_at  TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  CONSTRAINT fk_espn_credentials_user FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
);

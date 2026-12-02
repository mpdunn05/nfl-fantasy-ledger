-- Yahoo sign-in for league imports. Yahoo's API needs each user to sign in with Yahoo (OAuth 2.0);
-- we keep their token so they can re-import without signing in again. One row per user;
-- "Disconnect Yahoo" deletes it, and deleting the user deletes it too.
CREATE TABLE IF NOT EXISTS yahoo_tokens (
  user_id        INT          NOT NULL PRIMARY KEY,
  access_token   TEXT         NOT NULL,       -- good for one hour
  refresh_token  VARCHAR(512) NOT NULL,       -- trades for a new access token
  expires_at     DATETIME     NOT NULL,
  yahoo_guid     VARCHAR(64)  NULL,
  updated_at     TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  CONSTRAINT fk_yahoo_tokens_user FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
);

-- The views v_roster_weekly and v_roster_season were never used by the site
-- (the team page calculates roster points in app.py), so they are removed.
DROP VIEW IF EXISTS v_roster_season;
DROP VIEW IF EXISTS v_roster_weekly;

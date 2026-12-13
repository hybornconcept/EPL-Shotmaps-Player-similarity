-- inputs: raw_understat_rosters, matches, teams
-- outputs: player_matches
CREATE OR REPLACE TABLE player_matches AS
WITH dedup AS (
    SELECT *
    FROM raw_understat_rosters
    QUALIFY ROW_NUMBER() OVER (PARTITION BY match_id, player_id ORDER BY fetched_at DESC) = 1
)
SELECT
    CAST(d.player_id AS VARCHAR) AS player_id,
    CAST(d.player AS VARCHAR) AS player_name,
    CAST(d.match_id AS VARCHAR) AS match_id,
    CAST(d.league AS VARCHAR) AS league,
    CAST(d.season AS BIGINT) AS season,
    COALESCE(m.match_date, CAST(d.match_date AS DATE)) AS match_date,
    COALESCE(t.team_id, LOWER(REPLACE(TRIM(CAST(d.team_name AS VARCHAR)), ' ', '_'))) AS team_id,
    CAST(d.minutes AS BIGINT) AS minutes,
    NULLIF(CAST(d.position AS VARCHAR), '') AS position,
    CAST(d.own_goals AS BIGINT) AS own_goals
FROM dedup d
LEFT JOIN matches m ON CAST(d.match_id AS VARCHAR) = m.match_id
LEFT JOIN teams t ON LOWER(TRIM(CAST(d.team_name AS VARCHAR))) IN (LOWER(t.understat_name), LOWER(t.team_name));

-- inputs: raw_understat_matches, teams
-- outputs: matches
CREATE OR REPLACE TABLE matches AS
WITH dedup AS (
    SELECT *
    FROM raw_understat_matches
    QUALIFY ROW_NUMBER() OVER (PARTITION BY match_id ORDER BY fetched_at DESC) = 1
)
SELECT
    CAST(d.match_id AS VARCHAR) AS match_id,
    CAST(d.league AS VARCHAR) AS league,
    CAST(d.season AS BIGINT) AS season,
    CAST(d.match_date AS DATE) AS match_date,
    COALESCE(th.team_id, LOWER(REPLACE(TRIM(CAST(d.home_team AS VARCHAR)), ' ', '_'))) AS home_team_id,
    COALESCE(ta.team_id, LOWER(REPLACE(TRIM(CAST(d.away_team AS VARCHAR)), ' ', '_'))) AS away_team_id,
    CAST(d.home_goals AS BIGINT) AS home_goals,
    CAST(d.away_goals AS BIGINT) AS away_goals,
    CAST(d.home_xg AS DOUBLE) AS home_xg,
    CAST(d.away_xg AS DOUBLE) AS away_xg,
    CAST(d.is_finished AS BOOLEAN) AS is_finished,
    CAST(d.fetched_at AS TIMESTAMP) AS fetched_at
FROM dedup d
LEFT JOIN teams th
    ON LOWER(TRIM(CAST(d.home_team AS VARCHAR))) IN (LOWER(th.understat_name), LOWER(th.team_name))
LEFT JOIN teams ta
    ON LOWER(TRIM(CAST(d.away_team AS VARCHAR))) IN (LOWER(ta.understat_name), LOWER(ta.team_name));

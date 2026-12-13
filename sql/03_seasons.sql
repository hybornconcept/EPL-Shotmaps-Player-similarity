-- inputs: matches
-- outputs: seasons
CREATE OR REPLACE TABLE seasons AS
WITH bounds AS (
    SELECT
        league,
        season,
        MIN(match_date) AS start_date,
        MAX(match_date) AS end_date
    FROM matches
    GROUP BY league, season
),
max_s AS (
    SELECT MAX(season) AS latest_season FROM bounds
)
SELECT
    b.league,
    b.season,
    CONCAT(CAST(b.season AS VARCHAR), '/', LPAD(CAST((b.season + 1) % 100 AS VARCHAR), 2, '0')) AS season_label,
    b.start_date,
    b.end_date,
    (b.season = m.latest_season) AS is_current
FROM bounds b
CROSS JOIN max_s m;

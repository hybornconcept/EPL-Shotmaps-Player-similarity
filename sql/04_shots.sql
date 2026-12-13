-- inputs: raw_understat_shots, matches, teams, seasons
-- outputs: shots
CREATE OR REPLACE TABLE shots AS
WITH dedup AS (
    SELECT *
    FROM raw_understat_shots
    QUALIFY ROW_NUMBER() OVER (PARTITION BY shot_id ORDER BY fetched_at DESC) = 1
),
coords AS (
    SELECT
        d.*,
        LEAST(GREATEST(CAST(d.x_norm AS DOUBLE), 0.0), 1.0) AS x_clamped,
        LEAST(GREATEST(CAST(d.y_norm AS DOUBLE), 0.0), 1.0) AS y_clamped
    FROM dedup d
)
SELECT
    CAST(c.shot_id AS VARCHAR) AS shot_id,
    CAST(c.league AS VARCHAR) AS league,
    CAST(c.season AS BIGINT) AS season,
    COALESCE(
        ds.season_label,
        CONCAT(CAST(c.season AS VARCHAR), '/', LPAD(CAST((CAST(c.season AS BIGINT) + 1) % 100 AS VARCHAR), 2, '0'))
    ) AS season_label,
    CAST(c.match_id AS VARCHAR) AS match_id,
    COALESCE(m.match_date, CAST(c.match_date AS DATE)) AS match_date,
    CAST(c.minute AS BIGINT) AS minute,
    (CAST(c.h_a AS VARCHAR) = 'h') AS is_home,
    CASE WHEN CAST(c.h_a AS VARCHAR) = 'h'
        THEN COALESCE(th.team_id, LOWER(REPLACE(TRIM(CAST(c.h_team AS VARCHAR)), ' ', '_')))
        ELSE COALESCE(ta.team_id, LOWER(REPLACE(TRIM(CAST(c.a_team AS VARCHAR)), ' ', '_')))
    END AS team_id,
    CASE WHEN CAST(c.h_a AS VARCHAR) = 'h'
        THEN COALESCE(th.team_name, CAST(c.h_team AS VARCHAR))
        ELSE COALESCE(ta.team_name, CAST(c.a_team AS VARCHAR))
    END AS team_name,
    CASE WHEN CAST(c.h_a AS VARCHAR) = 'h'
        THEN COALESCE(th.initials, UPPER(SUBSTRING(CAST(c.h_team AS VARCHAR), 1, 3)))
        ELSE COALESCE(ta.initials, UPPER(SUBSTRING(CAST(c.a_team AS VARCHAR), 1, 3)))
    END AS team_initials,
    CASE WHEN CAST(c.h_a AS VARCHAR) = 'h'
        THEN COALESCE(th.primary_color, '#6C757D')
        ELSE COALESCE(ta.primary_color, '#6C757D')
    END AS team_color,
    CASE WHEN CAST(c.h_a AS VARCHAR) = 'h'
        THEN COALESCE(ta.team_id, LOWER(REPLACE(TRIM(CAST(c.a_team AS VARCHAR)), ' ', '_')))
        ELSE COALESCE(th.team_id, LOWER(REPLACE(TRIM(CAST(c.h_team AS VARCHAR)), ' ', '_')))
    END AS opponent_team_id,
    CASE WHEN CAST(c.h_a AS VARCHAR) = 'h'
        THEN COALESCE(ta.team_name, CAST(c.a_team AS VARCHAR))
        ELSE COALESCE(th.team_name, CAST(c.h_team AS VARCHAR))
    END AS opponent_team_name,
    CAST(c.player_id AS VARCHAR) AS player_id,
    CAST(c.player AS VARCHAR) AS player_name,
    NULLIF(CAST(c.player_assisted AS VARCHAR), '') AS assisted_by_player_name,
    c.x_clamped AS x_norm,
    c.y_clamped AS y_norm,
    c.x_clamped * 120.0 AS x_yards,
    c.y_clamped * 80.0 AS y_yards,
    SQRT(POWER(120.0 - c.x_clamped * 120.0, 2) + POWER(40.0 - c.y_clamped * 80.0, 2)) AS distance_yards,
    LEAST(GREATEST(CAST(c.xg AS DOUBLE), 0.0), 1.0) AS xg,
    CAST(c.result AS VARCHAR) AS result,
    (CAST(c.result AS VARCHAR) = 'Goal') AS is_goal,
    CAST(c.situation AS VARCHAR) AS situation,
    CASE CAST(c.shot_type AS VARCHAR)
        WHEN 'RightFoot' THEN 'Right Foot'
        WHEN 'LeftFoot' THEN 'Left Foot'
        WHEN 'Head' THEN 'Head'
        ELSE 'Other'
    END AS body_part,
    (LOWER(CAST(c.situation AS VARCHAR)) = 'penalty') AS is_penalty,
    (LOWER(CAST(c.result AS VARCHAR)) IN ('owngoal', 'own_goal', 'own goal')) AS is_own_goal,
    NULLIF(CAST(c.last_action AS VARCHAR), '') AS last_action
FROM coords c
LEFT JOIN matches m ON CAST(c.match_id AS VARCHAR) = m.match_id
LEFT JOIN teams th ON LOWER(TRIM(CAST(c.h_team AS VARCHAR))) IN (LOWER(th.understat_name), LOWER(th.team_name))
LEFT JOIN teams ta ON LOWER(TRIM(CAST(c.a_team AS VARCHAR))) IN (LOWER(ta.understat_name), LOWER(ta.team_name))
LEFT JOIN seasons ds ON CAST(c.league AS VARCHAR) = ds.league AND CAST(c.season AS BIGINT) = ds.season;

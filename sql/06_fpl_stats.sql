-- inputs: raw_fpl_core_stats, raw_fpl_players, teams
-- outputs: fpl_stats
CREATE OR REPLACE TABLE fpl_stats AS
WITH dedup_stats AS (
    SELECT *
    FROM raw_fpl_core_stats
    QUALIFY ROW_NUMBER() OVER (PARTITION BY season, fpl_player_id, match_id ORDER BY fetched_at DESC) = 1
),
dedup_players AS (
    SELECT *
    FROM raw_fpl_players
    QUALIFY ROW_NUMBER() OVER (PARTITION BY season, fpl_player_id ORDER BY fetched_at DESC) = 1
)
SELECT
    CAST(s.fpl_player_id AS VARCHAR) AS fpl_player_id,
    COALESCE(CAST(p.player_name AS VARCHAR), CONCAT('Player ', CAST(s.fpl_player_id AS VARCHAR))) AS player_name,
    CAST(s.match_id AS VARCHAR) AS match_id,
    CAST(s.league AS VARCHAR) AS league,
    CAST(s.season AS BIGINT) AS season,
    CAST(s.gameweek AS BIGINT) AS gameweek,
    COALESCE(t.team_id, LOWER(REPLACE(TRIM(COALESCE(CAST(p.team_name AS VARCHAR), 'unknown')), ' ', '_'))) AS team_id,
    COALESCE(CAST(p.position_group AS VARCHAR), 'MID') AS position_group,
    CAST(s.minutes_played AS BIGINT) AS minutes_played,
    CAST(s.accurate_passes AS DOUBLE) AS accurate_passes,
    CAST(s.accurate_passes_pct AS DOUBLE) AS accurate_passes_pct,
    CAST(s.final_third_passes AS DOUBLE) AS final_third_passes,
    CAST(s.accurate_long_balls AS DOUBLE) AS accurate_long_balls,
    CAST(s.chances_created AS DOUBLE) AS chances_created,
    CAST(s.xa AS DOUBLE) AS xa,
    CAST(s.successful_dribbles AS DOUBLE) AS successful_dribbles,
    CAST(s.touches_opposition_box AS DOUBLE) AS touches_opposition_box,
    CAST(s.accurate_crosses AS DOUBLE) AS accurate_crosses,
    CAST(s.xg AS DOUBLE) AS xg,
    CAST(s.total_shots AS DOUBLE) AS total_shots,
    CAST(s.shots_on_target AS DOUBLE) AS shots_on_target,
    CAST(s.xgot AS DOUBLE) AS xgot,
    CAST(s.tackles_won AS DOUBLE) AS tackles_won,
    CAST(s.interceptions AS DOUBLE) AS interceptions,
    CAST(s.blocks AS DOUBLE) AS blocks,
    CAST(s.clearances AS DOUBLE) AS clearances,
    CAST(s.recoveries AS DOUBLE) AS recoveries,
    CAST(s.duels_won AS DOUBLE) AS duels_won
FROM dedup_stats s
LEFT JOIN dedup_players p
    ON CAST(s.season AS BIGINT) = CAST(p.season AS BIGINT)
    AND CAST(s.fpl_player_id AS VARCHAR) = CAST(p.fpl_player_id AS VARCHAR)
LEFT JOIN teams t
    ON LOWER(TRIM(COALESCE(CAST(p.team_name AS VARCHAR), '')))
    IN (LOWER(t.team_name), LOWER(t.fpl_short), LOWER(t.understat_name));

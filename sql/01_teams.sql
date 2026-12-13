-- inputs: seed_teams
-- outputs: teams
CREATE OR REPLACE TABLE teams AS
SELECT
    CAST(team_key AS VARCHAR) AS team_id,
    CAST(canonical_name AS VARCHAR) AS team_name,
    CAST(initials AS VARCHAR) AS initials,
    CAST(primary_color AS VARCHAR) AS primary_color,
    CAST(secondary_color AS VARCHAR) AS secondary_color,
    CAST(understat_name AS VARCHAR) AS understat_name,
    CAST(fpl_short AS VARCHAR) AS fpl_short
FROM seed_teams;

"""ETL transformation functions and Parquet pipeline builder."""

from shotlab.transform.coordinates import add_yard_coordinates, shot_distance_yards, to_yards
from shotlab.transform.etl import TransformSummary, run_transform, seed_demo_raw, write_parquet
from shotlab.transform.features import compute_per90_features, winsorize_and_zscore
from shotlab.transform.scoring import compute_group_scores, compute_score_delta
from shotlab.transform.shots import (
    ShootingSummary,
    compute_player_shooting_summary,
    is_own_goal_result,
    is_penalty_shot,
    map_body_part,
    per_90,
)
from shotlab.transform.similarity import compute_similarity_and_scores

__all__ = [
    "ShootingSummary",
    "TransformSummary",
    "add_yard_coordinates",
    "compute_group_scores",
    "compute_per90_features",
    "compute_player_shooting_summary",
    "compute_score_delta",
    "compute_similarity_and_scores",
    "is_own_goal_result",
    "is_penalty_shot",
    "map_body_part",
    "per_90",
    "run_transform",
    "seed_demo_raw",
    "shot_distance_yards",
    "to_yards",
    "winsorize_and_zscore",
    "write_parquet",
]

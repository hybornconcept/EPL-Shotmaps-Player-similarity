"""Pure shot standardization and summary statistics shared by ETL and Streamlit."""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

BODY_PART_MAP: dict[str, str] = {
    "RightFoot": "Right Foot",
    "Right Foot": "Right Foot",
    "LeftFoot": "Left Foot",
    "Left Foot": "Left Foot",
    "Head": "Head",
    "Other": "Other",
    "OtherBodyPart": "Other",
}


def map_body_part(raw: str | None) -> str:
    """Map upstream shotType string to standardized body part label."""
    if not raw:
        return "Other"
    return BODY_PART_MAP.get(raw.strip(), "Other")


def is_penalty_shot(situation: str | None) -> bool:
    """Return True if shot situation indicates a penalty kick."""
    return (situation or "").strip().lower() == "penalty"


def is_own_goal_result(result: str | None) -> bool:
    """Return True if shot result indicates an own goal."""
    return (result or "").strip().lower() in {"owngoal", "own_goal", "own goal"}


def per_90(value: float, minutes: int | float) -> float | None:
    """Return per-90 rate, or None when minutes <= 0."""
    if minutes <= 0:
        return None
    return (float(value) / float(minutes)) * 90.0


@dataclass(frozen=True, slots=True)
class ShootingSummary:
    """Canonical shooting summary stats for a player/filter selection."""

    shots: int
    goals: int
    xg: float
    xg_per_shot: float | None
    goals_per_90: float | None
    xg_per_90: float | None
    avg_distance_yards: float | None
    right_foot_shots: int
    left_foot_shots: int
    head_shots: int
    other_shots: int
    minutes: int


def compute_player_shooting_summary(
    shots_df: pd.DataFrame,
    minutes: int,
    exclude_penalties: bool = False,
) -> ShootingSummary:
    """Compute canonical shooting stats from shots DataFrame and minutes played."""
    if shots_df.empty:
        return ShootingSummary(
            0, 0, 0.0, None, per_90(0, minutes), per_90(0.0, minutes), None, 0, 0, 0, 0, minutes
        )

    df = shots_df.loc[~shots_df["is_own_goal"].astype(bool)]
    if exclude_penalties:
        df = df.loc[~df["is_penalty"].astype(bool)]

    n_shots = len(df)
    if n_shots == 0:
        return ShootingSummary(
            0, 0, 0.0, None, per_90(0, minutes), per_90(0.0, minutes), None, 0, 0, 0, 0, minutes
        )

    goals = int(df["is_goal"].astype(bool).sum())
    xg = float(df["xg"].astype(float).sum())
    avg_dist = float(df["distance_yards"].astype(float).mean())
    counts = df["body_part"].value_counts().to_dict()

    return ShootingSummary(
        shots=n_shots,
        goals=goals,
        xg=xg,
        xg_per_shot=xg / n_shots,
        goals_per_90=per_90(goals, minutes),
        xg_per_90=per_90(xg, minutes),
        avg_distance_yards=avg_dist,
        right_foot_shots=int(counts.get("Right Foot", 0)),
        left_foot_shots=int(counts.get("Left Foot", 0)),
        head_shots=int(counts.get("Head", 0)),
        other_shots=int(counts.get("Other", 0)),
        minutes=int(minutes),
    )

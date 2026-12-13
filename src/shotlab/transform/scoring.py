"""Category percentile scoring (0..10) and percent/point difference helpers."""

from __future__ import annotations

import pandas as pd


def compute_group_scores(
    z_df: pd.DataFrame,
    meta_df: pd.DataFrame,
    feature_groups: dict[str, list[str]],
    display_range: tuple[float, float] = (0.0, 10.0),
) -> pd.DataFrame:
    """Convert grouped z-score means into population percentile scores on display_range."""
    cols_keep = [
        "league",
        "season",
        "player_id",
        "player_name",
        "team_id",
        "position_group",
        "minutes",
    ]
    out = meta_df[cols_keep].copy()
    lo, hi = display_range
    span = hi - lo

    for group_name, cols in feature_groups.items():
        present = [c for c in cols if c in z_df.columns]
        if not present:
            out[f"{group_name}_score"] = lo + span * 0.5
            continue
        raw_mean = z_df[present].mean(axis=1)
        pct = raw_mean.rank(method="average", pct=True)
        out[f"{group_name}_score"] = (lo + pct * span).round(2)

    return out


def compute_score_delta(
    comparator_score: float,
    target_score: float,
    near_zero_threshold: float = 1.0,
) -> tuple[float, bool]:
    """Return (delta, is_point_diff). Negative means target scores higher."""
    if target_score < near_zero_threshold:
        return round(comparator_score - target_score, 2), True
    pct_diff = ((comparator_score - target_score) / target_score) * 100.0
    return round(pct_diff, 1), False

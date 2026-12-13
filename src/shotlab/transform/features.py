"""Per-90 feature engineering, winsorization, and z-score standardization."""

from __future__ import annotations

import numpy as np
import pandas as pd

COUNT_TO_P90_MAP: dict[str, str] = {
    "accurate_passes": "accurate_passes_p90",
    "final_third_passes": "final_third_passes_p90",
    "accurate_long_balls": "accurate_long_balls_p90",
    "chances_created": "chances_created_p90",
    "xa": "xa_p90",
    "successful_dribbles": "successful_dribbles_p90",
    "touches_opposition_box": "touches_opposition_box_p90",
    "accurate_crosses": "accurate_crosses_p90",
    "xg": "xg_p90",
    "total_shots": "total_shots_p90",
    "shots_on_target": "shots_on_target_p90",
    "xgot": "xgot_p90",
    "tackles_won": "tackles_won_p90",
    "interceptions": "interceptions_p90",
    "blocks": "blocks_p90",
    "clearances": "clearances_p90",
    "recoveries": "recoveries_p90",
    "duels_won": "duels_won_p90",
}


def compute_per90_features(match_stats: pd.DataFrame, min_minutes: int = 1) -> pd.DataFrame:
    """Aggregate match stats per outfield player and derive per-90 features."""
    if match_stats.empty:
        return pd.DataFrame()

    df = match_stats.loc[
        (match_stats["position_group"] != "GKP") & (match_stats["minutes_played"] > 0)
    ].copy()
    if df.empty:
        return pd.DataFrame()

    df["_weighted_pass_pct"] = df["accurate_passes_pct"].astype(float) * df[
        "minutes_played"
    ].astype(float)

    sort_cols = [c for c in ("season", "gameweek", "match_id") if c in df.columns]
    if sort_cols:
        df = df.sort_values(sort_cols)

    agg_spec: dict[str, tuple[str, str]] = {
        "player_name": ("player_name", "last"),
        "team_id": ("team_id", "last"),
        "position_group": ("position_group", "last"),
        "minutes": ("minutes_played", "sum"),
        "_weighted_pass_pct": ("_weighted_pass_pct", "sum"),
    }
    for src_col in COUNT_TO_P90_MAP:
        agg_spec[src_col] = (src_col, "sum")

    grouped = (
        df.groupby(["league", "season", "fpl_player_id"], as_index=False)
        .agg(**agg_spec)
        .rename(columns={"fpl_player_id": "player_id"})
    )
    grouped = grouped.loc[grouped["minutes"] >= min_minutes].reset_index(drop=True)
    if grouped.empty:
        return grouped

    mins = grouped["minutes"].astype(float)
    grouped["accurate_pass_pct"] = grouped.pop("_weighted_pass_pct") / mins
    for src_col, p90_col in COUNT_TO_P90_MAP.items():
        grouped[p90_col] = (grouped.pop(src_col).astype(float) / mins) * 90.0

    return grouped


def winsorize_and_zscore(
    features_df: pd.DataFrame,
    feature_cols: list[str],
    limits: tuple[float, float] = (0.01, 0.99),
) -> pd.DataFrame:
    """Winsorize each feature column to [q_low, q_high] and return z-scores."""
    z_df = pd.DataFrame(index=features_df.index)
    q_low, q_high = limits
    for col in feature_cols:
        s = features_df[col].astype(float)
        low, high = float(s.quantile(q_low)), float(s.quantile(q_high))
        clipped = s.clip(lower=low, upper=high)
        std = float(clipped.std(ddof=0))
        z_df[col] = 0.0 if std == 0.0 or np.isnan(std) else (clipped - float(clipped.mean())) / std
    return z_df

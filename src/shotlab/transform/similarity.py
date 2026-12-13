"""Full-vector cosine player similarity ranking and diagnostic Euclidean ranks."""

from __future__ import annotations

import numpy as np
import pandas as pd
from numpy.typing import NDArray
from sklearn.metrics.pairwise import cosine_similarity, euclidean_distances

from shotlab.settings import SimilarityConfig
from shotlab.transform.features import winsorize_and_zscore
from shotlab.transform.scoring import compute_group_scores, compute_score_delta


def _weighted_feature_matrix(
    z_df: pd.DataFrame,
    feature_groups: dict[str, list[str]],
    group_weights: dict[str, float],
) -> tuple[NDArray[np.float64], list[str]]:
    cols: list[str] = []
    weights: list[float] = []
    for group_name, group_cols in feature_groups.items():
        w = max(0.0, float(group_weights.get(group_name, 1.0)))
        scale = float(np.sqrt(w))
        for col in group_cols:
            if col in z_df.columns:
                cols.append(col)
                weights.append(scale)
    if not cols:
        return np.zeros((len(z_df), 1), dtype=np.float64), []
    mat = z_df[cols].to_numpy(dtype=np.float64) * np.asarray(weights, dtype=np.float64)
    return mat, cols


def compute_similarity_and_scores(
    features_df: pd.DataFrame,
    cfg: SimilarityConfig,
    min_minutes: int | None = None,
    same_position_group: bool | None = None,
    group_weights: dict[str, float] | None = None,
    top_k: int | None = None,
    target_player_id: str | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Compute (scores_df, similarity_df) from player features."""
    mins_cut = cfg.min_minutes if min_minutes is None else min_minutes
    same_pos = (
        cfg.same_position_group_default if same_position_group is None else same_position_group
    )
    weights = group_weights or cfg.group_weights
    k = cfg.top_k if top_k is None else top_k

    pop = features_df.loc[features_df["minutes"] >= mins_cut].reset_index(drop=True)
    if pop.empty:
        return pd.DataFrame(), pd.DataFrame()

    # 1. Winsorize extreme outliers (1st/99th pct) and standardize to z-scores
    all_cols = [c for cols in cfg.feature_groups.values() for c in cols if c in pop.columns]
    z_df = winsorize_and_zscore(pop, all_cols, limits=cfg.winsorize_limits)

    # 2. Compute 0..10 population percentile scores for Passing, Defending, Creation, Shooting
    scores_df = compute_group_scores(z_df, pop, cfg.feature_groups, display_range=cfg.display_range)
    for opt_col in ("team_initials", "team_color"):
        if opt_col in pop.columns:
            scores_df[opt_col] = pop[opt_col]

    # 3. Compute full-vector weighted cosine similarity (0..100%) and Euclidean rank
    mat, _ = _weighted_feature_matrix(z_df, cfg.feature_groups, weights)
    cos_sim = np.clip(cosine_similarity(mat), 0.0, 1.0) * 100.0
    euc_dist = euclidean_distances(mat)

    n = len(pop)
    target_indices = (
        [i for i in range(n) if str(pop.at[i, "player_id"]) == str(target_player_id)]
        if target_player_id is not None
        else list(range(n))
    )

    sim_rows: list[dict[str, object]] = []
    score_cols = ("passing_score", "defending_score", "creation_score", "shooting_score")
    delta_names = ("passing_delta", "defending_delta", "creation_delta", "shooting_delta")
    score_arrays = {c: scores_df[c].to_numpy(dtype=np.float64) for c in score_cols}
    minutes_arr = pop["minutes"].to_numpy(dtype=np.int64)
    seasons_arr = pop["season"].to_numpy(dtype=np.int64)

    for i in target_indices:
        a_id = str(pop.at[i, "player_id"])
        a_name = str(pop.at[i, "player_name"])
        a_pos = str(pop.at[i, "position_group"])
        a_scores = [float(score_arrays[c][i]) for c in score_cols]

        candidates: list[tuple[int, float, float, int]] = []
        for j in range(n):
            if i == j:
                continue
            if same_pos and str(pop.at[j, "position_group"]) != a_pos:
                continue
            candidates.append((j, float(cos_sim[i, j]), float(euc_dist[i, j]), int(minutes_arr[j])))

        euc_order = {
            j: rank_idx + 1
            for rank_idx, (j, _, _, _) in enumerate(sorted(candidates, key=lambda x: (x[2], -x[3])))
        }
        # Rank by highest cosine similarity, breaking ties by more minutes played
        ranked = sorted(candidates, key=lambda x: (-x[1], -x[3], str(pop.at[x[0], "player_id"])))[
            :k
        ]

        for rank_idx, (j, sim_val, _, b_mins) in enumerate(ranked, start=1):
            b_scores = [float(score_arrays[c][j]) for c in score_cols]
            deltas = [
                compute_score_delta(b_s, a_s, cfg.near_zero_score_threshold)
                for b_s, a_s in zip(b_scores, a_scores, strict=True)
            ]
            row: dict[str, object] = {
                "league": pop.at[i, "league"],
                "season": int(seasons_arr[i]),
                "player_a_id": a_id,
                "player_a_name": a_name,
                "player_b_id": str(pop.at[j, "player_id"]),
                "player_b_name": str(pop.at[j, "player_name"]),
                "player_b_team_id": str(pop.at[j, "team_id"]),
                "player_b_team_initials": str(pop.at[j, "team_initials"])
                if "team_initials" in pop.columns
                else str(pop.at[j, "team_id"])[:3].upper(),
                "player_b_team_color": str(pop.at[j, "team_color"])
                if "team_color" in pop.columns
                else "#6C757D",
                "player_b_position_group": str(pop.at[j, "position_group"]),
                "player_b_minutes": b_mins,
                "similarity_pct": round(sim_val, 1),
                "rank": rank_idx,
                "euclidean_rank": euc_order[j],
                "delta_is_point_diff": any(is_pt for _, is_pt in deltas),
            }
            for sc_col, b_s in zip(score_cols, b_scores, strict=True):
                row[sc_col] = b_s
            for d_col, (d_val, _) in zip(delta_names, deltas, strict=True):
                row[d_col] = d_val
            sim_rows.append(row)

    return scores_df, pd.DataFrame(sim_rows)

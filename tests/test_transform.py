"""Unit and property tests for shotlab.transform calculations."""

from __future__ import annotations

import math

import pandas as pd
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from shotlab.settings import PROJECT_ROOT, load_similarity_config
from shotlab.transform import (
    add_yard_coordinates,
    compute_group_scores,
    compute_per90_features,
    compute_player_shooting_summary,
    compute_score_delta,
    compute_similarity_and_scores,
    is_own_goal_result,
    is_penalty_shot,
    map_body_part,
    per_90,
    shot_distance_yards,
    to_yards,
    winsorize_and_zscore,
)


def test_coordinates_and_distance() -> None:
    assert to_yards(1.0, 0.5) == (120.0, 40.0)
    assert shot_distance_yards(120.0, 40.0) == 0.0
    assert math.isclose(shot_distance_yards(108.0, 40.0), 12.0)

    df = pd.DataFrame({"x_norm": [0.9, 0.8], "y_norm": [0.5, 0.25]})
    out = add_yard_coordinates(df)
    assert list(out["x_yards"]) == pytest.approx([108.0, 96.0])
    assert list(out["y_yards"]) == pytest.approx([40.0, 20.0])
    assert out["distance_yards"].iloc[0] == pytest.approx(12.0)


def test_shot_helpers_and_summary() -> None:
    assert map_body_part("RightFoot") == "Right Foot"
    assert map_body_part("LeftFoot") == "Left Foot"
    assert map_body_part("Head") == "Head"
    assert map_body_part(None) == "Other"
    assert is_penalty_shot("Penalty") is True
    assert is_penalty_shot("OpenPlay") is False
    assert is_own_goal_result("OwnGoal") is True
    assert per_90(2.0, 180) == pytest.approx(1.0)
    assert per_90(2.0, 0) is None

    shots = pd.DataFrame(
        [
            {
                "xg": 0.76,
                "is_goal": True,
                "is_penalty": True,
                "is_own_goal": False,
                "distance_yards": 12.0,
                "body_part": "Right Foot",
            },
            {
                "xg": 0.24,
                "is_goal": True,
                "is_penalty": False,
                "is_own_goal": False,
                "distance_yards": 10.0,
                "body_part": "Left Foot",
            },
            {
                "xg": 0.10,
                "is_goal": False,
                "is_penalty": False,
                "is_own_goal": False,
                "distance_yards": 20.0,
                "body_part": "Head",
            },
            {
                "xg": 0.05,
                "is_goal": True,
                "is_penalty": False,
                "is_own_goal": True,
                "distance_yards": 6.0,
                "body_part": "Other",
            },
        ]
    )
    np_sum = compute_player_shooting_summary(shots, minutes=180, exclude_penalties=True)
    assert np_sum.shots == 2
    assert np_sum.goals == 1
    assert np_sum.xg == pytest.approx(0.34)
    assert np_sum.avg_distance_yards == pytest.approx(15.0)
    assert np_sum.goals_per_90 == pytest.approx(0.5)
    assert np_sum.left_foot_shots == 1
    assert np_sum.head_shots == 1

    all_sum = compute_player_shooting_summary(shots, minutes=180, exclude_penalties=False)
    assert all_sum.shots == 3
    assert all_sum.goals == 2


def test_score_delta_near_zero_and_percent() -> None:
    delta_pct, is_pt = compute_score_delta(6.0, 5.0, near_zero_threshold=1.0)
    assert is_pt is False
    assert delta_pct == pytest.approx(20.0)

    delta_pt, is_pt2 = compute_score_delta(2.5, 0.5, near_zero_threshold=1.0)
    assert is_pt2 is True
    assert delta_pt == pytest.approx(2.0)


def test_features_scoring_and_similarity() -> None:
    cfg = load_similarity_config(PROJECT_ROOT)
    rows = []
    for idx, (pid, name, pos, pass_v, shot_v) in enumerate(
        [
            ("1", "Player A", "MID", 50.0, 2.0),
            ("2", "Player B", "MID", 48.0, 1.9),
            ("3", "Player C", "MID", 10.0, 0.2),
            ("4", "Player D", "DEF", 60.0, 0.1),
        ]
    ):
        rows.append(
            {
                "league": "EPL",
                "season": 2026,
                "fpl_player_id": pid,
                "player_name": name,
                "match_id": f"m{idx}",
                "gameweek": 1,
                "team_id": "arsenal",
                "position_group": pos,
                "minutes_played": 900,
                "accurate_passes": pass_v * 10,
                "accurate_passes_pct": 85.0,
                "final_third_passes": pass_v * 2,
                "accurate_long_balls": pass_v,
                "chances_created": shot_v * 5,
                "xa": shot_v,
                "successful_dribbles": shot_v * 3,
                "touches_opposition_box": shot_v * 10,
                "accurate_crosses": shot_v * 2,
                "xg": shot_v,
                "total_shots": shot_v * 5,
                "shots_on_target": shot_v * 2,
                "xgot": shot_v,
                "tackles_won": 10.0,
                "interceptions": 8.0,
                "blocks": 4.0,
                "clearances": 12.0,
                "recoveries": 20.0,
                "duels_won": 25.0,
            }
        )
    feats = compute_per90_features(pd.DataFrame(rows), min_minutes=450)
    assert len(feats) == 4

    z_df = winsorize_and_zscore(feats, ["accurate_passes_p90", "xg_p90"])
    assert len(z_df) == 4
    sc = compute_group_scores(z_df, feats, {"passing": ["accurate_passes_p90"]})
    assert "passing_score" in sc.columns

    scores_df, sim_df = compute_similarity_and_scores(
        feats, cfg, min_minutes=450, target_player_id="1"
    )
    assert len(scores_df) == 4
    assert sim_df.iloc[0]["player_b_id"] == "2"
    assert (sim_df["similarity_pct"] >= 0.0).all()
    assert (sim_df["similarity_pct"] <= 100.0).all()


@given(
    goals=st.integers(min_value=0, max_value=50),
    delta=st.integers(min_value=1, max_value=20),
    minutes=st.integers(min_value=90, max_value=3420),
)
@settings(max_examples=30)
def test_per90_monotonic_in_goals(goals: int, delta: int, minutes: int) -> None:
    r1 = per_90(goals, minutes)
    r2 = per_90(goals + delta, minutes)
    assert r1 is not None and r2 is not None and r2 > r1

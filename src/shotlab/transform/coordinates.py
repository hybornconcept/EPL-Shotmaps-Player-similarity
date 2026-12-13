"""Pitch coordinate conversions and shot distance calculations."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

PITCH_LENGTH_YARDS = 120.0
PITCH_WIDTH_YARDS = 80.0
GOAL_X_YARDS = 120.0
GOAL_Y_YARDS = 40.0


def to_yards(x_norm: float, y_norm: float) -> tuple[float, float]:
    """Convert normalized 0..1 coordinates to 120x80 yard pitch with goal at x=120."""
    return x_norm * PITCH_LENGTH_YARDS, y_norm * PITCH_WIDTH_YARDS


def shot_distance_yards(x_yards: float, y_yards: float) -> float:
    """Return straight-line distance in yards from (x_yards, y_yards) to goal center (120, 40)."""
    return math.hypot(GOAL_X_YARDS - x_yards, GOAL_Y_YARDS - y_yards)


def add_yard_coordinates(df: pd.DataFrame) -> pd.DataFrame:
    """Return copy of shots DataFrame with x_yards, y_yards, and distance_yards columns."""
    out = df.copy()
    x_arr = out["x_norm"].astype(float).to_numpy() * PITCH_LENGTH_YARDS
    y_arr = out["y_norm"].astype(float).to_numpy() * PITCH_WIDTH_YARDS
    out["x_yards"] = x_arr
    out["y_yards"] = y_arr
    out["distance_yards"] = np.hypot(GOAL_X_YARDS - x_arr, GOAL_Y_YARDS - y_arr)
    return out

"""Athletic-style half-pitch shot map renderer using Matplotlib and mplsoccer."""

from __future__ import annotations

import matplotlib.patches as mpatches
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.figure import Figure
from mplsoccer import VerticalPitch

from shotlab.transform.shots import ShootingSummary, compute_player_shooting_summary
from shotlab.viz.theme import THEME, apply_matplotlib_style, contrast_text_color, logo_array


def xg_to_marker_size(xg: float | np.ndarray) -> float | np.ndarray:
    """Map shot xG (0..1) linearly to scatter marker area in points^2."""
    clipped = np.clip(xg, 0.0, 1.0)
    return 35.0 + clipped * 520.0


def render_shotmap_figure(
    shots_df: pd.DataFrame,
    player_name: str,
    team_name: str,
    team_initials: str,
    team_color: str,
    season_label: str,
    minutes: int,
    exclude_penalties: bool = True,
    summary: ShootingSummary | None = None,
    team_logo_b64: str | None = None,  # club badge (base64 PNG); initials badge if None
) -> Figure:
    """Render an Athletic-style vertical half-pitch shot map with stat panels.

    Inputs:
      shots_df: Filtered shots DataFrame containing x_yards, y_yards, distance_yards,
        xg, is_goal, is_penalty, is_own_goal, body_part.
      minutes: Player minutes played under the active season/team selection.
    """
    apply_matplotlib_style()

    stats = summary or compute_player_shooting_summary(
        shots_df, minutes=minutes, exclude_penalties=exclude_penalties
    )

    plot_df = shots_df.copy()
    if not plot_df.empty:
        plot_df = plot_df.loc[~plot_df["is_own_goal"].astype(bool)]
        if exclude_penalties:
            plot_df = plot_df.loc[~plot_df["is_penalty"].astype(bool)]

    fig = plt.figure(figsize=(10.5, 8.2), dpi=160)
    fig.patch.set_facecolor(THEME["bg"])

    # Layout: pitch on left-center, stats column on right, summary bar at bottom
    ax_pitch = fig.add_axes([0.04, 0.14, 0.68, 0.66])
    pitch = VerticalPitch(
        pitch_type="statsbomb",
        half=True,
        pitch_color=THEME["bg"],
        line_color=THEME["pitch_line"],
        linewidth=1.1,
        pad_top=2,
        pad_bottom=2,
        pad_left=2,
        pad_right=2,
    )
    pitch.draw(ax=ax_pitch)

    # Header: player title, subtitle, and club initials badge
    fig.text(
        0.05,
        0.945,
        player_name,
        fontsize=19,
        fontweight="bold",
        color=THEME["text"],
        va="top",
    )
    shot_scope = "non-penalty shots" if exclude_penalties else "shots"
    fig.text(
        0.05,
        0.895,
        f"All {shot_scope} for {team_name} in Premier League in {season_label}",
        fontsize=10.5,
        color=THEME["muted"],
        va="top",
    )

    ax_badge = fig.add_axes([0.855, 0.875, 0.095, 0.075])
    ax_badge.set_xlim(0, 1)
    ax_badge.set_ylim(0, 1)
    ax_badge.axis("off")
    logo = logo_array(team_logo_b64)
    if logo is not None:
        # extent pins the badge to the 0..1 limits set above (plain imshow would sit outside them)
        ax_badge.imshow(logo, extent=(0, 1, 0, 1))
    else:  # fallback: coloured initials badge
        ax_badge.add_patch(
            mpatches.FancyBboxPatch(
                (0.05, 0.08),
                0.9,
                0.84,
                boxstyle="round,pad=0.05,rounding_size=0.14",
                facecolor=team_color,
                edgecolor=THEME["border"],
                linewidth=1.0,
            )
        )
        ax_badge.text(
            0.5,
            0.5,
            team_initials[:4].upper(),
            ha="center",
            va="center",
            fontsize=12,
            fontweight="bold",
            color=contrast_text_color(team_color),
        )

    # Legend row above pitch: 5 xG circles + Goal / No Goal
    ax_leg = fig.add_axes([0.04, 0.805, 0.68, 0.055])
    ax_leg.set_xlim(0, 100)
    ax_leg.set_ylim(0, 10)
    ax_leg.set_facecolor(THEME["bg"])
    ax_leg.axis("off")

    ax_leg.text(
        1.0, 5.0, "Low-quality chance", ha="left", va="center", fontsize=8.5, color=THEME["muted"]
    )
    sample_xgs = np.array([0.04, 0.14, 0.28, 0.48, 0.72])
    sample_xs = np.array([22.5, 27.0, 32.0, 37.8, 44.5])
    ax_leg.scatter(
        sample_xs,
        np.full_like(sample_xs, 5.0),
        s=xg_to_marker_size(sample_xgs) * 0.6,
        facecolors="none",
        edgecolors=THEME["miss_edge"],
        linewidths=1.2,
    )
    ax_leg.text(
        49.5, 5.0, "High-quality chance", ha="left", va="center", fontsize=8.5, color=THEME["muted"]
    )

    ax_leg.scatter(
        [74.0],
        [5.0],
        s=110,
        facecolors=THEME["goal_red"],
        edgecolors=THEME["goal_edge"],
        linewidths=1.2,
    )
    ax_leg.text(
        76.5,
        5.0,
        "Goal",
        ha="left",
        va="center",
        fontsize=8.5,
        color=THEME["text"],
        fontweight="bold",
    )
    ax_leg.scatter(
        [85.5], [5.0], s=110, facecolors="none", edgecolors=THEME["miss_edge"], linewidths=1.2
    )
    ax_leg.text(88.0, 5.0, "No Goal", ha="left", va="center", fontsize=8.5, color=THEME["muted"])

    if plot_df.empty:
        ax_pitch.text(
            40.0,
            90.0,
            "No shots match the selected filters.",
            ha="center",
            va="center",
            fontsize=12,
            color=THEME["muted"],
        )
    else:
        non_goals = plot_df.loc[~plot_df["is_goal"].astype(bool)]
        goals = plot_df.loc[plot_df["is_goal"].astype(bool)]

        # Draw non-goals first (hollow), then goals on top (filled red)
        if not non_goals.empty:
            pitch.scatter(
                non_goals["x_yards"].to_numpy(dtype=float),
                non_goals["y_yards"].to_numpy(dtype=float),
                s=xg_to_marker_size(non_goals["xg"].to_numpy(dtype=float)),
                facecolors="none",
                edgecolors=THEME["miss_edge"],
                linewidths=1.35,
                alpha=0.68,
                zorder=3,
                ax=ax_pitch,
            )
        if not goals.empty:
            pitch.scatter(
                goals["x_yards"].to_numpy(dtype=float),
                goals["y_yards"].to_numpy(dtype=float),
                s=xg_to_marker_size(goals["xg"].to_numpy(dtype=float)),
                facecolors=THEME["goal_red"],
                edgecolors=THEME["goal_edge"],
                linewidths=1.35,
                alpha=0.95,
                zorder=4,
                ax=ax_pitch,
            )

        # Average-distance vertical indicator line from goal line (x=120) down to 120 - avg_dist
        if stats.avg_distance_yards is not None and stats.avg_distance_yards > 0:
            end_x = max(62.0, 120.0 - float(stats.avg_distance_yards))
            line_y = 8.5
            pitch.lines(
                120.0,
                line_y,
                end_x,
                line_y,
                color=THEME["text"],
                lw=1.6,
                linestyle="--",
                alpha=0.85,
                zorder=5,
                ax=ax_pitch,
            )
            pitch.scatter(
                [end_x],
                [line_y],
                s=42,
                facecolors=THEME["text"],
                edgecolors=THEME["bg"],
                linewidths=0.8,
                zorder=6,
                ax=ax_pitch,
            )
            ax_pitch.text(
                line_y - 1.5,
                (120.0 + end_x) / 2.0,
                f"Avg\n{stats.avg_distance_yards:.1f} yds",
                ha="right",
                va="center",
                fontsize=8.5,
                fontweight="bold",
                color=THEME["text"],
                zorder=6,
            )

    # Right-hand stat column
    ax_right = fig.add_axes([0.74, 0.22, 0.22, 0.56])
    ax_right.set_xlim(0, 10)
    ax_right.set_ylim(0, 10)
    ax_right.set_facecolor(THEME["surface"])
    for spine in ax_right.spines.values():
        spine.set_edgecolor(THEME["border"])
        spine.set_linewidth(1.0)
    ax_right.set_xticks([])
    ax_right.set_yticks([])

    right_stats = [
        ("TOTAL SHOTS", str(stats.shots), THEME["text"]),
        ("RIGHT FOOT", str(stats.right_foot_shots), THEME["muted"]),
        ("LEFT FOOT", str(stats.left_foot_shots), THEME["muted"]),
        ("HEAD", str(stats.head_shots), THEME["muted"]),
        ("OTHER", str(stats.other_shots), THEME["muted"]),
    ]
    for idx, (label, val, lbl_col) in enumerate(right_stats):
        y_pos = 8.6 - idx * 1.9
        ax_right.text(0.9, y_pos + 0.35, label, ha="left", va="center", fontsize=8.5, color=lbl_col)
        ax_right.text(
            0.9,
            y_pos - 0.32,
            val,
            ha="left",
            va="center",
            fontsize=17 if idx == 0 else 14,
            fontweight="bold",
            color=THEME["text"],
        )
        if idx < len(right_stats) - 1:
            ax_right.plot([0.8, 9.2], [y_pos - 0.95, y_pos - 0.95], color=THEME["border"], lw=0.8)

    # Bottom stat row: Goals (+ per 90), xG (+ per 90), xG per shot
    ax_bot = fig.add_axes([0.05, 0.04, 0.91, 0.085])
    ax_bot.set_xlim(0, 90)
    ax_bot.set_ylim(0, 10)
    ax_bot.set_facecolor(THEME["surface"])
    for spine in ax_bot.spines.values():
        spine.set_edgecolor(THEME["border"])
        spine.set_linewidth(1.0)
    ax_bot.set_xticks([])
    ax_bot.set_yticks([])

    g_p90 = f"{stats.goals_per_90:.2f}" if stats.goals_per_90 is not None else "n/a"
    xg_p90 = f"{stats.xg_per_90:.2f}" if stats.xg_per_90 is not None else "n/a"
    xg_ps = f"{stats.xg_per_shot:.2f}" if stats.xg_per_shot is not None else "n/a"

    bottom_items = [
        (15.0, "GOALS", f"{stats.goals}", f"{g_p90} per 90"),
        (45.0, "xG", f"{stats.xg:.2f}", f"{xg_p90} per 90"),
        (75.0, "xG / SHOT", xg_ps, f"{stats.minutes:,} mins"),
    ]
    for x_c, lbl, main_val, sub_val in bottom_items:
        ax_bot.text(x_c, 7.6, lbl, ha="center", va="center", fontsize=8.5, color=THEME["muted"])
        ax_bot.text(
            x_c,
            4.5,
            main_val,
            ha="center",
            va="center",
            fontsize=15,
            fontweight="bold",
            color=THEME["text"],
        )
        ax_bot.text(x_c, 1.7, sub_val, ha="center", va="center", fontsize=8.0, color=THEME["muted"])

    ax_bot.plot([30.0, 30.0], [1.2, 8.8], color=THEME["border"], lw=0.8)
    ax_bot.plot([60.0, 60.0], [1.2, 8.8], color=THEME["border"], lw=0.8)

    fig.text(
        0.05,
        0.012,
        "Data: FotMob (xG by Opta)  |  Non-commercial research visualization",
        fontsize=8,
        color=THEME["muted"],
    )
    return fig

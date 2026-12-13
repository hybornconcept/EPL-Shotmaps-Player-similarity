"""Styled HTML table and Matplotlib PNG export for player similarity results."""

from __future__ import annotations

import html

import matplotlib.patches as mpatches
import matplotlib.pyplot as plt
import pandas as pd
from matplotlib.figure import Figure
from matplotlib.offsetbox import AnnotationBbox, OffsetImage

from shotlab.viz.theme import (
    THEME,
    apply_matplotlib_style,
    contrast_text_color,
    logo_array,
    logo_html,
)


def _delta_color(val: float) -> str:
    if val >= 15.0:
        return "#2EA043"
    if val > 2.0:
        return "#3FB950"
    if val <= -15.0:
        return "#DA3633"
    if val < -2.0:
        return "#F85149"
    return THEME["muted"]


def _delta_background(val: float) -> str:
    if val >= 15.0:
        return "#14532D"
    if val > 2.0:
        return "#1F4530"
    if val <= -15.0:
        return "#7F1D1D"
    if val < -2.0:
        return "#5C2B2F"
    return THEME["surface_alt"]


def _format_delta(val: float, target_score: float, near_zero_threshold: float = 1.0) -> str:
    sign = "+" if val > 0 else ""
    if target_score < near_zero_threshold:
        return f"{sign}{val:.2f} pts"
    return f"{sign}{val:.1f}%"


def build_similarity_html(
    target_row: pd.Series,
    sim_df: pd.DataFrame,
    low_minutes_flag: int = 900,
    near_zero_threshold: float = 1.0,
    logos: dict[str, str] | None = None,  # team_id -> base64 badge (falls back to initials)
) -> str:
    """Render an Athletic/PIQ-inspired dark HTML comparison table for similar players."""
    t_name = html.escape(str(target_row["player_name"]))
    t_init = str(target_row.get("team_initials", str(target_row["team_id"])[:3].upper()))
    t_col = str(target_row.get("team_color", "#6C757D"))
    t_logo = logo_html(str(target_row.get("team_id", "")), t_init, t_col, logos)
    t_pos = html.escape(str(target_row["position_group"]))
    t_mins = int(target_row["minutes"])
    t_pass = float(target_row["passing_score"])
    t_def = float(target_row["defending_score"])
    t_cre = float(target_row["creation_score"])
    t_sho = float(target_row["shooting_score"])

    score_pills = "".join(
        f'<span style="display:inline-flex;gap:5px;align-items:center;padding:5px 9px;'
        f'border:1px solid {THEME["border"]};border-radius:999px;'
        f'background:{THEME["surface_alt"]};white-space:nowrap;">'
        f'<span style="color:{THEME["muted"]};">{label}</span>'
        f'<strong>{score:.2f}</strong></span>'
        for label, score in (
            ("Passing", t_pass),
            ("Defending", t_def),
            ("Creation", t_cre),
            ("Shooting", t_sho),
        )
    )
    target_banner = (
        f'<div style="background:{THEME["surface"]};border:1px solid {THEME["border"]};'
        f"border-radius:10px;padding:12px 14px;margin-bottom:10px;color:{THEME['text']};"
        f'display:flex;flex-wrap:wrap;gap:8px;align-items:center;font-size:13px;">'
        f'<span style="display:inline-flex;align-items:center;gap:8px;margin-right:8px;">'
        f"<strong>Target</strong> {t_logo} <strong>{t_name}</strong>"
        f'<span style="color:{THEME["muted"]};">{t_pos} · {t_mins:,} min</span></span>'
        f"{score_pills}"
        f"</div>"
    )

    if sim_df.empty:
        return target_banner + (
            f'<div style="padding:16px;color:{THEME["muted"]};">No matching players found.</div>'
        )

    rows_html: list[str] = []
    for _, r in sim_df.iterrows():
        p_name = html.escape(str(r["player_b_name"]))
        b_init = str(r.get("player_b_team_initials", "CLB"))
        b_col = str(r.get("player_b_team_color", "#6C757D"))
        pos = html.escape(str(r["player_b_position_group"]))
        mins = int(r["player_b_minutes"])
        sim_pct = float(r["similarity_pct"])
        min_flag = (
            ' <span title="Low minutes sample" style="display:inline-block;padding:2px 6px;'
            "border-radius:999px;background:#4D3410;color:#E3B341;font-size:10px;"
            'white-space:nowrap;">Low sample</span>'
            if mins < low_minutes_flag
            else ""
        )

        sim_bar = (
            f'<div style="display:flex;align-items:center;gap:8px;min-width:110px;">'
            f'<div style="flex:1;height:8px;background:{THEME["surface_alt"]};'
            f'border-radius:4px;overflow:hidden;">'
            f'<div style="width:{max(0.0, min(100.0, sim_pct)):.1f}%;height:100%;'
            f'background:{THEME["accent"]};"></div></div>'
            f'<span style="font-weight:700;min-width:44px;text-align:right;">'
            f"{sim_pct:.1f}%</span></div>"
        )

        p_sc = float(r["passing_score"])
        d_sc = float(r["defending_score"])
        c_sc = float(r["creation_score"])
        s_sc = float(r["shooting_score"])

        p_dl = float(r["passing_delta"])
        d_dl = float(r["defending_delta"])
        c_dl = float(r["creation_delta"])
        s_dl = float(r["shooting_delta"])
        pos_pill = (
            f'<span style="display:inline-block;padding:3px 8px;border-radius:999px;'
            f'background:{THEME["surface_alt"]};color:{THEME["text"]};font-size:11px;">'
            f"{pos}</span>"
        )

        delta_cells = "".join(
            f'<td style="text-align:right;font-weight:600;color:{THEME["text"]};'
            f'background:{_delta_background(dv)};border-radius:5px;padding:7px 8px;'
            f'white-space:nowrap;">'
            f"{_format_delta(dv, ts, near_zero_threshold)}</td>"
            for dv, ts in ((p_dl, t_pass), (d_dl, t_def), (c_dl, t_cre), (s_dl, t_sho))
        )

        score_cells = "".join(
            f'<td style="text-align:right;padding:8px;font-variant-numeric:tabular-nums;">'
            f"{score:.2f}</td>"
            for score in (p_sc, d_sc, c_sc, s_sc)
        )
        rows_html.append(
            f'<tr style="border-bottom:1px solid {THEME["border"]};'
            f'background:{THEME["surface"]};">'
            f'<td style="font-weight:600;padding:8px 10px;white-space:nowrap;">{p_name}</td>'
            f'<td style="padding:8px 10px;">'
            f"{logo_html(str(r.get('player_b_team_id', '')), b_init, b_col, logos)}</td>"
            f'<td style="padding:8px 10px;">{pos_pill}</td>'
            f'<td style="text-align:right;padding:8px 10px;white-space:nowrap;">'
            f"{mins:,}{min_flag}</td>"
            f'<td style="padding:8px 10px;">{sim_bar}</td>'
            f"{score_cells}"
            f"{delta_cells}"
            f"</tr>"
        )

    table_html = (
        f'<div style="overflow-x:auto;">'
        f'<table style="width:100%;border-collapse:collapse;font-size:12.5px;'
        f'background:{THEME["surface"]};color:{THEME["text"]};border-radius:8px;">'
        f'<thead><tr style="border-bottom:2px solid {THEME["border"]};color:{THEME["muted"]};'
        f'text-align:left;font-size:11.5px;">'
        f'<th style="padding:8px;">Player</th>'
        f'<th style="padding:8px;">Club</th>'
        f'<th style="padding:8px;">Pos</th>'
        f'<th style="padding:8px;text-align:right;">Mins</th>'
        f'<th style="padding:8px;">Similarity</th>'
        f'<th style="padding:8px;text-align:right;">Pass</th>'
        f'<th style="padding:8px;text-align:right;">Def</th>'
        f'<th style="padding:8px;text-align:right;">Create</th>'
        f'<th style="padding:8px;text-align:right;">Shoot</th>'
        f'<th style="padding:8px;text-align:right;">Pass Δ</th>'
        f'<th style="padding:8px;text-align:right;">Def Δ</th>'
        f'<th style="padding:8px;text-align:right;">Create Δ</th>'
        f'<th style="padding:8px;text-align:right;">Shoot Δ</th>'
        f"</tr></thead>"
        f"<tbody>{''.join(rows_html)}</tbody>"
        f"</table></div>"
        f'<div style="margin-top:6px;font-size:11px;color:{THEME["muted"]};">'
        f"Scores are 0-10 population percentiles from FPL-Core-Insights per-90 features. "
        f"Negative Δ means the target player scores higher.</div>"
    )
    return target_banner + table_html


def render_similarity_figure(
    target_row: pd.Series,
    sim_df: pd.DataFrame,
    season_label: str = "",
    low_minutes_flag: int = 900,
    near_zero_threshold: float = 1.0,
    logos: dict[str, str] | None = None,  # team_id -> base64 badge (falls back to initials)
) -> Figure:
    """Render a clean Matplotlib PNG export of the player similarity comparison table."""
    apply_matplotlib_style()
    n_rows = max(len(sim_df), 1)
    fig_h = max(4.2, 1.9 + 0.44 * n_rows)
    fig, ax = plt.subplots(figsize=(13.5, fig_h), dpi=160)
    fig.patch.set_facecolor(THEME["bg"])
    ax.set_facecolor(THEME["bg"])
    ax.axis("off")

    t_name = str(target_row["player_name"])
    t_pos = str(target_row["position_group"])
    t_mins = int(target_row["minutes"])
    t_pass = float(target_row["passing_score"])
    t_def = float(target_row["defending_score"])
    t_cre = float(target_row["creation_score"])
    t_sho = float(target_row["shooting_score"])

    title_suffix = f" ({season_label})" if season_label else ""
    fig.text(
        0.02,
        0.95,
        f"Players Most Similar to {t_name}{title_suffix}",
        fontsize=15,
        fontweight="bold",
        color=THEME["text"],
        va="top",
    )
    fig.text(
        0.02,
        0.895,
        f"Target: {t_pos} · {t_mins:,} min  |  "
        f"Pass {t_pass:.2f} · Def {t_def:.2f} · Create {t_cre:.2f} · Shoot {t_sho:.2f}",
        fontsize=9.5,
        color=THEME["muted"],
        va="top",
    )

    if sim_df.empty:
        ax.text(
            0.5,
            0.5,
            "No similar players match the selected filters.",
            ha="center",
            va="center",
            fontsize=11,
            color=THEME["muted"],
            transform=ax.transAxes,
        )
        return fig

    ax.set_xlim(0, 100)
    ax.set_ylim(0, n_rows + 1.3)

    cols_x = [1.0, 21.5, 27.5, 32.5, 42.0, 52.0, 58.0, 64.0, 70.0, 77.0, 84.0, 91.0, 98.0]
    headers = [
        ("Player", "left"),
        ("Club", "center"),
        ("Pos", "center"),
        ("Mins", "right"),
        ("Similarity", "left"),
        ("Pass", "right"),
        ("Def", "right"),
        ("Create", "right"),
        ("Shoot", "right"),
        ("Pass Δ", "right"),
        ("Def Δ", "right"),
        ("Create Δ", "right"),
        ("Shoot Δ", "right"),
    ]
    header_y = n_rows + 0.55
    for x_pos, (label, ha) in zip(cols_x, headers, strict=True):
        ax.text(x_pos, header_y, label, ha=ha, va="center", fontsize=8.5, color=THEME["muted"])
    ax.plot([0.5, 99.5], [n_rows + 0.15, n_rows + 0.15], color=THEME["border"], lw=1.2)

    for idx, (_, r) in enumerate(sim_df.iterrows()):
        y = n_rows - idx - 0.45
        if idx % 2 == 1:
            ax.add_patch(
                mpatches.Rectangle(
                    (0.5, y - 0.45),
                    99.0,
                    0.9,
                    facecolor=THEME["surface"],
                    edgecolor="none",
                    zorder=0,
                )
            )
        mins = int(r["player_b_minutes"])
        name_txt = str(r["player_b_name"])
        if mins < low_minutes_flag:
            name_txt += " *"
        ax.text(cols_x[0], y, name_txt, ha="left", va="center", fontsize=9, fontweight="bold")

        b_init = str(r.get("player_b_team_initials", "CLB"))[:3]
        b_col = str(r.get("player_b_team_color", "#6C757D"))
        logo = logo_array((logos or {}).get(str(r.get("player_b_team_id", ""))))
        if logo is not None:  # real club badge
            ax.add_artist(
                AnnotationBbox(OffsetImage(logo, zoom=0.3), (cols_x[1], y), frameon=False)
            )
        else:  # fallback: coloured initials pill
            ax.add_patch(
                mpatches.FancyBboxPatch(
                    (cols_x[1] - 2.0, y - 0.28),
                    4.0,
                    0.56,
                    boxstyle="round,pad=0.05",
                    facecolor=b_col,
                    edgecolor="none",
                )
            )
            ax.text(
                cols_x[1],
                y,
                b_init,
                ha="center",
                va="center",
                fontsize=7.5,
                fontweight="bold",
                color=contrast_text_color(b_col),
            )
        ax.text(
            cols_x[2], y, str(r["player_b_position_group"]), ha="center", va="center", fontsize=8.5
        )
        ax.text(cols_x[3], y, f"{mins:,}", ha="right", va="center", fontsize=8.5)

        sim_pct = float(r["similarity_pct"])
        bar_w = 5.5 * max(0.0, min(100.0, sim_pct)) / 100.0
        ax.add_patch(
            mpatches.Rectangle(
                (cols_x[4] - 3.0, y - 0.12),
                5.5,
                0.24,
                facecolor=THEME["surface_alt"],
                edgecolor="none",
            )
        )
        ax.add_patch(
            mpatches.Rectangle(
                (cols_x[4] - 3.0, y - 0.12),
                bar_w,
                0.24,
                facecolor=THEME["accent"],
                edgecolor="none",
            )
        )
        ax.text(
            cols_x[4] + 3.2,
            y,
            f"{sim_pct:.1f}%",
            ha="left",
            va="center",
            fontsize=8.5,
            fontweight="bold",
        )

        vals = [
            float(r["passing_score"]),
            float(r["defending_score"]),
            float(r["creation_score"]),
            float(r["shooting_score"]),
        ]
        for k_idx, val in enumerate(vals):
            ax.text(cols_x[5 + k_idx], y, f"{val:.2f}", ha="right", va="center", fontsize=8.5)

        deltas = [
            (float(r["passing_delta"]), t_pass),
            (float(r["defending_delta"]), t_def),
            (float(r["creation_delta"]), t_cre),
            (float(r["shooting_delta"]), t_sho),
        ]
        for k_idx, (dv, ts) in enumerate(deltas):
            ax.text(
                cols_x[9 + k_idx],
                y,
                _format_delta(dv, ts, near_zero_threshold),
                ha="right",
                va="center",
                fontsize=8.5,
                fontweight="bold",
                color=_delta_color(dv),
            )

    fig.text(
        0.02,
        0.02,
        "* < 900 minutes  |  Source: FPL-Core-Insights  |  Negative Δ = target scores higher",
        fontsize=8,
        color=THEME["muted"],
    )
    fig.subplots_adjust(left=0.01, right=0.99, top=0.84, bottom=0.06)
    return fig

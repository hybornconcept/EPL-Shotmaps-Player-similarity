"""Output 2: Premier League player similarity page."""

from __future__ import annotations

import html
import io

import matplotlib.pyplot as plt
import pandas as pd
import streamlit as st
from app.data_access import (
    fetch_player_features,
    fetch_similarity_seasons,
    fetch_team_logos,
    get_similarity_cfg,
)

from shotlab.settings import season_label
from shotlab.transform.similarity import compute_similarity_and_scores
from shotlab.viz import build_similarity_html, render_similarity_figure

_GROUP_COLORS = {
    "passing": "#24527a",
    "defending": "#28604d",
    "creation": "#70451f",
    "shooting": "#743943",
}
_FEATURE_DETAILS = {
    "accurate_passes_p90": ("Accurate passes / 90", "Completed passes per 90 minutes played."),
    "accurate_pass_pct": (
        "Pass accuracy",
        "Minutes-weighted mean of match pass-accuracy percentages; not a count rate.",
    ),
    "final_third_passes_p90": (
        "Final-third passes / 90",
        "Completed passes into the attacking final third per 90 minutes.",
    ),
    "accurate_long_balls_p90": (
        "Accurate long balls / 90",
        "Completed long passes per 90 minutes.",
    ),
    "chances_created_p90": (
        "Chances created / 90",
        "Chances created for teammates per 90 minutes.",
    ),
    "xa_p90": ("Expected assists / 90", "Expected-assist value created per 90 minutes."),
    "successful_dribbles_p90": (
        "Successful dribbles / 90",
        "Successful dribbles per 90 minutes.",
    ),
    "touches_opposition_box_p90": (
        "Touches in opposition box / 90",
        "Touches in the opponent's penalty area per 90 minutes.",
    ),
    "accurate_crosses_p90": (
        "Accurate crosses / 90",
        "Completed crosses per 90 minutes.",
    ),
    "xg_p90": ("Expected goals / 90", "Expected-goals value from shots per 90 minutes."),
    "total_shots_p90": ("Shots / 90", "Total shots per 90 minutes."),
    "shots_on_target_p90": ("Shots on target / 90", "Shots on target per 90 minutes."),
    "xgot_p90": (
        "Expected goals on target / 90",
        "Post-shot expected-goals value for on-target shots per 90 minutes.",
    ),
    "tackles_won_p90": ("Tackles won / 90", "Tackles won per 90 minutes."),
    "interceptions_p90": ("Interceptions / 90", "Interceptions per 90 minutes."),
    "blocks_p90": ("Blocks / 90", "Shots or passes blocked per 90 minutes."),
    "clearances_p90": ("Clearances / 90", "Clearances per 90 minutes."),
    "recoveries_p90": ("Recoveries / 90", "Possession recoveries per 90 minutes."),
    "duels_won_p90": ("Duels won / 90", "Duels won per 90 minutes."),
}
_GROUP_TITLES = {
    "passing": "Passing",
    "defending": "Defending",
    "creation": "Creation",
    "shooting": "Shooting",
}


def _fig_to_png_bytes(fig: plt.Figure) -> bytes:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=160, facecolor=fig.get_facecolor())
    buf.seek(0)
    return buf.getvalue()


def _reset_filters() -> None:
    for key in list(st.session_state):
        if key.startswith(("similarity_", "target_player_")):
            del st.session_state[key]


def _metric_score_table(
    target_row: pd.Series,
    feature_groups: dict[str, list[str]],
    group_weights: dict[str, float],
    available_columns: set[str],
) -> str:
    rows = []
    for group, configured_features in feature_groups.items():
        present_features = [name for name in configured_features if name in available_columns]
        title = _GROUP_TITLES.get(group, group.replace("_", " ").title())
        color = _GROUP_COLORS.get(group, "#3d4d62")
        score = float(target_row.get(f"{group}_score", 5.0))
        score_pct = max(0.0, min(100.0, score * 10.0))
        weight = max(0.0, float(group_weights.get(group, 1.0)))
        pills = "".join(
            f'<span title="{html.escape(_FEATURE_DETAILS.get(name, (name, ""))[1], quote=True)}" '
            f'style="display:inline-block;margin:2px 4px 2px 0;padding:3px 8px;'
            f'border-radius:999px;background:#252d39;color:#e5eaf1;white-space:nowrap;">'
            f"{html.escape(_FEATURE_DETAILS.get(name, (name, ''))[0])}</span>"
            for name in present_features
        )
        if not pills:
            pills = '<span style="color:#aeb8c6;">No available input columns</span>'
        rows.append(
            "<tr>"
            f'<td style="white-space:nowrap;"><span style="display:inline-block;padding:4px 9px;'
            f'border-radius:999px;background:{color};color:#f5f7fa;font-weight:700;">'
            f"{html.escape(title)}</span></td>"
            f'<td style="min-width:190px;"><div style="display:flex;align-items:center;gap:9px;">'
            f'<div role="progressbar" aria-label="{html.escape(title)} score" aria-valuemin="0" '
            f'aria-valuemax="10" aria-valuenow="{score:.2f}" style="height:9px;flex:1;'
            f'background:#252d39;border-radius:999px;overflow:hidden;">'
            f'<div style="height:100%;width:{score_pct:.1f}%;background:{color};"></div></div>'
            f'<strong style="min-width:42px;text-align:right;">{score:.2f}/10</strong></div></td>'
            f'<td style="min-width:300px;">{pills}</td>'
            f'<td style="white-space:nowrap;"><span style="display:inline-block;'
            f'padding:3px 8px;'
            f'border:1px solid #394150;border-radius:999px;color:#c1c9d4;">'
            f"Similarity weight {weight:.1f}x</span></td>"
            "</tr>"
        )
    return (
        '<div style="overflow-x:auto;">'
        '<table style="width:100%;border-collapse:separate;border-spacing:0 5px;'
        'font-size:12.5px;color:#f2f5f9;">'
        '<thead><tr style="color:#aeb8c6;text-align:left;">'
        '<th style="padding:8px 10px;">Metric group</th>'
        '<th style="padding:8px 10px;">Target score</th>'
        '<th style="padding:8px 10px;">Input features</th>'
        '<th style="padding:8px 10px;">Similarity weighting</th>'
        f"</tr></thead><tbody>{''.join(rows)}</tbody></table></div>"
    )


def _feature_definition_table(
    feature_groups: dict[str, list[str]], available_columns: set[str]
) -> str:
    rows = []
    for group, configured_features in feature_groups.items():
        title = _GROUP_TITLES.get(group, group.replace("_", " ").title())
        color = _GROUP_COLORS.get(group, "#3d4d62")
        for name in configured_features:
            if name not in available_columns:
                continue
            label, description = _FEATURE_DETAILS.get(
                name,
                (name.replace("_", " ").title(), "Feature supplied by the season's player data."),
            )
            calculation = (
                "Minutes-weighted mean: Σ(match accuracy x minutes) / Σ(minutes)."
                if name == "accurate_pass_pct"
                else "Season count/value total / total minutes played x 90."
            )
            rows.append(
                "<tr>"
                f'<td style="white-space:nowrap;"><span style="display:inline-block;'
                f'padding:3px 8px;'
                f'border-radius:999px;background:{color};color:#f5f7fa;font-size:11px;">'
                f"{html.escape(title)}</span></td>"
                f'<td style="min-width:190px;font-weight:600;">{html.escape(label)}</td>'
                f'<td style="min-width:270px;color:#c1c9d4;">{html.escape(description)}</td>'
                f'<td style="min-width:290px;color:#c1c9d4;">{html.escape(calculation)}</td>'
                "</tr>"
            )
    return (
        '<div style="overflow-x:auto;">'
        '<table style="width:100%;border-collapse:separate;border-spacing:0 3px;'
        'font-size:12.5px;color:#f2f5f9;">'
        '<thead><tr style="color:#aeb8c6;text-align:left;">'
        '<th style="padding:7px 9px;">Group</th>'
        '<th style="padding:7px 9px;">Input metric</th>'
        '<th style="padding:7px 9px;">What it measures</th>'
        '<th style="padding:7px 9px;">Feature calculation</th>'
        f"</tr></thead><tbody>{''.join(rows)}</tbody></table></div>"
    )


def render_page() -> None:
    cfg = get_similarity_cfg()
    seasons = fetch_similarity_seasons()
    if not seasons:
        st.info("No player feature data available yet.")
        return

    title_col, actions_col = st.columns([6.6, 3.4], vertical_alignment="center")
    with title_col:
        st.title("Player Similarity", icon=":material/groups:")
        context_line = st.empty()
    with actions_col:
        action_row = st.container(
            horizontal=True,
            horizontal_alignment="right",
            vertical_alignment="center",
            gap="small",
            wrap=False,
        )
    with action_row:
        st.button(
            "Reset",
            icon=":material/restart_alt:",
            type="secondary",
            on_click=_reset_filters,
            help="Reset the target and similarity filters.",
        )

    sel_season = seasons[0]
    toolbar = st.columns([1.5, 1.5, 2], vertical_alignment="bottom", gap="medium")

    features_df = fetch_player_features(sel_season)
    if features_df.empty:
        st.info("No player features available for this season.")
        return

    max_mins = max(int(features_df["minutes"].max()), cfg.min_minutes)
    default_mins = min(cfg.min_minutes, max_mins)
    position_groups = {"FW": "FWD", "MF": "MID", "DF": "DEF", "GK": "GKP"}
    available_groups = set(features_df["position_group"].dropna().astype(str))
    position_labels = {
        label: group for label, group in position_groups.items() if group in available_groups
    }
    position_options = list(position_labels)
    position_key = f"similarity_positions_{sel_season}"
    selected_positions = st.session_state.get(position_key, position_options) or position_options
    allowed_groups = [position_labels[position] for position in selected_positions]
    position_features = features_df.loc[features_df["position_group"].isin(allowed_groups)].copy()

    with toolbar[2]:
        filters_panel = st.popover("Filters", icon=":material/tune:", width="stretch")
    with filters_panel:
        st.caption("Tune player eligibility and similarity scoring.")
        filter_col, count_col = st.columns(2)
        with filter_col:
            min_minutes = st.slider(
                "Minimum minutes",
                min_value=90,
                max_value=max_mins,
                value=default_mins,
                step=45,
                key=f"similarity_min_minutes_{sel_season}",
            )
        with count_col:
            top_k = st.slider(
                "Similar players",
                min_value=5,
                max_value=20,
                value=cfg.default_display_k,
                key=f"similarity_top_k_{sel_season}",
            )

        scope = st.pills(
            "Comparison scope",
            options=["Same position", "All positions"],
            selection_mode="single",
            default="Same position" if cfg.same_position_group_default else "All positions",
            required=True,
            key=f"similarity_position_scope_{sel_season}",
            width="stretch",
            wrap=True,
        )
        same_pos = scope == "Same position"

        with st.container(border=True):
            st.markdown("**Feature group weights**")
            weight_cols = st.columns(2)
            weights = {}
            for idx, grp in enumerate(("passing", "creation", "shooting", "defending")):
                with weight_cols[idx % 2]:
                    weights[grp] = st.slider(
                        grp.title(),
                        min_value=0.0,
                        max_value=2.0,
                        value=float(cfg.group_weights.get(grp, 1.0)),
                        step=0.1,
                        key=f"similarity_weight_{sel_season}_{grp}",
                    )

    eligible = position_features.loc[position_features["minutes"] >= min_minutes].sort_values(
        ["minutes", "player_name"], ascending=[False, True]
    )
    if len(eligible) < 2:
        st.warning("Fewer than 2 players meet the minimum minutes threshold. Lower the slider.")
        return

    player_ids = eligible["player_id"].astype(str).tolist()
    player_names = {str(r.player_id): str(r.player_name) for r in eligible.itertuples(index=False)}
    target_key = f"target_player_{sel_season}"
    if st.session_state.get(target_key) not in player_ids:
        st.session_state[target_key] = player_ids[0]
    with toolbar[0]:
        target_id = st.selectbox(
            "Target player",
            options=player_ids,
            format_func=lambda pid: player_names.get(pid, pid),
            key=target_key,
        )
    with toolbar[1]:
        st.pills(
            "Player positions",
            options=position_options,
            selection_mode="multi",
            default=position_options,
            key=position_key,
            label_visibility="collapsed",
            width="stretch",
            wrap=True,
        )

    # Recompute scores & similarity live so user weight/minutes changes update immediately
    scores_df, sim_df = compute_similarity_and_scores(
        features_df=position_features,
        cfg=cfg,
        min_minutes=min_minutes,
        same_position_group=same_pos,
        group_weights=weights,
        top_k=top_k,
        target_player_id=target_id,
    )

    if scores_df.empty or sim_df.empty:
        st.warning("No comparable players found under the current filters.")
        return

    target_row = scores_df.loc[scores_df["player_id"].astype(str) == str(target_id)].iloc[0]
    target_features = eligible.loc[eligible["player_id"].astype(str) == str(target_id)].iloc[0]
    context_line.caption(
        f"{season_label(sel_season)}  ·  {target_row['player_name']}  ·  "
        f"{target_features['team_initials']}  ·  {target_row['position_group']}  ·  "
        f"{int(target_row['minutes']):,} minutes"
    )

    section_col, mode_col = st.columns([4, 2], vertical_alignment="center")
    with section_col:
        st.subheader("Closest player matches")
        st.caption(f"{len(sim_df)} ranked comparisons · scores shown as category deltas")
    with mode_col, st.container(
        horizontal=True,
        horizontal_alignment="right",
        vertical_alignment="center",
        gap="small",
        wrap=False,
    ):
        sortable_view = st.toggle(
            "Sortable dataframe",
            value=False,
            key="similarity_sortable_view",
        )
    st.markdown(
        """<style>
        .st-key-similarity_sortable_view [data-baseweb="switch"] {
            transform: scale(1.2);
            transform-origin: right center;
        }
        </style>""",
        unsafe_allow_html=True,
    )

    if not sortable_view:
        html_str = build_similarity_html(
            target_row=target_row,
            sim_df=sim_df,
            low_minutes_flag=cfg.low_minutes_flag,
            near_zero_threshold=cfg.near_zero_score_threshold,
            logos=fetch_team_logos(),
        )
        with st.container(border=True):
            st.markdown(html_str, unsafe_allow_html=True)
    else:
        display_cols = [
            "rank",
            "player_b_name",
            "player_b_team_initials",
            "player_b_position_group",
            "player_b_minutes",
            "similarity_pct",
            "passing_score",
            "defending_score",
            "creation_score",
            "shooting_score",
            "passing_delta",
            "defending_delta",
            "creation_delta",
            "shooting_delta",
        ]
        delta_cols = [
            "passing_delta",
            "defending_delta",
            "creation_delta",
            "shooting_delta",
        ]
        display_labels = {
            "rank": "Rank",
            "player_b_name": "Player",
            "player_b_team_initials": "Club",
            "player_b_position_group": "Position",
            "player_b_minutes": "Minutes",
            "similarity_pct": "Similarity",
            "passing_score": "Passing",
            "defending_score": "Defending",
            "creation_score": "Creation",
            "shooting_score": "Shooting",
            "passing_delta": "Passing Δ",
            "defending_delta": "Defending Δ",
            "creation_delta": "Creation Δ",
            "shooting_delta": "Shooting Δ",
        }
        display_df = sim_df[display_cols].rename(columns=display_labels)
        delta_cols = ["Passing Δ", "Defending Δ", "Creation Δ", "Shooting Δ"]
        heatmap_table = display_df.style.background_gradient(
            cmap="RdYlGn",
            subset=delta_cols,
            vmin=-30,
            vmax=30,
            axis=None,
        ).format(
            {
                "Minutes": "{:,.0f}",
                "Similarity": "{:.1f}%",
                "Passing": "{:.2f}",
                "Defending": "{:.2f}",
                "Creation": "{:.2f}",
                "Shooting": "{:.2f}",
                "Passing Δ": "{:+.1f}",
                "Defending Δ": "{:+.1f}",
                "Creation Δ": "{:+.1f}",
                "Shooting Δ": "{:+.1f}",
            }
        )
        st.dataframe(heatmap_table, width="stretch", hide_index=True)

    st.subheader("How the scores are calculated")
    st.caption(
        "A model walkthrough inspired by the linked article, with formulas matched to this app's "
        "actual implementation."
    )
    with st.container(border=True):
        st.markdown("#### Category scores for the target player")
        st.markdown(
            _metric_score_table(
                target_row,
                cfg.feature_groups,
                weights,
                set(position_features.columns),
            ),
            unsafe_allow_html=True,
        )
        st.caption(
            "Bars show the target's 0-10 population-percentile score. Input pills list the "
            "available features in each group; similarity weights affect ranking, not these scores."
        )

        st.markdown("#### Feature definitions and per-90 calculations")
        st.markdown(
            _feature_definition_table(cfg.feature_groups, set(position_features.columns)),
            unsafe_allow_html=True,
        )
        st.markdown(
            """
            #### Similarity, ranking, and score differences

            1. **Eligible population:** players must meet the selected position filter and the
               minimum-minutes threshold. When *Same position* is selected, only players in the
               target's position group can be candidates; the target is never compared with
               themself.
            2. **Outlier handling and standardization:** each configured feature is clipped to its
               population's configured lower and upper quantiles (currently the 1st and 99th
               percentiles), then standardized as
               `z = (clipped value - population mean) / population standard deviation`. A
               constant feature becomes zero.
            3. **Group ratings:** take the mean of a player's available z-scores in each group, rank
               that mean across the eligible population using average ranks for ties, then scale the
               percentile to 0-10. These are relative ratings, not raw-stat totals; a group with no
               available input features defaults to the midpoint of the display range.
            4. **Similarity vector:** multiply each feature z by the square root of its group's
               non-negative weight. Similarity is `100 x clip(cosine(target, candidate), 0, 1)`.
               A weight of zero removes that group from the vector; changing weights does not change
               the four group ratings above.
            5. **Ranking:** candidates are ordered by cosine similarity (highest first), then
               minutes played (highest first), then player ID as a stable tie-break. *Similar
               players* sets result count. Euclidean distance is also calculated as a diagnostic
               rank but does not determine the displayed order.
            6. **Category deltas:** normally
               `(candidate score - target score) / target score x 100`.
               If the target score is below the configured near-zero threshold, the display switches
               to the absolute point difference instead. A negative delta means the target's score
               is higher.

            The linked
            [Player Similarity Models article](https://steveaq.github.io/Player-Similarity-Models/)
            describes a different approach using min-max scaling, PCA/K-means, and Euclidean
            distances in reduced space. This app's primary ranking instead uses weighted cosine
            similarity over the full standardized feature vector.
            """
        )

    fig = render_similarity_figure(
        target_row=target_row,
        sim_df=sim_df,
        season_label=season_label(sel_season),
        low_minutes_flag=cfg.low_minutes_flag,
        near_zero_threshold=cfg.near_zero_score_threshold,
        logos=fetch_team_logos(),
    )
    png_bytes = _fig_to_png_bytes(fig)
    plt.close(fig)

    with action_row:
        st.download_button(
            "Download CSV",
            sim_df.to_csv(index=False).encode("utf-8"),
            file_name=f"similarity_{target_id}_{sel_season}.csv",
            mime="text/csv",
            icon=":material/download:",
            type="secondary",
        )
        st.download_button(
            "Download PNG",
            png_bytes,
            file_name=f"similarity_{target_id}_{sel_season}.png",
            mime="image/png",
            icon=":material/image:",
            type="secondary",
        )


render_page()

"""Output 1: Athletic-style Premier League shot map page (all filters live at the top)."""

from __future__ import annotations

import io
import math

import matplotlib.pyplot as plt
import streamlit as st
from app.data_access import (
    fetch_player_features,
    fetch_player_shots,
    fetch_seasons,
    fetch_shooting_summary,
    fetch_team_logos,
)

from shotlab.transform.shots import compute_player_shooting_summary
from shotlab.viz import render_shotmap_figure


def _fig_to_png_bytes(fig: plt.Figure) -> bytes:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=160, facecolor=fig.get_facecolor())
    buf.seek(0)
    return buf.getvalue()


def _round_bounds(lo: float, hi: float, step: float = 0.5) -> tuple[float, float]:
    """Round slider bounds outwards to the step so min/max values are never cut off."""
    lo_r, hi_r = math.floor(lo / step) * step, math.ceil(hi / step) * step
    return float(lo_r), float(hi_r if hi_r > lo_r else lo_r + step)


def _reset_filters() -> None:
    st.session_state["shotmap_team"] = "ALL"
    st.session_state["exclude_penalties"] = True
    st.session_state["scorers_only"] = False
    filter_prefixes = (
        "shotmap_player_",
        "player_dist_",
        "avg_dist_",
        "shot_dist_",
        "sd_",
        "minute_range_",
        "mn_",
        "situation_",
        "body_part_",
        "result_",
    )
    for key in list(st.session_state):
        if key.startswith(filter_prefixes):
            del st.session_state[key]


def render_page() -> None:
    seasons_df = fetch_seasons()
    if seasons_df.empty:
        st.info("No seasons available in warehouse.")
        return

    # Season is no longer a filter: always show the current season (latest one as a fallback)
    current = seasons_df.loc[seasons_df["is_current"].astype(bool)]
    row = current.iloc[0] if not current.empty else seasons_df.sort_values("season").iloc[-1]
    season, season_label = int(row["season"]), str(row["season_label"])

    mart = fetch_shooting_summary(season)
    if mart.empty:
        st.info(f"No shooting data available for {season_label}.")
        return

    title_col, actions_col = st.columns([7.4, 2.6], vertical_alignment="center")
    with title_col:
        st.title("Premier League Shot Map", icon=":material/sports_soccer:")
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
            help="Reset the team, player, and shot filters.",
        )

    toolbar = st.columns([1.5, 1.5, 2], vertical_alignment="bottom", gap="medium")

    # ---- Team-level filters ---------------------------------------------------------------
    exclude_penalties = bool(st.session_state.get("exclude_penalties", True))
    scorers_only = bool(st.session_state.get("scorers_only", False))
    shots_col = "np_shots" if exclude_penalties else "shots"
    goals_col = "np_goals" if exclude_penalties else "goals"

    teams = sorted(
        {(str(t), str(n)) for t, n in zip(mart["team_id"], mart["team_name"], strict=True)},
        key=lambda x: x[1],
    )
    team_names = {"ALL": "All teams", **dict(teams)}
    team_ids = ["ALL", *[t[0] for t in teams]]
    if st.session_state.get("shotmap_team", "ALL") not in team_ids:
        st.session_state.pop("shotmap_team", None)
    with toolbar[0]:
        selected_team = st.selectbox(
            "Team",
            team_ids,
            format_func=lambda t: team_names.get(t, t),
            key="shotmap_team",
        )

    with toolbar[2]:
        filters_panel = st.popover("Filters", icon=":material/tune:", width="stretch")
    with filters_panel:
        st.caption("Choose which shots to include. Empty pill selections include all values.")
        flag_col1, flag_col2 = st.columns(2)
        with flag_col1:
            exclude_penalties = st.toggle(
                "Exclude penalties", value=True, key="exclude_penalties"
            )
        with flag_col2:
            scorers_only = st.toggle("Scorers only", value=False, key="scorers_only")

    shots_col = "np_shots" if exclude_penalties else "shots"
    goals_col = "np_goals" if exclude_penalties else "goals"

    # ---- One row per player (summed over clubs for "All teams", so January movers are one row)
    team_mart = mart if selected_team == "ALL" else mart.loc[mart["team_id"] == selected_team]
    team_mart = team_mart.loc[team_mart[shots_col] > 0].copy()
    if scorers_only:
        team_mart = team_mart.loc[team_mart[goals_col] > 0].copy()

    if selected_team == "ALL" and not team_mart.empty:
        agg_df = (
            team_mart.groupby("player_id", as_index=False)
            .agg(
                player_name=("player_name", "first"),
                team_id=("team_id", lambda s: "ALL" if len(set(s)) > 1 else s.iloc[0]),
                logo_team_id=("team_id", "last"),  # badge of the latest club
                team_name=("team_name", lambda s: " / ".join(dict.fromkeys(s))),
                team_initials=("team_initials", "last"),
                team_color=("team_color", "last"),
                minutes=("minutes", "sum"),
                shots=(shots_col, "sum"),
                goals=(goals_col, "sum"),
            )
            .sort_values(["shots", "goals", "player_name"], ascending=[False, False, True])
        )
    else:
        # assign() overwrites the shots/goals columns; rename() would create duplicates
        agg_df = team_mart.assign(
            shots=team_mart[shots_col],
            goals=team_mart[goals_col],
            logo_team_id=team_mart["team_id"],
        ).sort_values(["shots", "goals", "player_name"], ascending=[False, False, True])

    if agg_df.empty:
        st.warning("No players match the current team/scorer filters.")
        return

    players = agg_df
    if players.empty:
        st.warning("No players match the current team/scorer filters.")
        return

    # ---- Player dropdown: name and position, scoped to the selected team --------------------
    meta = {str(r.player_id): r for r in players.itertuples(index=False)}
    features_df = fetch_player_features(season)
    position_by_name: dict[str, str] = {}
    if not features_df.empty and {"player_name", "position_group"}.issubset(
        features_df.columns
    ):
        position_by_name = dict(
            zip(
                features_df["player_name"].astype(str).str.casefold(),
                features_df["position_group"].astype(str),
                strict=True,
            )
        )
    position_labels = {"FWD": "FW", "GKP": "GK", "DEF": "DF", "MID": "MF"}

    player_key = f"shotmap_player_{selected_team}"
    if st.session_state.get(player_key) not in meta:
        st.session_state[player_key] = next(iter(meta))

    def _format_player(player_id: str) -> str:
        player_name = str(meta[player_id].player_name)
        position = position_by_name.get(player_name.casefold())
        if position is None:
            return player_name
        return f"{player_name} ({position_labels.get(position, position)})"

    with toolbar[1]:
        player_id = st.selectbox(
            "Player",
            list(meta),
            format_func=_format_player,
            key=player_key,
        )
    p_row = meta[player_id]

    raw_shots = fetch_player_shots(
        season, player_id, None if selected_team == "ALL" else selected_team
    )
    if raw_shots.empty:
        st.info("No shot events available for this player.")
        return

    # ---- Shot-level filters span the full page width and reset per player --------------------
    k = f"{player_id}_{selected_team}"
    s_min, s_max = _round_bounds(
        float(raw_shots["distance_yards"].min()), float(raw_shots["distance_yards"].max())
    )
    with filters_panel:
        st.divider()
        st.markdown("**Shot details**")
        shot_col, minute_col = st.columns(2)
        with shot_col:
            shot_dist = st.slider(
                "Shot distance (yards)",
                s_min,
                s_max,
                (s_min, s_max),
                step=0.5,
                key=f"shot_dist_{k}",
            )
        with minute_col:
            minutes_rng = st.slider(
                "Minute range", 0, 120, (0, 120), key=f"minute_range_{k}"
            )

        situations = sorted(raw_shots["situation"].dropna().astype(str).unique().tolist())
        selected_situations = st.pills(
            "Situation",
            situations,
            selection_mode="multi",
            key=f"situation_{k}",
            help="Leave empty to include every situation.",
            width="stretch",
            wrap=True,
        )
        body_parts = sorted(raw_shots["body_part"].dropna().astype(str).unique().tolist())
        selected_body_parts = st.pills(
            "Body part",
            body_parts,
            selection_mode="multi",
            key=f"body_part_{k}",
            help="Leave empty to include every body part.",
            width="stretch",
            wrap=True,
        )
        results = sorted(raw_shots["result"].dropna().astype(str).unique().tolist())
        selected_results = st.pills(
            "Result",
            results,
            selection_mode="multi",
            key=f"result_{k}",
            help="Leave empty to include every result.",
            width="stretch",
            wrap=True,
        )

    filtered_situations = selected_situations or situations
    filtered_body_parts = selected_body_parts or body_parts
    filtered_results = selected_results or results
    shots = raw_shots.loc[
        raw_shots["distance_yards"].between(*shot_dist)
        & raw_shots["minute"].between(*minutes_rng)
        & raw_shots["situation"].isin(filtered_situations)
        & raw_shots["body_part"].isin(filtered_body_parts)
        & raw_shots["result"].isin(filtered_results)
    ].copy()

    active_filters = []
    if exclude_penalties:
        active_filters.append("Penalties excluded")
    if scorers_only:
        active_filters.append("Scorers only")
    if shot_dist != (s_min, s_max):
        active_filters.append(f"Shot distance {shot_dist[0]:g}-{shot_dist[1]:g} yd")
    if minutes_rng != (0, 120):
        active_filters.append(f"Minutes {minutes_rng[0]}-{minutes_rng[1]}")
    for label, selected in (
        ("Situation", selected_situations),
        ("Body part", selected_body_parts),
        ("Result", selected_results),
    ):
        if selected:
            active_filters.append(f"{label}: {', '.join(selected)}")
    context = [season_label, team_names[selected_team], str(p_row.player_name), *active_filters]
    context_line.caption("  ·  ".join(context))

    # Same transform as the pipeline, so the stats panel always matches the filtered dots
    summary = compute_player_shooting_summary(
        shots, minutes=int(p_row.minutes), exclude_penalties=exclude_penalties
    )

    # Chart title/subtitle/badge are built from the selected player and club (dynamic)
    fig = render_shotmap_figure(
        shots_df=shots,
        player_name=str(p_row.player_name),
        team_name=str(p_row.team_name),
        team_initials=str(p_row.team_initials),
        team_color=str(p_row.team_color),
        team_logo_b64=fetch_team_logos().get(str(p_row.logo_team_id)),
        season_label=season_label,
        minutes=int(p_row.minutes),
        exclude_penalties=exclude_penalties,
        summary=summary,
    )
    png = _fig_to_png_bytes(fig)
    plt.close(fig)
    with action_row:
        st.download_button(
            "Download PNG",
            png,
            file_name=f"shotmap_{player_id}_{season}.png",
            mime="image/png",
            icon=":material/download:",
            type="secondary",
        )

    with st.container(border=True):
        st.image(png, width="stretch")

    g90 = f"{summary.goals_per_90:.2f}" if summary.goals_per_90 is not None else "n/a"
    xg90 = f"{summary.xg_per_90:.2f}" if summary.xg_per_90 is not None else "n/a"
    avg_d = f"{summary.avg_distance_yards:.1f} yds" if summary.avg_distance_yards else "n/a"
    st.caption(
        f"Summary: {summary.shots} shots, {summary.goals} goals ({g90}/90), "
        f"{summary.xg:.2f} xG ({xg90}/90), average distance {avg_d}."
    )


render_page()
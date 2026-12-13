"""Visualization and Streamlit AppTest smoke tests."""

from __future__ import annotations

import io
from pathlib import Path

import matplotlib.pyplot as plt
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from shotlab.load import DuckDBRepository
from shotlab.settings import PROJECT_ROOT, Settings, get_settings, load_similarity_config
from shotlab.transform import compute_similarity_and_scores
from shotlab.viz import build_similarity_html, render_shotmap_figure, render_similarity_figure


def test_viz_renders_png_bytes(built_demo_settings: Settings) -> None:
    repo = DuckDBRepository(built_demo_settings)
    shots = repo.get_player_shots(2022, "8260")
    fig = render_shotmap_figure(
        shots_df=shots,
        player_name="Erling Haaland",
        team_name="Manchester City",
        team_initials="MCI",
        team_color="#6CABDD",
        season_label="2022/23",
        minutes=900,
        exclude_penalties=True,
    )
    buf = io.BytesIO()
    fig.savefig(buf, format="png")
    plt.close(fig)
    assert len(buf.getvalue()) > 5_000

    feats = repo.get_player_features()
    cfg = load_similarity_config(PROJECT_ROOT)
    scores_df, sim_df = compute_similarity_and_scores(
        feats, cfg, min_minutes=450, target_player_id="17"
    )
    target_row = scores_df.loc[scores_df["player_id"] == "17"].iloc[0]

    html_str = build_similarity_html(target_row, sim_df)
    assert "Bukayo Saka" in html_str
    assert "border-radius:5px;padding:7px 8px;" in html_str

    fig2 = render_similarity_figure(target_row, sim_df, season_label="2026/27")
    buf2 = io.BytesIO()
    fig2.savefig(buf2, format="png")
    plt.close(fig2)
    assert len(buf2.getvalue()) > 5_000


def test_streamlit_empty_state(tmp_settings: Settings) -> None:
    get_settings.cache_clear()
    st.cache_resource.clear()
    st.cache_data.clear()
    at = AppTest.from_file(str(PROJECT_ROOT / "app" / "streamlit_app.py"), default_timeout=20)
    at.run()
    assert not at.exception
    assert any("No warehouse data found" in w.value for w in at.warning)


@pytest.mark.parametrize(
    "view_rel",
    [
        "app/views/shot_map.py",
        "app/views/player_similarity.py",
        "app/views/glossary.py",
    ],
)
def test_streamlit_views_render_without_error(built_demo_settings: Settings, view_rel: str) -> None:
    get_settings.cache_clear()
    st.cache_resource.clear()
    st.cache_data.clear()
    view_path = Path(PROJECT_ROOT) / view_rel
    at = AppTest.from_file(str(view_path), default_timeout=25)
    at.run()
    assert not at.exception

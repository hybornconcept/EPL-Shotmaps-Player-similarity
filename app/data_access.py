"""Cached repository accessors for the Streamlit application."""

from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st

from shotlab.load import BigQueryRepository, DuckDBRepository, Repository
from shotlab.settings import SimilarityConfig, get_settings, load_similarity_config

CACHE_TTL_SECONDS = 6 * 3600


def _gcp_credentials_info() -> dict[str, Any] | None:
    """Service-account dict from Streamlit secrets ([gcp_service_account]) if present."""
    try:
        if "gcp_service_account" in st.secrets:
            return dict(st.secrets["gcp_service_account"])
    except Exception:  # no secrets file locally
        return None
    return None


@st.cache_resource
def get_repo() -> Repository:
    """Return the cached repository for SHOTLAB_BACKEND (duckdb locally, bigquery in cloud)."""
    settings = get_settings()
    if settings.backend == "bigquery":
        return BigQueryRepository(settings, credentials_info=_gcp_credentials_info())
    return DuckDBRepository(settings)


@st.cache_data(ttl=300)
def fetch_has_data() -> bool:
    return get_repo().has_data()


@st.cache_data(ttl=CACHE_TTL_SECONDS)
def fetch_seasons() -> pd.DataFrame:
    return get_repo().get_seasons()


@st.cache_data(ttl=CACHE_TTL_SECONDS)
def fetch_shooting_summary(season: int) -> pd.DataFrame:
    return get_repo().get_shooting_summary_for_season(season)


@st.cache_data(ttl=CACHE_TTL_SECONDS)
def fetch_player_shots(season: int, player_id: str, team_id: str | None) -> pd.DataFrame:
    return get_repo().get_player_shots(season, player_id, team_id)


@st.cache_data(ttl=CACHE_TTL_SECONDS)
def fetch_player_features(season: int | None = None) -> pd.DataFrame:
    return get_repo().get_player_features(season)


@st.cache_data(ttl=CACHE_TTL_SECONDS)
def fetch_similarity_seasons() -> list[int]:
    return get_repo().get_similarity_seasons()


@st.cache_data(ttl=60)
def fetch_pipeline_runs(limit: int = 20) -> pd.DataFrame:
    return get_repo().get_pipeline_runs(limit=limit)


@st.cache_data(ttl=60)
def fetch_latest_dq_results() -> pd.DataFrame:
    return get_repo().get_latest_dq_results()


@st.cache_data(ttl=60)
def fetch_table_row_counts() -> pd.DataFrame:
    return get_repo().get_table_row_counts()


@st.cache_data(ttl=24 * 3600)
def fetch_team_logos() -> dict[str, str]:
    """team_id -> base64 PNG badge (empty if essentials have not been run; app shows initials)."""
    df = get_repo().get_team_logos()
    return {str(r.team_id): str(r.logo_png_b64) for r in df.itertuples(index=False)}


def get_similarity_cfg() -> SimilarityConfig:
    return load_similarity_config(get_settings().root_dir)

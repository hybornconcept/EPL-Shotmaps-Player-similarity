"""Shared pytest fixtures for shotlab ETL and Streamlit tests."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest

_mpl_cache = Path(tempfile.gettempdir()) / "shotlab_pytest_mpl"
_mpl_cache.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("MPLCONFIGDIR", str(_mpl_cache))
os.environ.setdefault("MPLBACKEND", "Agg")

from shotlab.settings import PROJECT_ROOT, Settings, get_settings  # noqa: E402
from shotlab.transform import run_transform, seed_demo_raw  # noqa: E402


@pytest.fixture()
def tmp_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    """Return Settings writing data/ into a temporary directory."""
    data_dir = tmp_path / "data"
    monkeypatch.setenv("SHOTLAB_DATA_DIR", str(data_dir))
    monkeypatch.setenv("SHOTLAB_BACKEND", "duckdb")
    get_settings.cache_clear()
    return Settings(
        root_dir=PROJECT_ROOT,
        data_dir=data_dir,
        config_dir=Path("config"),
        sql_dir=Path("sql"),
    )


@pytest.fixture()
def built_demo_settings(tmp_settings: Settings) -> Settings:
    """Seed demo raw data and run the full ETL transform in tmp_path."""
    seed_demo_raw(tmp_settings)
    run_transform(tmp_settings)
    return tmp_settings

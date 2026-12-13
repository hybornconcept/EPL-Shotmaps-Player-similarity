"""Reference tables (clubs/players/fixtures), staged extraction and settings precedence."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pandas as pd
import pytest
import respx

import shotlab.settings as settings_module
from shotlab.extract import extract_season
from shotlab.load import publish_to_bigquery
from shotlab.settings import Settings, describe_settings
from shotlab.transform.reference import build_reference_tables

LEAGUE = {
    "dates": [
        {
            "id": "1",
            "isResult": True,
            "datetime": "2026-08-22 14:00:00",
            "h": {"title": "Arsenal"},
            "a": {"title": "Chelsea"},
            "goals": {"h": "2", "a": "1"},
            "xG": {"h": "1.9", "a": "0.7"},
        },
        {
            "id": "2",
            "isResult": False,
            "datetime": "2026-12-26 15:00:00",
            "h": {"title": "Chelsea"},
            "a": {"title": "Arsenal"},
            "goals": {"h": None, "a": None},
            "xG": {"h": None, "a": None},
        },
    ]
}
BOOT = {
    "teams": [{"id": 1, "name": "Arsenal", "short_name": "ARS"}],
    "elements": [
        {
            "id": 7,
            "first_name": "Bukayo",
            "second_name": "Saka",
            "web_name": "Saka",
            "team": 1,
            "element_type": 3,
            "now_cost": 101,
            "total_points": 88,
            "status": "a",
        }
    ],
}


@respx.mock
def test_bootstrap_stage_is_two_requests_and_builds_reference(tmp_settings: Settings) -> None:
    league = respx.get("https://understat.com/getLeagueData/EPL/2026").mock(
        return_value=httpx.Response(200, json=LEAGUE)
    )
    boot = respx.get("https://fantasy.premierleague.com/api/bootstrap-static/").mock(
        return_value=httpx.Response(200, json=BOOT)
    )
    cfg = tmp_settings.model_copy(
        update={"ingest": tmp_settings.ingest.model_copy(update={"min_delay_seconds": 0.0})}
    )
    extract_season(cfg, 2026, sources=("fpl_api", "understat_league"))
    assert league.call_count == 1 and boot.call_count == 1  # no per-match requests

    counts = build_reference_tables(cfg)
    assert counts["teams"] >= 20 and counts["fpl_players"] == 1 and counts["fixtures"] == 2
    players = pd.read_parquet(cfg.warehouse_dir / "fpl_players.parquet")
    assert players.iloc[0]["price_m"] == pytest.approx(10.1)
    assert players.iloc[0]["team_id"] == "arsenal"
    fx = pd.read_parquet(cfg.warehouse_dir / "fixtures.parquet")
    done = fx.loc[fx["is_finished"]].iloc[0]
    assert (done["home_team_id"], int(done["home_goals"]), int(done["away_goals"])) == (
        "arsenal",
        2,
        1,
    )
    assert fx.loc[~fx["is_finished"]].iloc[0]["home_goals"] is pd.NA

    summary = publish_to_bigquery(cfg, dry_run=True, tables=("teams", "fixtures", "fpl_players"))
    assert set(summary.table_rows) == {"teams", "fixtures", "fpl_players"}


def test_env_overrides_dotenv_and_yaml(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dotenv_path = tmp_path / ".env"
    dotenv_path.write_text("SHOTLAB_BQ_DATASET=dotenv_dataset\n", encoding="utf-8")
    monkeypatch.setattr(settings_module, "DOTENV_PATH", dotenv_path)
    monkeypatch.delenv("SHOTLAB_DUCKDB__THREADS", raising=False)
    monkeypatch.delenv("SHOTLAB_BQ_DATASET", raising=False)
    monkeypatch.setenv("SHOTLAB_LEAGUE", "LaLiga")
    monkeypatch.setenv("SHOTLAB_INGEST__MIN_DELAY_SECONDS", "3.5")
    monkeypatch.setenv("SHOTLAB_UNDERSTAT_BASE_URL", "https://example.test")
    s = Settings(_env_file=dotenv_path)
    assert s.league == "LaLiga" and s.ingest.min_delay_seconds == 3.5
    assert s.understat_base_url == "https://example.test"
    assert s.bq_dataset == "dotenv_dataset"
    rows = {name: (value, src) for name, value, src in describe_settings(s)}
    assert rows["SHOTLAB_LEAGUE"] == ("LaLiga", "environment")
    assert rows["SHOTLAB_INGEST__MIN_DELAY_SECONDS"][1] == "environment"
    assert rows["SHOTLAB_DUCKDB__THREADS"][1] == "config/settings.yaml"
    assert rows["SHOTLAB_BQ_DATASET"] == ("dotenv_dataset", ".env")


def test_credentials_file_is_resolved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from shotlab.load.bigquery import get_bq_client

    s = Settings(gcp_project="p", gcp_credentials_file=tmp_path / "missing.json")
    with pytest.raises(FileNotFoundError):
        get_bq_client(s)
    json.dumps({})  # keep json import used

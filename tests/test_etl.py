"""ETL tests: extractors, DuckDB/Parquet transform, quality checks, and CLI."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import httpx
import pandas as pd
import pytest
import respx
from typer.testing import CliRunner

import shotlab.cli as cli_module
from shotlab.extract import (
    FplApiExtractor,
    FplCoreExtractor,
    PoliteHttpClient,
    UnderstatExtractor,
)
from shotlab.load import DuckDBRepository, record_etl_run, run_quality_checks
from shotlab.settings import IngestConfig, Settings, get_settings
from shotlab.transform import run_transform, seed_demo_raw


@respx.mock
def test_extractors_with_http_mocks() -> None:
    respx.get("https://understat.com/getLeagueData/EPL/2026").mock(
        return_value=httpx.Response(
            200,
            json={"dates": [{"id": "12345", "isResult": True, "datetime": "2026-09-01 15:00:00"}]},
        )
    )
    respx.get("https://understat.com/getMatchData/12345").mock(
        return_value=httpx.Response(
            200,
            json={"shots": {"h": [], "a": []}, "rosters": {"h": {}, "a": {}}},
        )
    )
    respx.get(
        "https://raw.githubusercontent.com/olbauday/FPL-Core-Insights/main/data/2026-2027/By%20Tournament/Premier%20League/GW1/playermatchstats.csv"
    ).mock(return_value=httpx.Response(200, text="player_id,match_id,minutes_played\n17,m1,90\n"))
    respx.get("https://fantasy.premierleague.com/api/bootstrap-static/").mock(
        return_value=httpx.Response(200, json={"teams": [], "elements": []})
    )

    cfg = IngestConfig(min_delay_seconds=0.0, max_retries=1, timeout_seconds=5.0)
    http = PoliteHttpClient(cfg)
    try:
        us = UnderstatExtractor(http, league="EPL")
        matches = us.list_matches(2026)
        assert len(matches) == 1
        payload = us.fetch_match("12345", season=2026, match_meta=matches[0])
        assert json.loads(payload.data.decode("utf-8"))["match_id"] == "12345"

        fc = FplCoreExtractor(http)
        gw1 = fc.fetch_gameweek_stats(2026, 1)
        assert gw1 is not None and gw1.content_type == "csv"

        fa = FplApiExtractor(http)
        assert fa.fetch_bootstrap(2026).entity_id == "bootstrap_static"
    finally:
        http.close()


def _df_hash(df: pd.DataFrame) -> str:
    return hashlib.sha256(
        pd.util.hash_pandas_object(df, index=False).to_numpy().tobytes()
    ).hexdigest()


def test_etl_end_to_end_and_idempotency(tmp_settings: Settings) -> None:
    started = datetime.now(UTC)
    seed_demo_raw(tmp_settings)
    summary = run_transform(tmp_settings)

    assert summary.table_rows["shots"] > 0
    assert summary.table_rows["player_shooting_summary"] > 0
    assert summary.table_rows["player_features"] > 0
    assert summary.table_rows["player_similarity"] > 0

    h_shots_1 = _df_hash(pd.read_parquet(tmp_settings.warehouse_dir / "shots.parquet"))
    h_sim_1 = _df_hash(pd.read_parquet(tmp_settings.warehouse_dir / "player_similarity.parquet"))

    dq = run_quality_checks(tmp_settings)
    assert dq.passed is True, [r for r in dq.results if not r.passed]

    run_id = record_etl_run(
        settings=tmp_settings,
        season=tmp_settings.current_season,
        status="success",
        shots_rows=summary.table_rows["shots"],
        fpl_rows=summary.table_rows["fpl_stats"],
        duration_seconds=0.5,
        started_at=started,
        report=dq,
    )
    assert len(run_id) == 12

    run_transform(tmp_settings)
    h_shots_2 = _df_hash(pd.read_parquet(tmp_settings.warehouse_dir / "shots.parquet"))
    h_sim_2 = _df_hash(pd.read_parquet(tmp_settings.warehouse_dir / "player_similarity.parquet"))
    assert h_shots_1 == h_shots_2
    assert h_sim_1 == h_sim_2

    repo = DuckDBRepository(tmp_settings)
    assert repo.has_data() is True
    assert not repo.get_seasons().empty
    assert not repo.get_shooting_summary_for_season(2022).empty
    assert not repo.get_player_shots(2022, "8260").empty
    assert not repo.get_player_features().empty
    assert not repo.get_pipeline_runs().empty
    assert not repo.get_latest_dq_results().empty
    assert not repo.get_table_row_counts().empty


def test_goal_reconciliation_counts_own_goal_shots_and_reports_examples(
    tmp_settings: Settings,
) -> None:
    warehouse = tmp_settings.warehouse_dir
    warehouse.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(
        {
            "match_id": ["own_goal", "missing_goal"],
            "match_date": [pd.Timestamp("2020-01-01"), pd.Timestamp("2020-01-02")],
            "home_goals": [0, 2],
            "away_goals": [1, 0],
            "is_finished": [True, True],
        }
    ).to_parquet(warehouse / "matches.parquet", index=False)
    pd.DataFrame(
        {
            "shot_id": ["og-1"],
            "match_id": ["own_goal"],
            "is_goal": [False],
            "is_own_goal": [True],
            "xg": [0.0],
            "x_norm": [0.5],
            "y_norm": [0.5],
        }
    ).to_parquet(warehouse / "shots.parquet", index=False)
    pd.DataFrame(
        {"match_id": ["own_goal", "missing_goal"], "own_goals": [0, 0], "minutes": [90, 90]}
    ).to_parquet(warehouse / "player_matches.parquet", index=False)
    pd.DataFrame({"similarity_pct": [50.0]}).to_parquet(
        warehouse / "player_similarity.parquet", index=False
    )

    report = run_quality_checks(tmp_settings)
    result = next(r for r in report.results if r.check_name == "match_goal_reconciliation")

    assert result.failed_count == 1
    assert "missing_goal: 0/2" in result.detail
    assert "own_goal" not in result.detail


def test_cli_help_and_demo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    runner = CliRunner()
    res_help = runner.invoke(cli_module.app, ["--help"])
    assert res_help.exit_code == 0
    assert "extract" in res_help.stdout
    assert "transform" in res_help.stdout
    assert "demo" in res_help.stdout

    data_dir = tmp_path / "cli_data"
    monkeypatch.setenv("SHOTLAB_DATA_DIR", str(data_dir))
    get_settings.cache_clear()
    res_demo = runner.invoke(cli_module.app, ["demo"])
    assert res_demo.exit_code == 0, res_demo.output
    assert "Demo ETL" in res_demo.stdout


def test_missing_shot_data_is_a_warning_not_a_failure(tmp_settings: Settings) -> None:
    """A finished fixture without verified shots must not block publishing (it is retried)."""
    warehouse = tmp_settings.warehouse_dir
    warehouse.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(
        {
            "match_id": ["1"],
            "match_date": [pd.Timestamp("2020-01-01")],
            "home_goals": [1],
            "away_goals": [0],
            "is_finished": [True],
        }
    ).to_parquet(warehouse / "matches.parquet", index=False)
    pd.DataFrame(
        {
            "shot_id": ["s1"],
            "match_id": ["1"],
            "is_goal": [True],
            "is_own_goal": [False],
            "xg": [0.3],
            "x_norm": [0.9],
            "y_norm": [0.5],
        }
    ).to_parquet(warehouse / "shots.parquet", index=False)
    pd.DataFrame({"match_id": ["1"], "own_goals": [0], "minutes": [90]}).to_parquet(
        warehouse / "player_matches.parquet", index=False
    )
    pd.DataFrame({"similarity_pct": [50.0]}).to_parquet(
        warehouse / "player_similarity.parquet", index=False
    )
    pd.DataFrame({"match_id": ["1", "2"], "is_finished": [True, True]}).to_parquet(
        warehouse / "fixtures.parquet", index=False
    )  # fixture "2" has no verified shot data

    report = run_quality_checks(tmp_settings)
    cov = next(r for r in report.results if r.check_name == "fixture_shot_coverage")

    assert report.passed and report.error_failures == 0
    assert cov.severity == "warn" and cov.failed_count == 1


def test_cli_run_reports_failed_quality_checks(
    tmp_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    report = SimpleNamespace(
        passed=False,
        error_failures=1,
        results=(
            SimpleNamespace(
                passed=False,
                severity="error",
                check_name="temporal_and_minutes",
                detail="2 future matches; 0 invalid minutes",
            ),
        ),
    )
    monkeypatch.setattr(cli_module, "_init_logging", lambda: None)
    monkeypatch.setattr(cli_module, "get_settings", lambda: tmp_settings)
    monkeypatch.setattr(
        cli_module,
        "extract_season",
        lambda *args, **kwargs: SimpleNamespace(fetched=1),
    )
    monkeypatch.setattr(
        cli_module,
        "run_transform",
        lambda settings: SimpleNamespace(table_rows={"shots": 3, "fpl_stats": 2}),
    )
    monkeypatch.setattr(cli_module, "run_quality_checks", lambda settings: report)
    monkeypatch.setattr(cli_module, "record_etl_run", lambda **kwargs: "test-run")

    result = CliRunner().invoke(cli_module.app, ["run"])

    assert result.exit_code == 1
    assert (
        "[FAIL] (error) temporal_and_minutes: 2 future matches; 0 invalid minutes" in result.output
    )

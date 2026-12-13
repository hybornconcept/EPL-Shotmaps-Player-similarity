"""BigQuery publisher and repository tests using fake clients (no network, no credentials)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pandas as pd
import pytest
from google.api_core.exceptions import NotFound

from shotlab.load import BigQueryRepository, publish_to_bigquery
from shotlab.load.bigquery import _ensure_table, prepare_frame, schema_for
from shotlab.settings import Settings


class FakeJob:
    def __init__(self, df: pd.DataFrame | None = None, total_rows: int = 0) -> None:
        self._df = df if df is not None else pd.DataFrame()
        self.total_rows = total_rows

    def result(self) -> FakeJob:
        return self

    def to_dataframe(self, **_: Any) -> pd.DataFrame:
        return self._df


class FakeClient:
    project = "proj"

    def __init__(self, existing: set[str] | None = None) -> None:
        self.existing = existing or set()
        self.loads: list[tuple[str, str]] = []
        self.created: list[str] = []
        self.queries: list[str] = []
        self.schemas: dict[str, list[Any]] = {}

    def create_dataset(self, *_: Any, **__: Any) -> None: ...

    def get_table(self, table_id: str) -> Any:
        if table_id.rsplit(".", 1)[-1] not in self.existing:
            raise NotFound("missing")
        return SimpleNamespace(schema=self.schemas.get(table_id.rsplit(".", 1)[-1], []), num_rows=3)

    def create_table(self, table: Any) -> None:
        self.created.append(table.table_id)
        self.existing.add(table.table_id)
        self.schemas[table.table_id] = table.schema

    def load_table_from_dataframe(self, df: pd.DataFrame, dest: str, job_config: Any) -> FakeJob:
        self.loads.append((dest, job_config.write_disposition))
        return FakeJob()

    def query(self, sql: str, job_config: Any = None) -> FakeJob:
        self.queries.append(sql)
        return FakeJob(pd.DataFrame({"season": [2026]}), total_rows=1)


def _settings(s: Settings) -> Settings:
    return s.model_copy(update={"gcp_project": "proj", "bq_dataset": "shotlab"})


def _record(settings: Settings, status: str = "success") -> str:
    from datetime import UTC, datetime

    from shotlab.load import record_etl_run, run_quality_checks

    report = run_quality_checks(settings) if status == "success" else None
    return record_etl_run(settings, 2026, status, 1, 1, 0.1, datetime.now(UTC), report)


def test_prepare_and_schema_types() -> None:
    df = pd.DataFrame(
        {
            "a": [1],
            "b": [1.5],
            "c": [True],
            "d": ["x"],
            "e": pd.to_datetime(["2026-01-01"]).astype("datetime64[ns]"),
        }
    )
    types = {f.name: f.field_type for f in schema_for(prepare_frame(df))}
    assert types == {"a": "INT64", "b": "FLOAT64", "c": "BOOL", "d": "STRING", "e": "DATETIME"}
    assert str(prepare_frame(df)["e"].dtype) == "datetime64[us]"


def test_ensure_table_accepts_bigquery_type_aliases() -> None:
    client = FakeClient(existing={"fixtures"})
    client.schemas["fixtures"] = [
        SimpleNamespace(name="home_goals", field_type="INTEGER"),
        SimpleNamespace(name="is_finished", field_type="BOOLEAN"),
        SimpleNamespace(name="price_m", field_type="FLOAT"),
    ]
    schema = [
        SimpleNamespace(name="home_goals", field_type="INT64"),
        SimpleNamespace(name="is_finished", field_type="BOOL"),
        SimpleNamespace(name="price_m", field_type="FLOAT64"),
    ]

    _ensure_table(
        client, "proj.shotlab.fixtures", schema, partitioned=False, cluster=[]  # type: ignore[arg-type]
    )


def test_publish_dry_run_needs_no_client(built_demo_settings: Settings) -> None:
    _record(built_demo_settings)
    summary = publish_to_bigquery(_settings(built_demo_settings), dry_run=True)
    assert summary.dry_run
    assert summary.table_rows["shots"] > 0
    assert summary.partitions_loaded >= 2


def test_publish_partitions_and_idempotent_run_rows(built_demo_settings: Settings) -> None:
    settings = _settings(built_demo_settings)
    _record(settings)
    client = FakeClient()
    publish_to_bigquery(settings, client=client)  # type: ignore[arg-type]
    dests = [d for d, _ in client.loads]
    assert any(d.endswith(".shots$2026") for d in dests)
    assert any(d.endswith(".shots$2022") for d in dests)
    assert any(d.endswith(".teams") for d in dests)
    assert all(w == "WRITE_TRUNCATE" for d, w in client.loads if "$" in d)
    assert any(d.endswith(".etl_runs") and w == "WRITE_APPEND" for d, w in client.loads)

    again = FakeClient(existing={"etl_runs"})
    publish_to_bigquery(settings, client=again)  # type: ignore[arg-type]
    assert not any(d.endswith(".etl_runs") for d, _ in again.loads)  # run already published


def test_publish_refuses_failed_run(built_demo_settings: Settings) -> None:
    settings = _settings(built_demo_settings)
    _record(settings, "failed")
    with pytest.raises(RuntimeError, match="refusing to publish"):
        publish_to_bigquery(settings, dry_run=True)


def test_bq_repository_builds_parameterized_queries(tmp_settings: Settings) -> None:
    client = FakeClient(existing={"shots", "player_shooting_summary", "seasons"})
    repo = BigQueryRepository(_settings(tmp_settings), client=client)  # type: ignore[arg-type]
    assert repo.has_data()
    repo.get_player_shots(2026, "17", "ARS")
    sql = client.queries[-1]
    assert "`proj.shotlab.shots`" in sql and "@season" in sql and "@team_id" in sql
    assert repo.get_player_features(2026).empty  # table missing -> empty frame, no query
    assert repo.get_seasons()["season"].tolist() == [2026]

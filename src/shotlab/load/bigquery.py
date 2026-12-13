"""BigQuery client factory and season-partition publisher for warehouse Parquet tables.

Season tables are range-partitioned on ``season`` and published one partition at a time with
WRITE_TRUNCATE (``table$2026``). That makes every run idempotent, needs no DML, and leaves seasons
that are absent from the local warehouse untouched.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import pandas as pd
from google.api_core.exceptions import NotFound
from google.cloud import bigquery
from google.oauth2 import service_account

from shotlab.logging import get_logger
from shotlab.settings import Settings

log = get_logger(__name__)

SCOPES = ["https://www.googleapis.com/auth/bigquery"]
SEASON_RANGE = (2000, 2100)

# table -> clustering columns (all are partitioned by season)
SEASON_TABLES: dict[str, list[str]] = {
    "seasons": [],
    "fixtures": ["match_id"],
    "fpl_players": ["fpl_player_id"],
    "matches": ["match_id"],
    "shots": ["player_id"],
    "player_matches": ["player_id"],
    "fpl_stats": ["fpl_player_id"],
    "player_shooting_summary": ["player_id"],
    "player_features": ["player_id"],
    "player_scores": ["player_id"],
    "player_similarity": ["player_a_id"],
}
REPLACE_TABLES = ("teams", "team_logos")
RUN_TABLES = ("etl_runs", "dq_results")
_BQ_TYPE_ALIASES = {
    "BIGDECIMAL": "BIGNUMERIC",
    "BIGINT": "INT64",
    "BOOLEAN": "BOOL",
    "BYTEINT": "INT64",
    "DECIMAL": "NUMERIC",
    "FLOAT": "FLOAT64",
    "INTEGER": "INT64",
    "INT": "INT64",
    "RECORD": "STRUCT",
    "SMALLINT": "INT64",
    "TINYINT": "INT64",
}


@dataclass(frozen=True, slots=True)
class PublishSummary:
    dataset: str
    table_rows: dict[str, int]
    partitions_loaded: int
    dry_run: bool


def get_bq_client(
    settings: Settings, credentials_info: dict[str, Any] | None = None
) -> bigquery.Client:
    """Build a client from the first available credential source.

    Order: explicit info, SHOTLAB_GCP_CREDENTIALS_JSON, SHOTLAB_GCP_CREDENTIALS_FILE, then
    Application Default Credentials (GOOGLE_APPLICATION_CREDENTIALS or gcloud login).
    """
    info = credentials_info
    if info is None and settings.gcp_credentials_json:
        info = json.loads(settings.gcp_credentials_json)
    creds: Any = None
    if info:
        creds = service_account.Credentials.from_service_account_info(  # type: ignore[no-untyped-call]
            info, scopes=SCOPES
        )
    elif settings.gcp_credentials_file:
        key_path = settings.resolve(settings.gcp_credentials_file)
        if not key_path.exists():
            raise FileNotFoundError(f"SHOTLAB_GCP_CREDENTIALS_FILE not found: {key_path}")
        creds = service_account.Credentials.from_service_account_file(  # type: ignore[no-untyped-call]
            str(key_path), scopes=SCOPES
        )
    if creds is not None:
        project = settings.gcp_project or creds.project_id
        return bigquery.Client(project=project, credentials=creds, location=settings.bq_location)
    return bigquery.Client(project=settings.gcp_project, location=settings.bq_location)


def prepare_frame(df: pd.DataFrame) -> pd.DataFrame:
    """Normalize dtypes so BigQuery loads are deterministic (naive microsecond datetimes)."""
    out = df.copy()
    for col in out.columns:
        s = out[col]
        if isinstance(s.dtype, pd.DatetimeTZDtype):
            out[col] = s.dt.tz_convert("UTC").dt.tz_localize(None).astype("datetime64[us]")
        elif pd.api.types.is_datetime64_any_dtype(s):
            out[col] = s.astype("datetime64[us]")
        elif s.dtype == object and s.isna().all():
            out[col] = s.astype("string")
    return out


def schema_for(df: pd.DataFrame) -> list[bigquery.SchemaField]:
    fields: list[bigquery.SchemaField] = []
    for col, dt in df.dtypes.items():
        if pd.api.types.is_bool_dtype(dt):
            bq_type = "BOOL"
        elif pd.api.types.is_integer_dtype(dt):
            bq_type = "INT64"
        elif pd.api.types.is_float_dtype(dt):
            bq_type = "FLOAT64"
        elif pd.api.types.is_datetime64_any_dtype(dt):
            bq_type = "DATETIME"
        else:
            bq_type = "STRING"
        fields.append(bigquery.SchemaField(str(col), bq_type))
    return fields


def _ensure_table(
    client: bigquery.Client,
    table_id: str,
    schema: list[bigquery.SchemaField],
    partitioned: bool,
    cluster: list[str],
) -> None:
    try:
        existing = client.get_table(table_id)
    except NotFound:
        table = bigquery.Table(table_id, schema=schema)
        if partitioned:
            table.range_partitioning = bigquery.RangePartitioning(
                field="season",
                range_=bigquery.PartitionRange(
                    start=SEASON_RANGE[0], end=SEASON_RANGE[1], interval=1
                ),
            )
            table.clustering_fields = cluster or None
        client.create_table(table)
        log.info("bq_table_created", table=table_id)
        return
    have = {f.name: f.field_type for f in existing.schema}
    want = {f.name: f.field_type for f in schema}
    normalized_have = {
        name: _BQ_TYPE_ALIASES.get(field_type.upper(), field_type.upper())
        for name, field_type in have.items()
    }
    normalized_want = {
        name: _BQ_TYPE_ALIASES.get(field_type.upper(), field_type.upper())
        for name, field_type in want.items()
    }
    if normalized_have != normalized_want:
        raise RuntimeError(
            f"Schema drift on {table_id}: BigQuery has {sorted(have.items())} but the "
            f"warehouse produces {sorted(want.items())}. Drop the table "
            f"(bq rm -t {table_id}) and republish."
        )


def _load(
    client: bigquery.Client,
    df: pd.DataFrame,
    destination: str,
    schema: list[bigquery.SchemaField],
    disposition: str,
) -> None:
    cfg = bigquery.LoadJobConfig(
        schema=schema,
        write_disposition=disposition,
        source_format=bigquery.SourceFormat.PARQUET,
    )
    client.load_table_from_dataframe(df, destination, job_config=cfg).result()


def bq_table_has_rows(client: bigquery.Client, dataset: str, table: str, min_rows: int = 1) -> bool:
    """True if ``dataset.table`` exists in BigQuery and holds at least ``min_rows`` rows."""
    try:
        got = client.get_table(f"{client.project}.{dataset}.{table}")
    except NotFound:
        return False
    return int(got.num_rows or 0) >= min_rows


def _run_already_published(client: bigquery.Client, table_id: str, run_id: str) -> bool:
    try:
        client.get_table(table_id)
    except NotFound:
        return False
    cfg = bigquery.QueryJobConfig(
        query_parameters=[bigquery.ScalarQueryParameter("run_id", "STRING", run_id)]
    )
    job = client.query(f"SELECT 1 FROM `{table_id}` WHERE run_id = @run_id LIMIT 1", job_config=cfg)
    return bool(job.result().total_rows > 0)


def publish_to_bigquery(
    settings: Settings,
    run_id: str | None = None,
    dry_run: bool = False,
    client: bigquery.Client | None = None,
    tables: tuple[str, ...] | None = None,
) -> PublishSummary:
    """Publish data/warehouse/*.parquet to BigQuery.

    Season tables replace only the season partitions present locally; ``teams`` is replaced;
    ``etl_runs``/``dq_results`` append the rows of ``run_id`` (default: latest local run).
    Refuses to publish when that run did not pass its quality checks.
    With ``tables`` set, only those tables are published (no run gate, no run rows); used by
    `shotlab bootstrap` for the cheap reference tables.
    """
    wdir = settings.warehouse_dir
    if tables is None:
        runs_path = wdir / "etl_runs.parquet"
        if not runs_path.exists():
            raise FileNotFoundError(
                f"{runs_path} not found. Run `shotlab run` or `shotlab demo` first."
            )
        runs = pd.read_parquet(runs_path)
        if run_id is None:
            run_id = str(runs.sort_values("started_at").iloc[-1]["run_id"])
        run_rows = runs.loc[runs["run_id"] == run_id]
        if run_rows.empty:
            raise ValueError(f"run_id {run_id!r} not found in {runs_path}")
        if str(run_rows.iloc[0]["status"]) != "success":
            raise RuntimeError(f"Run {run_id} status is not 'success'; refusing to publish.")

    if not dry_run:
        client = client or get_bq_client(settings)
        dataset_id = f"{client.project}.{settings.bq_dataset}"
        ds = bigquery.Dataset(dataset_id)
        ds.location = settings.bq_location
        client.create_dataset(ds, exists_ok=True)
    else:
        dataset_id = f"{settings.gcp_project or '<project>'}.{settings.bq_dataset}"

    table_rows: dict[str, int] = {}
    partitions = 0

    def read(name: str) -> pd.DataFrame | None:
        path = wdir / f"{name}.parquet"
        return prepare_frame(pd.read_parquet(path)) if path.exists() else None

    for name in (*REPLACE_TABLES, *SEASON_TABLES):
        if tables is not None and name not in tables:
            continue
        df = read(name)
        if df is None or df.empty:
            log.warning("bq_skip_table", table=name, reason="missing or empty")
            continue
        schema = schema_for(df)
        table_rows[name] = len(df)
        if name in REPLACE_TABLES:
            if not dry_run:
                assert client is not None
                tid = f"{dataset_id}.{name}"
                _ensure_table(client, tid, schema, partitioned=False, cluster=[])
                _load(client, df, tid, schema, bigquery.WriteDisposition.WRITE_TRUNCATE)
            continue
        for season, part in df.groupby("season"):
            partitions += 1
            if not dry_run:
                assert client is not None
                tid = f"{dataset_id}.{name}"
                _ensure_table(client, tid, schema, True, SEASON_TABLES[name])
                _load(
                    client,
                    part.reset_index(drop=True),
                    f"{tid}${int(str(season))}",
                    schema,
                    bigquery.WriteDisposition.WRITE_TRUNCATE,
                )

    for name in () if tables is not None else RUN_TABLES:
        df = read(name)
        if df is None:
            continue
        df = df.loc[df["run_id"] == run_id].reset_index(drop=True)
        if df.empty:
            continue
        table_rows[name] = len(df)
        if dry_run:
            continue
        assert client is not None
        tid = f"{dataset_id}.{name}"
        assert run_id is not None
        if _run_already_published(client, tid, run_id):
            log.info("bq_run_already_published", table=name, run_id=run_id)
            continue
        schema = schema_for(df)
        _ensure_table(client, tid, schema, partitioned=False, cluster=[])
        _load(client, df, tid, schema, bigquery.WriteDisposition.WRITE_APPEND)

    log.info("bq_publish_complete", dataset=dataset_id, tables=table_rows, dry_run=dry_run)
    return PublishSummary(
        dataset=dataset_id, table_rows=table_rows, partitions_loaded=partitions, dry_run=dry_run
    )

"""Data quality checks, ETL run logging, and DuckDB / BigQuery readers and publisher."""

from shotlab.load.bigquery import (
    PublishSummary,
    bq_table_has_rows,
    get_bq_client,
    publish_to_bigquery,
)
from shotlab.load.bq_repository import BigQueryRepository
from shotlab.load.checks import (
    QualityCheckResult,
    QualityReport,
    record_etl_run,
    run_quality_checks,
)
from shotlab.load.repository import DuckDBRepository, Repository

__all__ = [
    "BigQueryRepository",
    "DuckDBRepository",
    "PublishSummary",
    "QualityCheckResult",
    "QualityReport",
    "Repository",
    "bq_table_has_rows",
    "get_bq_client",
    "publish_to_bigquery",
    "record_etl_run",
    "run_quality_checks",
]

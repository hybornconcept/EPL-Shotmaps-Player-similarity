"""Data quality checks and ETL run logging over data/warehouse/*.parquet."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

import duckdb
import pandas as pd

from shotlab.settings import Settings
from shotlab.transform.etl import write_parquet


@dataclass(frozen=True, slots=True)
class QualityCheckResult:
    check_name: str
    severity: str
    passed: bool
    failed_count: int
    detail: str


@dataclass(frozen=True, slots=True)
class QualityReport:
    results: tuple[QualityCheckResult, ...]
    error_failures: int
    warn_failures: int
    passed: bool


def run_quality_checks(settings: Settings) -> QualityReport:
    """Validate shots, matches, player_matches, and similarity Parquet tables."""
    conn = duckdb.connect(database=":memory:")
    try:
        for tbl in ("shots", "matches", "player_matches", "player_similarity", "fixtures"):
            p = settings.warehouse_dir / f"{tbl}.parquet"
            df = pd.read_parquet(p) if p.exists() else pd.DataFrame()
            if tbl == "fixtures" and df.empty:  # optional table: keep its columns for the SQL
                df = pd.DataFrame({"match_id": pd.Series(dtype="string"), "is_finished": []})
            conn.register(tbl, df)

        checks: list[tuple[str, str, str]] = [
            (
                "shots_bounds",
                "error",
                """
                SELECT
                    COUNT(*)::BIGINT AS bad,
                    CONCAT(CAST(COUNT(*) AS VARCHAR), ' shots outside [0, 1] xG/coords') AS detail
                FROM shots
                WHERE xg < 0 OR xg > 1 OR x_norm < 0 OR x_norm > 1 OR y_norm < 0 OR y_norm > 1
                """,
            ),
            (
                "shot_id_unique",
                "error",
                """
                WITH dupes AS (SELECT shot_id FROM shots GROUP BY shot_id HAVING COUNT(*) > 1)
                SELECT
                    COUNT(*)::BIGINT AS bad,
                    CONCAT(CAST(COUNT(*) AS VARCHAR), ' duplicate shot_id values') AS detail
                FROM dupes
                """,
            ),
            (
                "match_goal_reconciliation",
                "error",
                """
                WITH sg AS (
                    SELECT
                        match_id,
                        SUM(CASE WHEN is_goal THEN 1 ELSE 0 END) AS shot_goals,
                        SUM(CASE WHEN is_own_goal THEN 1 ELSE 0 END) AS shot_own_goals
                    FROM shots GROUP BY match_id
                ),
                og AS (
                    SELECT match_id, SUM(own_goals) AS roster_own_goals
                    FROM player_matches GROUP BY match_id
                ),
                bad AS (
                    SELECT
                        m.match_id,
                        COALESCE(sg.shot_goals, 0)
                            + GREATEST(
                                COALESCE(sg.shot_own_goals, 0),
                                COALESCE(og.roster_own_goals, 0)
                            ) AS observed,
                        m.home_goals + m.away_goals AS expected
                    FROM matches m
                    LEFT JOIN sg ON m.match_id = sg.match_id
                    LEFT JOIN og ON m.match_id = og.match_id
                    WHERE m.is_finished
                      AND (
                          COALESCE(sg.shot_goals, 0)
                              + GREATEST(
                                  COALESCE(sg.shot_own_goals, 0),
                                  COALESCE(og.roster_own_goals, 0)
                              )
                      ) <> (m.home_goals + m.away_goals)
                ),
                examples AS (
                    SELECT STRING_AGG(
                        CONCAT(
                            match_id, ': ', CAST(observed AS VARCHAR), '/',
                            CAST(expected AS VARCHAR)
                        ),
                        ', ' ORDER BY match_id
                    ) AS rows
                    FROM (SELECT * FROM bad ORDER BY match_id LIMIT 5)
                )
                SELECT
                    COUNT(*)::BIGINT AS bad,
                    CONCAT(
                        CAST(COUNT(*) AS VARCHAR),
                        ' matches with goal mismatch; examples (observed/score): ',
                        COALESCE((SELECT rows FROM examples), 'none')
                    ) AS detail
                FROM bad
                """,
            ),
            (
                # Missing is not wrong: finished fixtures without a verified FotMob page are left
                # out of the warehouse (never guessed) and retried on the next run.
                "fixture_shot_coverage",
                "warn",
                """
                SELECT
                    COUNT(*)::BIGINT AS bad,
                    CONCAT(CAST(COUNT(*) AS VARCHAR),
                           ' finished fixtures have no verified shot data yet (retried each run)'
                    ) AS detail
                FROM fixtures f
                WHERE f.is_finished AND f.match_id NOT IN (SELECT match_id FROM matches)
                """,
            ),
            (
                "temporal_and_minutes",
                "error",
                """
                WITH bd AS (
                    SELECT COUNT(*) AS n FROM matches
                    WHERE match_date > CURRENT_DATE + INTERVAL 1 DAY
                ),
                bm AS (
                    SELECT COUNT(*) AS n FROM player_matches WHERE minutes < 0 OR minutes > 120
                )
                SELECT
                    (bd.n + bm.n)::BIGINT AS bad,
                    CONCAT(CAST(bd.n AS VARCHAR), ' future matches; ',
                           CAST(bm.n AS VARCHAR), ' invalid minutes') AS detail
                FROM bd, bm
                """,
            ),
            (
                "similarity_bounds",
                "error",
                """
                SELECT
                    COUNT(*)::BIGINT AS bad,
                    CONCAT(CAST(COUNT(*) AS VARCHAR), ' similarity rows outside [0, 100]') AS detail
                FROM player_similarity
                WHERE similarity_pct < 0 OR similarity_pct > 100
                """,
            ),
        ]

        results: list[QualityCheckResult] = []
        for name, severity, sql in checks:
            row = conn.execute(sql).fetchone()
            failed = int(row[0]) if row else 0
            detail = str(row[1]) if row else ""
            results.append(
                QualityCheckResult(
                    check_name=name,
                    severity=severity,
                    passed=failed == 0,
                    failed_count=failed,
                    detail=detail,
                )
            )

        err_fail = sum(1 for r in results if not r.passed and r.severity == "error")
        warn_fail = sum(1 for r in results if not r.passed and r.severity == "warn")
        return QualityReport(
            results=tuple(results),
            error_failures=err_fail,
            warn_failures=warn_fail,
            passed=err_fail == 0,
        )
    finally:
        conn.close()


def record_etl_run(
    settings: Settings,
    season: int,
    status: str,
    shots_rows: int,
    fpl_rows: int,
    duration_seconds: float,
    started_at: datetime,
    report: QualityReport | None = None,
) -> str:
    """Append ETL run and check results to data/warehouse/etl_runs.parquet & dq_results.parquet."""
    run_id = uuid.uuid4().hex[:12]
    finished_at = datetime.now(UTC)

    runs_path = settings.warehouse_dir / "etl_runs.parquet"
    new_run = pd.DataFrame(
        [
            {
                "run_id": run_id,
                "season": int(season),
                "status": status,
                "shots_rows": int(shots_rows),
                "fpl_rows": int(fpl_rows),
                "duration_seconds": round(float(duration_seconds), 3),
                "started_at": pd.Timestamp(started_at).tz_convert(None),
                "finished_at": pd.Timestamp(finished_at).tz_convert(None),
            }
        ]
    )
    existing_runs = pd.read_parquet(runs_path) if runs_path.exists() else pd.DataFrame()
    combined_runs = (
        pd.concat([existing_runs, new_run], ignore_index=True)
        if not existing_runs.empty
        else new_run
    )
    write_parquet(combined_runs, runs_path, sort_by=["started_at", "run_id"])

    if report is not None:
        dq_path = settings.warehouse_dir / "dq_results.parquet"
        ts = pd.Timestamp(finished_at).tz_convert(None)
        new_dq = pd.DataFrame(
            [
                {
                    "run_id": run_id,
                    "check_name": r.check_name,
                    "severity": r.severity,
                    "passed": r.passed,
                    "failed_count": r.failed_count,
                    "detail": r.detail,
                    "checked_at": ts,
                }
                for r in report.results
            ]
        )
        existing_dq = pd.read_parquet(dq_path) if dq_path.exists() else pd.DataFrame()
        combined_dq = (
            pd.concat([existing_dq, new_dq], ignore_index=True) if not existing_dq.empty else new_dq
        )
        write_parquet(combined_dq, dq_path, sort_by=["checked_at", "run_id", "check_name"])

    return run_id

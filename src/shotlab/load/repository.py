"""DuckDB query repository reading data/warehouse/*.parquet for Streamlit."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol

import duckdb
import pandas as pd

from shotlab.settings import Settings, get_settings


class Repository(Protocol):
    """Read interface shared by the DuckDB (local) and BigQuery (cloud) backends."""

    def has_data(self) -> bool: ...
    def get_seasons(self) -> pd.DataFrame: ...
    def get_shooting_summary_for_season(self, season: int) -> pd.DataFrame: ...
    def get_player_shots(
        self, season: int, player_id: str, team_id: str | None = None
    ) -> pd.DataFrame: ...
    def get_player_features(self, season: int | None = None) -> pd.DataFrame: ...
    def get_similarity_seasons(self) -> list[int]: ...
    def get_pipeline_runs(self, limit: int = 20) -> pd.DataFrame: ...
    def get_latest_dq_results(self) -> pd.DataFrame: ...
    def get_table_row_counts(self) -> pd.DataFrame: ...
    def get_team_logos(self) -> pd.DataFrame: ...


class DuckDBRepository:
    """Queries flat Parquet tables in data/warehouse/ via an in-memory DuckDB session."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    def _table_expr(self, table_name: str) -> str | None:
        path = self.settings.warehouse_dir / f"{table_name}.parquet"
        if not path.exists():
            return None
        return f"read_parquet('{path.as_posix()}')"

    def _query(self, sql: str, params: list[Any] | None = None) -> pd.DataFrame:
        conn = duckdb.connect(database=":memory:")
        try:
            conn.execute(f"SET memory_limit = '{self.settings.duckdb.memory_limit}'")
            conn.execute(f"SET threads = {int(self.settings.duckdb.threads)}")
            return conn.execute(sql, params or []).df()
        finally:
            conn.close()

    def has_data(self) -> bool:
        """Return True if core Parquet tables exist."""
        return (self.settings.warehouse_dir / "shots.parquet").exists() and (
            self.settings.warehouse_dir / "player_shooting_summary.parquet"
        ).exists()

    def get_seasons(self) -> pd.DataFrame:
        """Return available seasons ordered newest first."""
        src = self._table_expr("seasons")
        if src is None:
            return pd.DataFrame(columns=["league", "season", "season_label", "is_current"])
        return self._query(
            f"""
            SELECT league, season, season_label, start_date, end_date, is_current
            FROM {src}
            ORDER BY season DESC
            """
        )

    def get_shooting_summary_for_season(self, season: int) -> pd.DataFrame:
        """Return per-player-team shooting summary rows for one season."""
        src = self._table_expr("player_shooting_summary")
        if src is None:
            return pd.DataFrame()
        return self._query(
            f"""
            SELECT *
            FROM {src}
            WHERE season = ?
            ORDER BY shots DESC, goals DESC, player_name ASC
            """,
            [int(season)],
        )

    def get_player_shots(
        self,
        season: int,
        player_id: str,
        team_id: str | None = None,
    ) -> pd.DataFrame:
        """Return all non-own-goal shots for a player in a season (optionally for one team)."""
        src = self._table_expr("shots")
        if src is None:
            return pd.DataFrame()
        if team_id and team_id != "ALL":
            return self._query(
                f"""
                SELECT *
                FROM {src}
                WHERE season = ? AND player_id = ? AND team_id = ? AND NOT is_own_goal
                ORDER BY match_date, minute, shot_id
                """,
                [int(season), str(player_id), str(team_id)],
            )
        return self._query(
            f"""
            SELECT *
            FROM {src}
            WHERE season = ? AND player_id = ? AND NOT is_own_goal
            ORDER BY match_date, minute, shot_id
            """,
            [int(season), str(player_id)],
        )

    def get_player_features(self, season: int | None = None) -> pd.DataFrame:
        """Return per-90 player features (defaults to latest available season)."""
        src = self._table_expr("player_features")
        if src is None:
            return pd.DataFrame()
        if season is None:
            return self._query(
                f"""
                SELECT *
                FROM {src}
                WHERE season = (SELECT MAX(season) FROM {src})
                ORDER BY minutes DESC, player_name ASC
                """
            )
        return self._query(
            f"""
            SELECT *
            FROM {src}
            WHERE season = ?
            ORDER BY minutes DESC, player_name ASC
            """,
            [int(season)],
        )

    def get_similarity_seasons(self) -> list[int]:
        """Return available seasons in player_features descending."""
        src = self._table_expr("player_features")
        if src is None:
            return []
        df = self._query(f"SELECT DISTINCT season FROM {src} ORDER BY season DESC")
        return [int(x) for x in df["season"].tolist()]

    def get_pipeline_runs(self, limit: int = 20) -> pd.DataFrame:
        """Return recent ETL run records."""
        src = self._table_expr("etl_runs")
        if src is None:
            return pd.DataFrame()
        return self._query(
            f"""
            SELECT *
            FROM {src}
            ORDER BY started_at DESC
            LIMIT ?
            """,
            [int(limit)],
        )

    def get_latest_dq_results(self) -> pd.DataFrame:
        """Return DQ results for the most recent ETL run."""
        src = self._table_expr("dq_results")
        if src is None:
            return pd.DataFrame()
        return self._query(
            f"""
            WITH latest_run AS (
                SELECT run_id
                FROM {src}
                ORDER BY checked_at DESC
                LIMIT 1
            )
            SELECT d.*
            FROM {src} d
            INNER JOIN latest_run lr ON d.run_id = lr.run_id
            ORDER BY d.severity ASC, d.check_name ASC
            """
        )

    def get_table_row_counts(self) -> pd.DataFrame:
        """Return row counts for all Parquet tables in data/warehouse/."""
        rows: list[dict[str, Any]] = []
        wdir: Path = self.settings.warehouse_dir
        if not wdir.exists():
            return pd.DataFrame()
        for p in sorted(wdir.glob("*.parquet")):
            cnt = int(
                self._query(f"SELECT COUNT(*) AS n FROM read_parquet('{p.as_posix()}')").iloc[0][
                    "n"
                ]
            )
            rows.append({"table": p.stem, "rows": cnt})
        return pd.DataFrame(rows)

    def get_team_logos(self) -> pd.DataFrame:
        """Return (team_id, logo_png_b64) for every club badge fetched by `shotlab essentials`."""
        src = self._table_expr("team_logos")
        if src is None:
            return pd.DataFrame(columns=["team_id", "logo_png_b64"])
        return self._query(f"SELECT team_id, logo_png_b64 FROM {src}")

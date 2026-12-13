"""BigQuery query repository (same interface as DuckDBRepository) for the Streamlit app."""

from __future__ import annotations

from typing import Any

import pandas as pd
from google.api_core.exceptions import NotFound
from google.cloud import bigquery

from shotlab.load.bigquery import get_bq_client
from shotlab.settings import Settings, get_settings

Param = tuple[str, Any]  # (BigQuery type, value)


class BigQueryRepository:
    """Reads the tables written by ``publish_to_bigquery`` using parameterized queries."""

    def __init__(
        self,
        settings: Settings | None = None,
        client: bigquery.Client | None = None,
        credentials_info: dict[str, Any] | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.client = client or get_bq_client(self.settings, credentials_info)

    def _t(self, table: str) -> str:
        return f"`{self.client.project}.{self.settings.bq_dataset}.{table}`"

    def _exists(self, table: str) -> bool:
        try:
            self.client.get_table(f"{self.client.project}.{self.settings.bq_dataset}.{table}")
        except NotFound:
            return False
        return True

    def _query(self, sql: str, params: dict[str, Param] | None = None) -> pd.DataFrame:
        cfg = bigquery.QueryJobConfig(
            query_parameters=[
                bigquery.ScalarQueryParameter(k, t, v) for k, (t, v) in (params or {}).items()
            ]
        )
        rows = self.client.query(sql, job_config=cfg).result()
        return rows.to_dataframe(bool_dtype=None, int_dtype=None, create_bqstorage_client=False)

    def has_data(self) -> bool:
        return self._exists("shots") and self._exists("player_shooting_summary")

    def get_seasons(self) -> pd.DataFrame:
        if not self._exists("seasons"):
            return pd.DataFrame(columns=["league", "season", "season_label", "is_current"])
        return self._query(
            f"""
            SELECT league, season, season_label, start_date, end_date,
                   season = MAX(season) OVER () AS is_current
            FROM {self._t("seasons")}
            ORDER BY season DESC
            """
        )

    def get_shooting_summary_for_season(self, season: int) -> pd.DataFrame:
        if not self._exists("player_shooting_summary"):
            return pd.DataFrame()
        return self._query(
            f"""
            SELECT * FROM {self._t("player_shooting_summary")}
            WHERE season = @season
            ORDER BY shots DESC, goals DESC, player_name ASC
            """,
            {"season": ("INT64", int(season))},
        )

    def get_player_shots(
        self, season: int, player_id: str, team_id: str | None = None
    ) -> pd.DataFrame:
        if not self._exists("shots"):
            return pd.DataFrame()
        params: dict[str, Param] = {
            "season": ("INT64", int(season)),
            "player_id": ("STRING", str(player_id)),
        }
        team_filter = ""
        if team_id and team_id != "ALL":
            team_filter = "AND team_id = @team_id"
            params["team_id"] = ("STRING", str(team_id))
        return self._query(
            f"""
            SELECT * FROM {self._t("shots")}
            WHERE season = @season AND player_id = @player_id {team_filter} AND NOT is_own_goal
            ORDER BY match_date, minute, shot_id
            """,
            params,
        )

    def get_player_features(self, season: int | None = None) -> pd.DataFrame:
        if not self._exists("player_features"):
            return pd.DataFrame()
        tbl = self._t("player_features")
        if season is None:
            return self._query(
                f"""
                SELECT * FROM {tbl}
                WHERE season = (SELECT MAX(season) FROM {tbl})
                ORDER BY minutes DESC, player_name ASC
                """
            )
        return self._query(
            f"SELECT * FROM {tbl} WHERE season = @season ORDER BY minutes DESC, player_name ASC",
            {"season": ("INT64", int(season))},
        )

    def get_similarity_seasons(self) -> list[int]:
        if not self._exists("player_features"):
            return []
        df = self._query(
            f"SELECT DISTINCT season FROM {self._t('player_features')} ORDER BY season DESC"
        )
        return [int(x) for x in df["season"].tolist()]

    def get_pipeline_runs(self, limit: int = 20) -> pd.DataFrame:
        if not self._exists("etl_runs"):
            return pd.DataFrame()
        return self._query(
            f"SELECT * FROM {self._t('etl_runs')} ORDER BY started_at DESC LIMIT @limit",
            {"limit": ("INT64", int(limit))},
        )

    def get_latest_dq_results(self) -> pd.DataFrame:
        if not self._exists("dq_results"):
            return pd.DataFrame()
        tbl = self._t("dq_results")
        return self._query(
            f"""
            SELECT d.* FROM {tbl} d
            WHERE d.run_id = (SELECT run_id FROM {tbl} ORDER BY checked_at DESC LIMIT 1)
            ORDER BY d.severity ASC, d.check_name ASC
            """
        )

    def get_table_row_counts(self) -> pd.DataFrame:
        try:
            tables = list(
                self.client.list_tables(f"{self.client.project}.{self.settings.bq_dataset}")
            )
        except NotFound:
            return pd.DataFrame()
        rows = [
            {"table": t.table_id, "rows": int(self.client.get_table(t.reference).num_rows or 0)}
            for t in sorted(tables, key=lambda x: x.table_id)
        ]
        return pd.DataFrame(rows)

    def get_team_logos(self) -> pd.DataFrame:
        if not self._exists("team_logos"):
            return pd.DataFrame(columns=["team_id", "logo_png_b64"])
        return self._query(f"SELECT team_id, logo_png_b64 FROM {self._t('team_logos')}")

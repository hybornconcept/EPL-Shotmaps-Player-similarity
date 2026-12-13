"""Configuration models and YAML/env loaders for shotlab."""

from __future__ import annotations

from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    YamlConfigSettingsSource,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SETTINGS_YAML = PROJECT_ROOT / "config" / "settings.yaml"
DOTENV_PATH = PROJECT_ROOT / ".env"


def current_epl_season(at: datetime | None = None) -> int:
    """Return EPL season start year (e.g. 2026 for 2026/27) from UTC date."""
    now = at or datetime.now(UTC)
    return now.year if now.month >= 8 else now.year - 1


def season_label(season: int) -> str:
    """Format start year as 'YYYY/YY' (e.g. 2026 -> '2026/27')."""
    return f"{season}/{(season + 1) % 100:02d}"


class IngestConfig(BaseModel):
    min_delay_seconds: float = 1.1
    max_retries: int = 3
    timeout_seconds: float = 25.0
    user_agent: str = "shotlab/0.1 (non-commercial research)"


class DuckDBConfig(BaseModel):
    memory_limit: str = "2GB"
    threads: int = 4


class SimilarityConfig(BaseModel):
    min_minutes: int = 450
    low_minutes_flag: int = 900
    top_k: int = 50
    default_display_k: int = 10
    same_position_group_default: bool = True
    winsorize_limits: tuple[float, float] = (0.01, 0.99)
    display_range: tuple[float, float] = (0.0, 10.0)
    near_zero_score_threshold: float = 1.0
    group_weights: dict[str, float] = Field(default_factory=dict)
    feature_groups: dict[str, list[str]] = Field(default_factory=dict)
    known_comparable_pairs: list[tuple[str, str]] = Field(default_factory=list)


class Settings(BaseSettings):
    """Precedence: init args > environment > .env > config/settings.yaml > code defaults."""

    model_config = SettingsConfigDict(
        env_prefix="SHOTLAB_",
        env_file=DOTENV_PATH,
        env_nested_delimiter="__",
        extra="ignore",
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        yaml_settings = YamlConfigSettingsSource(settings_cls, yaml_file=SETTINGS_YAML)
        return (init_settings, env_settings, dotenv_settings, yaml_settings, file_secret_settings)

    root_dir: Path = PROJECT_ROOT
    data_dir: Path = Path("data")
    config_dir: Path = Path("config")
    sql_dir: Path = Path("sql")
    log_format: Literal["json", "console"] = "console"

    backend: Literal["duckdb", "bigquery"] = "duckdb"
    gcp_project: str | None = None
    gcp_credentials_file: Path | None = None  # service-account JSON key file
    gcp_credentials_json: str | None = None  # or the JSON content itself (CI / secrets)
    bq_dataset: str = "shotlab"
    bq_location: str = "US"

    league: str = "EPL"
    backfill_start_season: int = 2022
    current_season: int = Field(default_factory=current_epl_season)

    # Understat has been offline since early Nov 2026; FotMob (free web pages) is the default.
    shot_source: Literal["fotmob", "understat"] = "fotmob"
    understat_base_url: str = "https://understat.com"
    fotmob_base_url: str = "https://www.fotmob.com"
    fpl_api_base_url: str = "https://fantasy.premierleague.com/api"
    fpl_core_base_url: str = (
        "https://raw.githubusercontent.com/olbauday/FPL-Core-Insights/main/data"
    )

    ingest: IngestConfig = Field(default_factory=IngestConfig)
    duckdb: DuckDBConfig = Field(default_factory=DuckDBConfig)

    def resolve(self, rel: Path) -> Path:
        return rel if rel.is_absolute() else self.root_dir / rel

    @property
    def raw_dir(self) -> Path:
        return self.resolve(self.data_dir) / "raw"

    @property
    def warehouse_dir(self) -> Path:
        return self.resolve(self.data_dir) / "warehouse"

    @property
    def teams_csv_path(self) -> Path:
        return self.resolve(self.config_dir) / "teams.csv"

    @property
    def resolved_sql_dir(self) -> Path:
        return self.resolve(self.sql_dir)


def _read_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


@lru_cache(maxsize=4)
def get_settings(root_dir: Path | None = None) -> Settings:
    """Load Settings (env > .env > config/settings.yaml > defaults)."""
    return Settings(root_dir=root_dir or PROJECT_ROOT)


@lru_cache(maxsize=4)
def load_similarity_config(root_dir: Path | None = None) -> SimilarityConfig:
    """Load similarity model configuration from config/similarity.yaml."""
    root = root_dir or PROJECT_ROOT
    return SimilarityConfig(**_read_yaml(root / "config" / "similarity.yaml"))


def describe_settings(settings: Settings) -> list[tuple[str, str, str]]:
    """Return (env var, value, source) rows for every setting, for `shotlab config`."""
    import os

    from dotenv import dotenv_values

    dotenv = {k.upper() for k in dotenv_values(DOTENV_PATH)} if DOTENV_PATH.exists() else set()
    yaml_cfg = _read_yaml(SETTINGS_YAML)
    secret = {"SHOTLAB_GCP_CREDENTIALS_JSON"}

    def source(env_name: str, yaml_path: tuple[str, ...]) -> str:
        if env_name in os.environ:
            return "environment"
        if env_name in dotenv:
            return ".env"
        node: Any = yaml_cfg
        for part in yaml_path:
            node = node.get(part) if isinstance(node, dict) else None
        return "config/settings.yaml" if node is not None else "default"

    rows: list[tuple[str, str, str]] = []
    for name in type(settings).model_fields:
        value = getattr(settings, name)
        if isinstance(value, BaseModel):
            for sub, subval in value.model_dump().items():
                env_name = f"SHOTLAB_{name.upper()}__{sub.upper()}"
                rows.append((env_name, str(subval), source(env_name, (name, sub))))
            continue
        env_name = f"SHOTLAB_{name.upper()}"
        shown = "***set***" if env_name in secret and value else str(value)
        rows.append((env_name, shown, source(env_name, (name,))))
    return rows

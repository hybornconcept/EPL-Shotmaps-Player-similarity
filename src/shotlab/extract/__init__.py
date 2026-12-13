"""ETL extractors for FotMob, Understat, FPL-Core-Insights, and Official FPL API."""

from shotlab.extract.fotmob import (
    FotMobBlockedError,
    FotMobExtractor,
    FotMobMismatchError,
    envelope_problem,
)
from shotlab.extract.fpl_api import FplApiExtractor
from shotlab.extract.fpl_core import FplCoreExtractor
from shotlab.extract.http import PoliteHttpClient, RawPayload, sha256_bytes
from shotlab.extract.pipeline import (
    ExtractSummary,
    backfill_seasons,
    default_sources,
    extract_season,
    raw_payload_path,
    save_raw_payload,
)
from shotlab.extract.understat import UnderstatExtractor

__all__ = [
    "ExtractSummary",
    "FotMobBlockedError",
    "FotMobExtractor",
    "FotMobMismatchError",
    "FplApiExtractor",
    "FplCoreExtractor",
    "PoliteHttpClient",
    "RawPayload",
    "UnderstatExtractor",
    "backfill_seasons",
    "default_sources",
    "envelope_problem",
    "extract_season",
    "raw_payload_path",
    "save_raw_payload",
    "sha256_bytes",
]

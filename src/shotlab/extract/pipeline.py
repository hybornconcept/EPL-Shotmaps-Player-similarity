"""Resumable raw payload extraction into data/raw/<source>/<season>/."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import httpx

from shotlab.extract.fotmob import (
    FotMobBlockedError,
    FotMobExtractor,
    FotMobMismatchError,
    envelope_problem,
)
from shotlab.extract.fpl_api import FplApiExtractor
from shotlab.extract.fpl_core import FplCoreExtractor
from shotlab.extract.http import PoliteHttpClient, RawPayload, sha256_bytes
from shotlab.extract.understat import UnderstatExtractor
from shotlab.logging import get_logger
from shotlab.settings import Settings

log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class ExtractSummary:
    season: int
    fetched: int
    skipped: int
    sources: tuple[str, ...]
    unresolved: int = 0  # finished FotMob matches we could not get a verified page for (retried)


def raw_payload_path(raw_dir: Path, payload: RawPayload) -> Path:
    ext = "csv" if payload.content_type == "csv" else "json"
    return raw_dir / payload.source / str(payload.season) / f"{payload.entity_id}.{ext}"


def save_raw_payload(raw_dir: Path, payload: RawPayload, full_refresh: bool = False) -> bool:
    """Write payload atomically if new or changed; return True if written."""
    dst = raw_payload_path(raw_dir, payload)
    # Skip disk write when identical content was already extracted
    if not full_refresh and dst.exists() and sha256_bytes(dst.read_bytes()) == payload.content_hash:
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    # Write to a temp file and os.replace so partial writes never corrupt raw data
    tmp = dst.with_suffix(dst.suffix + ".tmp")
    tmp.write_bytes(payload.data)
    os.replace(tmp, dst)
    return True


def pair_key(meta: dict) -> tuple[str, str]:  # type: ignore[type-arg]
    """Home/away pair of a match: unique within a season, identical across data sources."""
    return (
        str(meta.get("h", {}).get("title", "")).strip().lower(),
        str(meta.get("a", {}).get("title", "")).strip().lower(),
    )


def understat_pairs(raw_dir: Path, season: int) -> set[tuple[str, str]]:
    """Home/away pairs already stored from Understat for a season (avoids double counting)."""
    pairs: set[tuple[str, str]] = set()
    for fpath in (raw_dir / "understat" / str(season)).glob("match_*.json"):
        pairs.add(pair_key(json.loads(fpath.read_text(encoding="utf-8")).get("meta", {})))
    return pairs


def default_sources(settings: Settings) -> tuple[str, ...]:
    """Sources for a full pull: the configured shot source plus FPL-Core and the FPL API."""
    return (settings.shot_source, "fpl_core", "fpl_api")


def extract_season(
    settings: Settings,
    season: int,
    sources: tuple[str, ...] | None = None,
    since: date | None = None,
    full_refresh: bool = False,
    http: PoliteHttpClient | None = None,
) -> ExtractSummary:
    """Extract raw payloads for one season, skipping already-fetched matches."""
    sources = sources or default_sources(settings)
    client = http or PoliteHttpClient(settings.ingest)
    owns = http is None
    fetched = 0
    skipped = 0
    unresolved = 0

    try:
        # 0. FotMob (free): season fixtures/scores (1 request), then per-match shots and minutes.
        #    A refusal is logged and skipped so one flaky source never fails the whole ETL.
        if "fotmob" in sources or "fotmob_league" in sources:
            try:
                fm = FotMobExtractor(
                    client, league=settings.league, base_url=settings.fotmob_base_url
                )
                league_payload = fm.fetch_league_dates(season)
                if save_raw_payload(settings.raw_dir, league_payload, full_refresh=full_refresh):
                    fetched += 1
                else:
                    skipped += 1
                dates = json.loads(league_payload.data)["dates"]
                to_fetch = fm.list_matches(season, since=since, dates=dates)
                covered = understat_pairs(settings.raw_dir, season)
                for match in to_fetch if "fotmob" in sources else []:
                    mid = str(match["id"])
                    if pair_key(match) in covered:  # already have it from cached Understat data
                        skipped += 1
                        continue
                    existing = settings.raw_dir / "fotmob" / str(season) / f"match_{mid}.json"
                    if not full_refresh and existing.exists():
                        problem = envelope_problem(json.loads(existing.read_text(encoding="utf-8")))
                        if problem is None:
                            skipped += 1
                            continue
                        # Self-heal: a cached file from an older run fails verification -> redo it
                        log.warning("fotmob_cached_match_invalid", match_id=mid, problem=problem)
                        existing.unlink()
                    try:
                        payload = fm.fetch_match(match, season=season)
                    except FotMobMismatchError as exc:  # no verified page this run: retry next run
                        unresolved += 1
                        log.warning("fotmob_match_unresolved", match_id=mid, detail=str(exc))
                        continue
                    except FotMobBlockedError as exc:  # genuinely blocked: stop, do not hammer
                        log.warning("fotmob_blocked_stopping", match_id=mid, error=str(exc))
                        break
                    except httpx.HTTPError as exc:
                        log.warning("fotmob_match_failed", match_id=mid, error=str(exc))
                        continue
                    if save_raw_payload(settings.raw_dir, payload, full_refresh=full_refresh):
                        fetched += 1
                    else:
                        skipped += 1
            except (FotMobBlockedError, httpx.HTTPError) as exc:
                log.warning("fotmob_unavailable", season=season, error=str(exc))

        # 1. Understat (offline since Nov 2026; kept for when it returns)
        if "understat" in sources or "understat_league" in sources:
            us = UnderstatExtractor(
                client, league=settings.league, base_url=settings.understat_base_url
            )
            league_payload = us.fetch_league_dates(season)
            if save_raw_payload(settings.raw_dir, league_payload, full_refresh=full_refresh):
                fetched += 1
            else:
                skipped += 1
            dates = json.loads(league_payload.data)["dates"]
            to_fetch = us.list_matches(season, since=since, dates=dates)
            for match in to_fetch if "understat" in sources else []:
                mid = str(match["id"])
                existing = settings.raw_dir / "understat" / str(season) / f"match_{mid}.json"
                if not full_refresh and existing.exists():
                    skipped += 1
                    continue
                payload = us.fetch_match(mid, season=season, match_meta=match)
                if save_raw_payload(settings.raw_dir, payload, full_refresh=full_refresh):
                    fetched += 1
                else:
                    skipped += 1

        # 2. FPL-Core-Insights: per-gameweek player match stats CSVs (recent seasons only)
        if "fpl_core" in sources and season >= settings.current_season - 1:
            fc = FplCoreExtractor(client, base_url=settings.fpl_core_base_url)
            for payload in fc.fetch_season(season):
                if save_raw_payload(settings.raw_dir, payload, full_refresh=full_refresh):
                    fetched += 1
                else:
                    skipped += 1

        # 3. Official FPL API: current-season player master list (positions & clubs)
        if "fpl_api" in sources and season == settings.current_season:
            fa = FplApiExtractor(client, base_url=settings.fpl_api_base_url)
            payload = fa.fetch_bootstrap(season)
            if save_raw_payload(settings.raw_dir, payload, full_refresh=full_refresh):
                fetched += 1
            else:
                skipped += 1
    finally:
        if owns:
            client.close()

    log.info(
        "extract_complete",
        season=season,
        fetched=fetched,
        skipped=skipped,
        unresolved=unresolved,
        sources=sources,
    )
    return ExtractSummary(
        season=season, fetched=fetched, skipped=skipped, sources=sources, unresolved=unresolved
    )


def backfill_seasons(
    settings: Settings,
    start_season: int | None = None,
    end_season: int | None = None,
    full_refresh: bool = False,
) -> list[ExtractSummary]:
    """Resumably extract seasons from start_season to end_season."""
    start = start_season or settings.backfill_start_season
    end = end_season or settings.current_season
    client = PoliteHttpClient(settings.ingest)
    try:
        return [
            extract_season(settings, s, full_refresh=full_refresh, http=client)
            for s in range(start, end + 1)
        ]
    finally:
        client.close()

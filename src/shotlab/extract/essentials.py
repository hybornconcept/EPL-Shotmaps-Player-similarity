"""Run-once "essentials": club list and club badge images.

Clubs and their badges almost never change, so they are fetched once (by ``shotlab essentials``),
stored in BigQuery as the small ``team_logos`` table and never touched by the regular ETL.
Players, shots and stats (which change when players move in January) are refreshed by the
regular run instead.

Badge source: the official Premier League badge CDN, addressed by the club ``code`` that the
free FPL API publishes. The badges are the clubs' trademarks; use them for a non-commercial
showcase only. If a badge cannot be fetched the app falls back to a coloured initials badge.
"""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime

import httpx
import pandas as pd

from shotlab.extract.fpl_api import FplApiExtractor
from shotlab.extract.http import PoliteHttpClient
from shotlab.extract.pipeline import save_raw_payload
from shotlab.logging import get_logger
from shotlab.settings import Settings
from shotlab.transform.etl import write_parquet

log = get_logger(__name__)

BADGE_URLS = (
    "https://resources.premierleague.com/premierleague/badges/100/t{code}.png",
    "https://resources.premierleague.com/premierleague/badges/70/t{code}.png",
)
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def _bootstrap(settings: Settings, http: PoliteHttpClient) -> dict:  # type: ignore[type-arg]
    path = settings.raw_dir / "fpl_api" / str(settings.current_season) / "bootstrap_static.json"
    if not path.exists():
        payload = FplApiExtractor(http, base_url=settings.fpl_api_base_url).fetch_bootstrap(
            settings.current_season
        )
        save_raw_payload(settings.raw_dir, payload)
    return json.loads(path.read_text(encoding="utf-8"))  # type: ignore[no-any-return]


def fetch_team_logos(
    settings: Settings, http: PoliteHttpClient | None = None, force: bool = False
) -> pd.DataFrame:
    """Download each club's badge once (cached in data/raw/essentials) and write team_logos.parquet.

    Returns the frame (team_id, logo_png_b64, source_url, fetched_at). Clubs whose badge could not
    be fetched are left out; the app then shows initials for them.
    """
    client = http or PoliteHttpClient(settings.ingest)
    try:
        boot = _bootstrap(settings, client)
        teams = pd.read_csv(settings.teams_csv_path)
        by_short = dict(zip(teams["fpl_short"], teams["team_key"], strict=False))
        cache = settings.raw_dir / "essentials" / "team_logos"
        cache.mkdir(parents=True, exist_ok=True)

        rows: list[dict[str, object]] = []
        for t in boot.get("teams", []):
            team_id = by_short.get(str(t.get("short_name", "")))
            if team_id is None:
                log.warning("logo_team_unmapped", fpl_team=t.get("name"), hint="add to teams.csv")
                continue
            dst = cache / f"{team_id}.png"
            source = "cache"
            data: bytes | None = dst.read_bytes() if dst.exists() and not force else None
            if data is None:
                for template in BADGE_URLS:
                    url = template.format(code=t["code"])
                    try:
                        resp = client.get(url, allow_404=True)
                    except httpx.HTTPError as exc:
                        log.warning("logo_fetch_failed", team=team_id, url=url, error=str(exc))
                        continue
                    if resp.status_code == 200 and resp.content.startswith(PNG_MAGIC):
                        data, source = resp.content, url
                        dst.write_bytes(data)
                        break
            if data is None:
                log.warning("logo_missing", team=team_id)
                continue
            rows.append(
                {
                    "team_id": team_id,
                    "logo_png_b64": base64.b64encode(data).decode("ascii"),
                    "source_url": source,
                    "fetched_at": datetime.now(UTC).replace(tzinfo=None),
                }
            )
    finally:
        if http is None:
            client.close()

    df = pd.DataFrame(rows, columns=["team_id", "logo_png_b64", "source_url", "fetched_at"])
    if not df.empty:
        write_parquet(df, settings.warehouse_dir / "team_logos.parquet", sort_by=["team_id"])
    log.info("team_logos_built", clubs=len(df))
    return df

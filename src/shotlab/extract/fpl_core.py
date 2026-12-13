"""FPL-Core-Insights extractor (GitHub CSVs for per-match player stats)."""

from __future__ import annotations

from shotlab.extract.http import PoliteHttpClient, RawPayload

RAW_BASE = "https://raw.githubusercontent.com/olbauday/FPL-Core-Insights/main/data"
MAX_GAMEWEEKS = 38


class FplCoreExtractor:
    """Extracts per-gameweek playermatchstats.csv from olbauday/FPL-Core-Insights."""

    name = "fpl_core"

    def __init__(self, http: PoliteHttpClient, base_url: str = RAW_BASE) -> None:
        self.http = http
        self.base_url = base_url.rstrip("/")

    def fetch_gameweek_stats(self, season: int, gameweek: int) -> RawPayload | None:
        """Fetch playermatchstats.csv for one gameweek, returning None if unavailable."""
        folder = f"{season}-{season + 1}"
        candidates = (
            f"{self.base_url}/{folder}/By%20Tournament/Premier%20League/GW{gameweek}/playermatchstats.csv",
            f"{self.base_url}/{folder}/By%20Gameweek/GW{gameweek}/playermatchstats.csv",
        )
        for url in candidates:
            resp = self.http.get(url, allow_404=True)
            if resp.status_code == 200 and resp.content.strip():
                return RawPayload(
                    source=self.name,
                    url=url,
                    season=season,
                    entity_id=f"gw_{gameweek:02d}",
                    content_type="csv",
                    data=resp.content,
                )
        return None

    def fetch_season(self, season: int, max_gw: int = MAX_GAMEWEEKS) -> list[RawPayload]:
        """Fetch published gameweeks for a season, stopping after 2 consecutive 404s."""
        payloads: list[RawPayload] = []
        misses = 0
        for gw in range(1, max_gw + 1):
            payload = self.fetch_gameweek_stats(season, gw)
            if payload is None:
                misses += 1
                if misses >= 2 and payloads:
                    break
                continue
            misses = 0
            payloads.append(payload)
        return payloads

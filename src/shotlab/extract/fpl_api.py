"""Official Fantasy Premier League API extractor."""

from __future__ import annotations

from shotlab.extract.http import PoliteHttpClient, RawPayload

FPL_API_BASE = "https://fantasy.premierleague.com/api"


class FplApiExtractor:
    """Extracts official FPL bootstrap-static (players, teams)."""

    name = "fpl_api"

    def __init__(self, http: PoliteHttpClient, base_url: str = FPL_API_BASE) -> None:
        self.http = http
        self.base_url = base_url.rstrip("/")

    def fetch_bootstrap(self, season: int) -> RawPayload:
        """Fetch bootstrap-static player & team master payload."""
        url = f"{self.base_url}/bootstrap-static/"
        resp = self.http.get(url)
        return RawPayload(
            source=self.name,
            url=url,
            season=season,
            entity_id="bootstrap_static",
            content_type="json",
            data=resp.content,
        )

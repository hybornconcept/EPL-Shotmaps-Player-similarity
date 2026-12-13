"""Understat extractor using AJAX endpoints with HTML script fallback."""

from __future__ import annotations

import json
import re
from datetime import date, datetime
from typing import Any

from shotlab.extract.http import PoliteHttpClient, RawPayload

BASE_URL = "https://understat.com"


def _decode_escaped_json(html: str, var_name: str) -> Any:
    pattern = re.compile(rf"var\s+{re.escape(var_name)}\s*=\s*JSON\.parse\('([^']+)'\)")
    match = pattern.search(html)
    if not match:
        raise ValueError(f"Could not locate Understat variable {var_name!r} in HTML")
    decoded = match.group(1).encode("utf-8").decode("unicode_escape")
    return json.loads(decoded)


class UnderstatExtractor:
    """Extracts EPL matches, shots, and player minutes from Understat."""

    name = "understat"

    def __init__(
        self, http: PoliteHttpClient, league: str = "EPL", base_url: str = BASE_URL
    ) -> None:
        self.http = http
        self.league = league
        self.base_url = base_url.rstrip("/")

    def _ajax_headers(self, referer: str) -> dict[str, str]:
        return {
            "X-Requested-With": "XMLHttpRequest",
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "Referer": referer,
        }

    def fetch_league_dates(self, season: int) -> RawPayload:
        """One request: every fixture of the season with scores/xG (results and upcoming)."""
        url = f"{self.base_url}/getLeagueData/{self.league}/{season}"
        resp = self.http.get(
            url, headers=self._ajax_headers(f"{self.base_url}/league/{self.league}/{season}")
        )
        payload = resp.json() if "json" in resp.headers.get("content-type", "").lower() else None
        dates: list[dict[str, Any]] = (
            payload.get("dates", [])
            if isinstance(payload, dict)
            else _decode_escaped_json(resp.text, "datesData")
        )
        envelope = {"season": season, "league": self.league, "dates": dates}
        return RawPayload(
            source=self.name,
            url=url,
            season=season,
            entity_id="league_dates",
            content_type="json",
            data=json.dumps(envelope, ensure_ascii=False).encode(),
        )

    def list_matches(
        self,
        season: int,
        since: date | None = None,
        dates: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        """Return finished matches for league & season (reuses ``dates`` if already fetched)."""
        if dates is None:
            dates = json.loads(self.fetch_league_dates(season).data)["dates"]
        matches: list[dict[str, Any]] = []
        for m in dates or []:
            if not m.get("isResult"):
                continue
            dt_str = str(m.get("datetime", ""))[:10]
            if since and dt_str and datetime.strptime(dt_str, "%Y-%m-%d").date() < since:
                continue
            matches.append(m)
        return matches

    def fetch_match(
        self, match_id: str, season: int, match_meta: dict[str, Any] | None = None
    ) -> RawPayload:
        """Fetch raw shot + roster JSON for one Understat match."""
        url = f"{self.base_url}/getMatchData/{match_id}"
        resp = self.http.get(url, headers=self._ajax_headers(f"{self.base_url}/match/{match_id}"))
        if "json" in resp.headers.get("content-type", "").lower():
            parsed = resp.json()
        else:
            parsed = {
                "shots": _decode_escaped_json(resp.text, "shotsData"),
                "rosters": _decode_escaped_json(resp.text, "rostersData"),
            }
        envelope = {
            "match_id": str(match_id),
            "season": season,
            "league": self.league,
            "meta": match_meta or {},
            "shots": parsed.get("shots", parsed.get("shotsData", {})),
            "rosters": parsed.get("rosters", parsed.get("rostersData", {})),
        }
        return RawPayload(
            source=self.name,
            url=url,
            season=season,
            entity_id=f"match_{match_id}",
            content_type="json",
            data=json.dumps(envelope, ensure_ascii=False).encode(),
        )

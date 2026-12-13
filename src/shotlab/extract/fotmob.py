"""FotMob extractor: free replacement for Understat shot data (xG + shot coordinates).

FotMob's public web pages embed their data as JSON in a ``<script id="__NEXT_DATA__">`` tag, so no
API key, account or paid plan is needed. This module reads those pages politely (rate limited,
identifying User-Agent) and converts them to the *same raw envelope* the Understat extractor wrote,
so the transform/SQL/app layers keep working unchanged:

    {"match_id", "season", "league", "meta": {...}, "shots": {"h": [...], "a": [...]},
     "rosters": {"h": {...}, "a": {...}}}

Files are written under ``data/raw/fotmob/<season>/`` (``league_dates.json`` + ``match_<id>.json``).

Nothing here tries to bypass FotMob's access controls: if FotMob answers 401/403 the extractor
raises ``FotMobBlockedError`` and the pipeline logs a warning instead of failing the whole ETL.
"""

from __future__ import annotations

import json
import re
import statistics
import time
from datetime import date, datetime
from typing import Any

import httpx

from shotlab.extract.http import PoliteHttpClient, RawPayload
from shotlab.logging import get_logger

log = get_logger(__name__)

BASE_URL = "https://www.fotmob.com"
PREMIER_LEAGUE_ID = 47
LEAGUE_IDS = {"EPL": PREMIER_LEAGUE_ID}

PITCH_LENGTH_M = 105.0
PITCH_WIDTH_M = 68.0

_NEXT_DATA_RE = re.compile(
    r'<script[^>]*id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.DOTALL | re.IGNORECASE
)

# FotMob display names -> names used in config/teams.csv (understat_name / canonical_name).
TEAM_ALIASES: dict[str, str] = {
    "man city": "Manchester City",
    "man utd": "Manchester United",
    "manchester utd": "Manchester United",
    "newcastle": "Newcastle United",
    "spurs": "Tottenham",
    "tottenham hotspur": "Tottenham",
    "wolves": "Wolverhampton Wanderers",
    "west ham united": "West Ham",
    "brighton & hove albion": "Brighton",
    "brighton and hove albion": "Brighton",
    "leeds united": "Leeds",
    "leicester city": "Leicester",
    "afc bournemouth": "Bournemouth",
    "ipswich town": "Ipswich",
    "luton town": "Luton",
    "coventry city": "Coventry",
    "hull city": "Hull",
    "nott'm forest": "Nottingham Forest",
    "nottm forest": "Nottingham Forest",
    "sheffield utd": "Sheffield United",
}

_RESULT_MAP = {
    "goal": "Goal",
    "attemptsaved": "SavedShot",
    "saved": "SavedShot",
    "miss": "MissedShots",
    "missed": "MissedShots",
    "post": "ShotOnPost",
    "blocked": "BlockedShot",
}

_SITUATION_MAP = {
    "regularplay": "OpenPlay",
    "fastbreak": "OpenPlay",
    "individualplay": "OpenPlay",
    "fromcorner": "FromCorner",
    "corner": "FromCorner",
    "setpiece": "SetPiece",
    "throwinsetpiece": "SetPiece",
    "freekick": "DirectFreekick",
    "penalty": "Penalty",
}

_SHOT_TYPE_MAP = {
    "rightfoot": "RightFoot",
    "leftfoot": "LeftFoot",
    "header": "Head",
    "head": "Head",
}


class FotMobBlockedError(RuntimeError):
    """FotMob refused the request (401/403/429) or returned a page without embedded data."""


class FotMobMismatchError(FotMobBlockedError):
    """FotMob answered, but never with the finished match we asked for (stale/sibling page)."""


def envelope_problem(env: dict[str, Any]) -> str | None:
    """Why a FotMob match envelope cannot be trusted, or None when it is complete and consistent.

    Used at fetch time (never cache bad data), when re-reading the cache (self-heal) and in the
    loader, so one wrong page can never reach the warehouse or fail the quality gate.
    """
    side = env.get("shots") or {}
    shots = [*side.get("h", []), *side.get("a", [])]
    if not shots:  # pre-match snapshot or a fixture that has not been played yet
        return "no shots (pre-match snapshot or another fixture)"
    goals = (env.get("meta") or {}).get("goals")
    if goals is not None:
        # Shot goals must add up to the final score, and neither team may out-score its own tally
        # (own goals are the only goals that may sit on the "wrong" side).
        home, away = int(goals["h"]), int(goals["a"])
        n_h = sum(s.get("result") == "Goal" for s in side.get("h", []))
        n_a = sum(s.get("result") == "Goal" for s in side.get("a", []))
        own = sum(s.get("result") == "OwnGoal" for s in shots)
        if n_h > home or n_a > away or n_h + n_a + own != home + away:
            seen = n_h + n_a + own
            return f"shots show {seen} goals ({n_h}-{n_a}) but the score is {home}-{away}"
    return None


def normalize_team(name: str) -> str:
    """Map a FotMob team name onto the names used in config/teams.csv."""
    clean = (name or "").strip()
    return TEAM_ALIASES.get(clean.lower(), clean)


def parse_next_data(html: str) -> dict[str, Any]:
    """Return the JSON object embedded in the page's ``__NEXT_DATA__`` script tag."""
    match = _NEXT_DATA_RE.search(html)
    if not match:
        raise FotMobBlockedError("page has no __NEXT_DATA__ block (blocked or layout changed)")
    return json.loads(match.group(1))  # type: ignore[no-any-return]


def _page_props(next_data: dict[str, Any]) -> dict[str, Any]:
    props = next_data.get("props", {}).get("pageProps", {})
    return props if isinstance(props, dict) else {}


def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _score(status: dict[str, Any]) -> tuple[int | None, int | None]:
    text = str(status.get("scoreStr") or "")
    m = re.match(r"\s*(\d+)\s*-\s*(\d+)\s*$", text)
    return (int(m.group(1)), int(m.group(2))) if m else (None, None)


def fixtures_to_dates(all_matches: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Convert FotMob league fixtures to the Understat ``dates`` list shape used elsewhere."""
    dates: list[dict[str, Any]] = []
    for m in all_matches:
        status = m.get("status", {}) or {}
        if status.get("cancelled"):
            continue
        home, away = m.get("home", {}) or {}, m.get("away", {}) or {}
        finished = bool(status.get("finished"))
        h_goals, a_goals = _score(status)
        utc = str(status.get("utcTime") or "")
        stamp = utc.replace("T", " ")[:19] if utc else ""
        entry: dict[str, Any] = {
            "id": str(m["id"]),
            "isResult": finished,
            "datetime": stamp,
            "h": {
                "id": str(home.get("id", "")),
                "title": normalize_team(str(home.get("name") or home.get("longName") or "")),
            },
            "a": {
                "id": str(away.get("id", "")),
                "title": normalize_team(str(away.get("name") or away.get("longName") or "")),
            },
            "page_url": str(m.get("pageUrl") or ""),
        }
        if finished and h_goals is not None and a_goals is not None:
            entry["goals"] = {"h": h_goals, "a": a_goals}
        dates.append(entry)
    return dates


def _orientation_flips(shots: list[dict[str, Any]]) -> dict[Any, bool]:
    """Decide per team whether its shots point at x=0 (and so must be mirrored to x=105)."""
    by_team: dict[Any, list[float]] = {}
    for s in shots:
        if s.get("isOwnGoal"):
            continue
        by_team.setdefault(s.get("teamId"), []).append(_to_float(s.get("x")))
    return {
        team: bool(xs) and statistics.median(xs) < PITCH_LENGTH_M / 2
        for team, xs in by_team.items()
    }


def _minute(shot: dict[str, Any]) -> int:
    return int(_to_float(shot.get("min"))) + int(_to_float(shot.get("minAdded")))


def convert_shot(
    shot: dict[str, Any],
    *,
    match_id: str,
    season: int,
    side: str,
    h_team: str,
    a_team: str,
    match_date: str,
    flip: bool,
) -> dict[str, Any]:
    """Convert one FotMob shot dict to the Understat-shaped shot row."""
    x_m, y_m = _to_float(shot.get("x")), _to_float(shot.get("y"))
    if flip:
        x_m, y_m = PITCH_LENGTH_M - x_m, PITCH_WIDTH_M - y_m
    event = str(shot.get("eventType") or "").replace(" ", "").lower()
    situation = str(shot.get("situation") or "RegularPlay").replace(" ", "").lower()
    shot_type = str(shot.get("shotType") or "").replace(" ", "").lower()
    result = "OwnGoal" if shot.get("isOwnGoal") else _RESULT_MAP.get(event, "MissedShots")
    return {
        "id": f"fm{shot['id']}",
        "minute": str(_minute(shot)),
        "result": result,
        "X": str(round(min(max(x_m / PITCH_LENGTH_M, 0.0), 1.0), 4)),
        "Y": str(round(min(max(y_m / PITCH_WIDTH_M, 0.0), 1.0), 4)),
        "xG": str(round(_to_float(shot.get("expectedGoals")), 4)),
        "player": str(shot.get("fullName") or shot.get("playerName") or ""),
        "player_id": str(shot.get("playerId", "")),
        "h_a": side,
        "situation": _SITUATION_MAP.get(situation, "OpenPlay"),
        "season": str(season),
        "shotType": _SHOT_TYPE_MAP.get(shot_type, "Other"),
        "match_id": match_id,
        "h_team": h_team,
        "a_team": a_team,
        "player_assisted": "",
        "lastAction": "",
        "date": match_date,
    }


def _roster(team_block: dict[str, Any], match_end: int) -> dict[str, dict[str, Any]]:
    """Build an Understat-style roster ({player_id: {...}}) with minutes from FotMob lineups."""
    roster: dict[str, dict[str, Any]] = {}
    for group, starter in (("starters", True), ("subs", False)):
        for p in team_block.get(group, []) or []:
            pid = str(p.get("id", ""))
            if not pid:
                continue
            on = p.get("timeSubbedOn")
            off = p.get("timeSubbedOut")
            if starter:
                minutes = int(_to_float(off, match_end)) - 0
            elif on is None:
                minutes = 0  # unused substitute
            else:
                minutes = int(_to_float(off, match_end)) - int(_to_float(on))
            name = p.get("name") or " ".join(
                x for x in (p.get("firstName"), p.get("lastName")) if x
            )
            roster[pid] = {
                "player_id": pid,
                "player": str(name or ""),
                "time": str(max(minutes, 0)),
                "position": "",
                "own_goals": "0",
            }
    return roster


def match_to_envelope(
    page_props: dict[str, Any], *, match_id: str, season: int, league: str, meta: dict[str, Any]
) -> dict[str, Any]:
    """Convert a FotMob match page's ``pageProps`` into the shared raw match envelope."""
    content = page_props.get("content", {}) or {}
    shots = list((content.get("shotmap", {}) or {}).get("shots", []) or [])
    h_team = str(meta.get("h", {}).get("title") or "Home")
    a_team = str(meta.get("a", {}).get("title") or "Away")
    h_id = str(meta.get("h", {}).get("id") or "")
    match_date = str(meta.get("datetime") or "")[:10]
    flips = _orientation_flips(shots)

    out: dict[str, list[dict[str, Any]]] = {"h": [], "a": []}
    for s in shots:
        if "id" not in s:
            continue
        side = "h" if str(s.get("teamId")) == h_id else "a"
        out[side].append(
            convert_shot(
                s,
                match_id=match_id,
                season=season,
                side=side,
                h_team=h_team,
                a_team=a_team,
                match_date=match_date,
                flip=flips.get(s.get("teamId"), False),
            )
        )

    match_end = max([90, *(_minute(s) for s in shots)])
    lineup = content.get("lineup", {}) or {}
    rosters = {
        "h": _roster(lineup.get("homeTeam", {}) or {}, match_end),
        "a": _roster(lineup.get("awayTeam", {}) or {}, match_end),
    }
    return {
        "match_id": match_id,
        "season": season,
        "league": league,
        "meta": {k: v for k, v in meta.items() if k != "page_url"},
        "shots": out,
        "rosters": rosters,
    }


class FotMobExtractor:
    """Extracts EPL fixtures, shots (xG + coordinates) and minutes from FotMob web pages."""

    name = "fotmob"

    def __init__(
        self, http: PoliteHttpClient, league: str = "EPL", base_url: str = BASE_URL
    ) -> None:
        self.http = http
        self.league = league
        self.base_url = base_url.rstrip("/")
        self.league_id = LEAGUE_IDS.get(league, PREMIER_LEAGUE_ID)

    def _get_page_props(self, url: str) -> dict[str, Any]:
        try:
            resp = self.http.get(url, headers={"Accept": "text/html,application/xhtml+xml"})
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            if code in (401, 403, 429):
                raise FotMobBlockedError(f"FotMob refused {url} (HTTP {code})") from exc
            raise
        return _page_props(parse_next_data(resp.text))

    def fetch_league_dates(self, season: int) -> RawPayload:
        """One request: all season fixtures (results + upcoming) in Understat ``dates`` shape."""
        url = (
            f"{self.base_url}/leagues/{self.league_id}/overview/premier-league"
            f"?season={season}%2F{season + 1}"
        )
        props = self._get_page_props(url)
        fixtures = props.get("fixtures", {}) or {}
        all_matches = fixtures.get("allMatches") or (props.get("matches", {}) or {}).get(
            "allMatches"
        )
        if not all_matches:
            raise FotMobBlockedError(
                "league page contained no fixtures (blocked or layout changed)"
            )
        envelope = {
            "season": season,
            "league": self.league,
            "dates": fixtures_to_dates(all_matches),
        }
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
        """Return finished matches (reuses ``dates`` if already fetched)."""
        if dates is None:
            dates = json.loads(self.fetch_league_dates(season).data)["dates"]
        out: list[dict[str, Any]] = []
        for m in dates or []:
            if not m.get("isResult"):
                continue
            dt_str = str(m.get("datetime", ""))[:10]
            if since and dt_str and datetime.strptime(dt_str, "%Y-%m-%d").date() < since:
                continue
            out.append(m)
        return out

    def fetch_match(self, match: dict[str, Any], season: int) -> RawPayload:
        """Fetch shots + lineups for one finished match, verified to be that exact match.

        A pairing's home and away fixtures share ONE page address (the ``#id`` is browser-only),
        and FotMob may serve a stale pre-match snapshot or the sibling fixture. So every page is
        checked (right match id, shots present, shot goals == score) and, if it fails, retried
        with cache-busting query strings. Nothing unverified is ever returned.
        """
        match_id = str(match["id"])
        path = str(match.get("page_url") or f"/match/{match_id}").split("#")[0]
        forms = ("", f"?matchId={match_id}", f"?matchId={match_id}&_={int(time.time())}")
        reasons: list[str] = []
        for query in forms:
            url = f"{self.base_url}{path}{query}"
            try:
                props = self._get_page_props(url)
            except FotMobBlockedError as exc:
                if not query:  # the plain URL is refused: FotMob is blocking us, stop here
                    raise
                reasons.append(f"{query}: {exc}")
                continue
            except httpx.HTTPError as exc:  # 404 etc. on this URL form: try the next one
                reasons.append(f"{query or 'plain'}: {exc.__class__.__name__}")
                continue
            page_id = str((props.get("general") or {}).get("matchId") or "")
            if page_id and page_id != match_id:
                reasons.append(f"{query or 'plain'}: page is match {page_id}")
                continue
            envelope = match_to_envelope(
                props, match_id=match_id, season=season, league=self.league, meta=match
            )
            problem = envelope_problem(envelope)
            if problem:
                reasons.append(f"{query or 'plain'}: {problem}")
                continue
            if query:
                log.info("fotmob_match_recovered", match_id=match_id, via=query.split("&")[0])
            return RawPayload(
                source=self.name,
                url=url,
                season=season,
                entity_id=f"match_{match_id}",
                content_type="json",
                data=json.dumps(envelope, ensure_ascii=False).encode(),
            )
        who = f"{match['h']['title']} v {match['a']['title']}"
        raise FotMobMismatchError(f"match {match_id} ({who}): " + "; ".join(reasons))

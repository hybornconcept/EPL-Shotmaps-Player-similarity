"""FotMob extractor: page parsing, envelope conversion, pipeline fallback and de-duplication."""

from __future__ import annotations

import json

import httpx
import pytest
import respx

from shotlab.extract import (
    FotMobBlockedError,
    FotMobExtractor,
    FotMobMismatchError,
    PoliteHttpClient,
    envelope_problem,
    extract_season,
)
from shotlab.extract.fotmob import match_to_envelope, parse_next_data
from shotlab.settings import IngestConfig, Settings
from shotlab.transform import run_transform
from shotlab.transform.etl import _load_raw_frames


def _page(props: dict) -> str:  # type: ignore[type-arg]
    blob = json.dumps({"props": {"pageProps": props}})
    return f'<html><script id="__NEXT_DATA__" type="application/json">{blob}</script></html>'


LEAGUE_PROPS = {
    "fixtures": {
        "allMatches": [
            {
                "id": 111,
                "pageUrl": "/matches/arsenal-vs-man-city/abc#111",
                "home": {"id": 9825, "name": "Arsenal"},
                "away": {"id": 8456, "name": "Man City"},
                "status": {
                    "finished": True,
                    "utcTime": "2026-08-22T11:30:00.000Z",
                    "scoreStr": "1 - 0",
                },
            },
            {
                "id": 222,
                "pageUrl": "/matches/x/y#222",
                "home": {"id": 1, "name": "Chelsea"},
                "away": {"id": 2, "name": "Spurs"},
                "status": {"finished": False, "utcTime": "2027-05-01T15:00:00.000Z"},
            },
        ]
    }
}

# Man City's shots are given pointing at x=0 (mirrored); Arsenal's point at x=105.
MATCH_PROPS = {
    "content": {
        "shotmap": {
            "shots": [
                {
                    "id": 1,
                    "teamId": 9825,
                    "playerId": 10,
                    "playerName": "Bukayo Saka",
                    "x": 94.0,
                    "y": 30.0,
                    "min": 12,
                    "minAdded": 0,
                    "eventType": "Goal",
                    "expectedGoals": 0.31,
                    "shotType": "LeftFoot",
                    "situation": "RegularPlay",
                },
                {
                    "id": 2,
                    "teamId": 9825,
                    "playerId": 11,
                    "playerName": "Kai Havertz",
                    "x": 92.0,
                    "y": 40.0,
                    "min": 45,
                    "minAdded": 2,
                    "eventType": "Miss",
                    "expectedGoals": 0.08,
                    "shotType": "Header",
                    "situation": "FromCorner",
                },
                {
                    "id": 3,
                    "teamId": 8456,
                    "playerId": 20,
                    "playerName": "Erling Haaland",
                    "x": 10.0,
                    "y": 34.0,
                    "min": 70,
                    "minAdded": 0,
                    "eventType": "AttemptSaved",
                    "expectedGoals": 0.5,
                    "shotType": "RightFoot",
                    "situation": "Penalty",
                },
            ]
        },
        "lineup": {
            "homeTeam": {
                "starters": [{"id": 10, "name": "Bukayo Saka", "timeSubbedOut": 80}],
                "subs": [
                    {"id": 12, "name": "Sub On", "timeSubbedOn": 80},
                    {"id": 13, "name": "Unused"},
                ],
            },
            "awayTeam": {"starters": [{"id": 20, "name": "Erling Haaland"}], "subs": []},
        },
    }
}


def test_parse_next_data_rejects_pages_without_data() -> None:
    with pytest.raises(FotMobBlockedError):
        parse_next_data("<html>Access denied</html>")


def test_match_to_envelope_matches_understat_shape() -> None:
    meta = {
        "id": "111",
        "datetime": "2026-08-22 11:30:00",
        "h": {"id": "9825", "title": "Arsenal"},
        "a": {"id": "8456", "title": "Manchester City"},
    }
    env = match_to_envelope(MATCH_PROPS, match_id="111", season=2026, league="EPL", meta=meta)

    h, a = env["shots"]["h"], env["shots"]["a"]
    assert [s["id"] for s in h] == ["fm1", "fm2"] and [s["id"] for s in a] == ["fm3"]
    assert (h[0]["result"], h[0]["shotType"], h[0]["situation"]) == ("Goal", "LeftFoot", "OpenPlay")
    assert (h[1]["shotType"], h[1]["situation"], h[1]["minute"]) == ("Head", "FromCorner", "47")
    # Mirrored team is flipped so every team attacks x=1 (goal side)
    assert float(a[0]["X"]) == pytest.approx(95 / 105, abs=1e-3)
    assert float(a[0]["Y"]) == pytest.approx(34 / 68, abs=1e-3)
    assert a[0]["situation"] == "Penalty" and a[0]["result"] == "SavedShot"
    # Minutes: starter subbed off at 80, sub played 80..90, unused sub 0, full-game starter 90
    mins = {k: v["time"] for k, v in env["rosters"]["h"].items()}
    assert mins == {"10": "80", "12": "10", "13": "0"}
    assert env["rosters"]["a"]["20"]["time"] == "90"


@respx.mock
def test_extractor_and_pipeline_end_to_end(tmp_settings: Settings) -> None:
    respx.get(url__startswith="https://www.fotmob.com/leagues/47/overview/premier-league").mock(
        return_value=httpx.Response(200, text=_page(LEAGUE_PROPS))
    )
    respx.get("https://www.fotmob.com/matches/arsenal-vs-man-city/abc").mock(
        return_value=httpx.Response(200, text=_page(MATCH_PROPS))
    )
    tmp_settings.ingest = IngestConfig(min_delay_seconds=0.0, max_retries=1, timeout_seconds=5.0)
    tmp_settings.current_season = 2026

    summary = extract_season(tmp_settings, 2026, sources=("fotmob",))
    assert summary.fetched == 2  # league_dates + one finished match (upcoming one is skipped)
    raw = tmp_settings.raw_dir / "fotmob" / "2026"
    assert (raw / "league_dates.json").exists() and (raw / "match_111.json").exists()

    # Second run is incremental: nothing new to fetch
    again = extract_season(tmp_settings, 2026, sources=("fotmob",))
    assert again.fetched == 0

    frames = _load_raw_frames(tmp_settings)
    shots = frames["raw_understat_shots"]
    assert len(shots) == 3
    saka = shots[shots["player"] == "Bukayo Saka"].iloc[0]
    assert saka["result"] == "Goal" and saka["h_team"] == "Arsenal"
    assert (shots["situation"] == "Penalty").sum() == 1
    assert frames["raw_understat_matches"].iloc[0]["away_team"] == "Manchester City"


@respx.mock
def test_blocked_fotmob_does_not_fail_the_etl(tmp_settings: Settings) -> None:
    respx.get(url__startswith="https://www.fotmob.com").mock(return_value=httpx.Response(403))
    tmp_settings.ingest = IngestConfig(min_delay_seconds=0.0, max_retries=1, timeout_seconds=5.0)
    summary = extract_season(tmp_settings, 2026, sources=("fotmob",))
    assert summary.fetched == 0


@respx.mock
def test_extractor_raises_blocked_on_403() -> None:
    respx.get(url__startswith="https://www.fotmob.com").mock(return_value=httpx.Response(403))
    http = PoliteHttpClient(IngestConfig(min_delay_seconds=0.0, max_retries=1, timeout_seconds=5.0))
    try:
        with pytest.raises(FotMobBlockedError):
            FotMobExtractor(http).fetch_league_dates(2026)
    finally:
        http.close()


def test_understat_cached_matches_are_not_double_counted(tmp_settings: Settings) -> None:
    from shotlab.transform import seed_demo_raw

    seed_demo_raw(tmp_settings)
    before = run_transform(tmp_settings).table_rows["shots"]
    # Copy one demo Understat match as a "FotMob" file for the same fixture
    src = next((tmp_settings.raw_dir / "understat").glob("*/match_*.json"))
    dst = tmp_settings.raw_dir / "fotmob" / src.parent.name / "match_999.json"
    dst.parent.mkdir(parents=True)
    data = json.loads(src.read_text())
    data["match_id"] = "999"
    for side in ("h", "a"):
        for s in data["shots"][side]:
            s["id"] = f"fm{s['id']}"
    dst.write_text(json.dumps(data))
    assert run_transform(tmp_settings).table_rows["shots"] == before


# --- Wrong/stale page protection (the "goal mismatch" failure seen on GitHub Actions) -----------

# A pairing's home and away fixtures share ONE page address, so FotMob may answer with the sibling
# fixture or a stale pre-match snapshot. These are the three shapes that were seen in the wild.
PRE_MATCH = {"general": {"matchId": "111"}, "content": {"shotmap": {"shots": []}}}
SIBLING = {**MATCH_PROPS, "general": {"matchId": "999"}}  # right pair, wrong match
GOOD = {**MATCH_PROPS, "general": {"matchId": "111"}}
FIXTURE = {
    "id": "111",
    "datetime": "2026-08-22 11:30:00",
    "h": {"id": "9825", "title": "Arsenal"},
    "a": {"id": "8456", "title": "Manchester City"},
    "goals": {"h": 1, "a": 0},
    "page_url": "/matches/arsenal-vs-man-city/abc#111",
}


def _client() -> PoliteHttpClient:
    return PoliteHttpClient(IngestConfig(min_delay_seconds=0.0, max_retries=1, timeout_seconds=5.0))


def _good_env() -> dict:  # type: ignore[type-arg]
    return match_to_envelope(GOOD, match_id="111", season=2026, league="EPL", meta=FIXTURE)


def test_envelope_problem_flags_missing_and_inconsistent_data() -> None:
    assert envelope_problem(_good_env()) is None
    empty = {**_good_env(), "shots": {"h": [], "a": []}}
    assert "no shots" in str(envelope_problem(empty))
    wrong_score = _good_env()
    wrong_score["meta"] = {**FIXTURE, "goals": {"h": 0, "a": 3}}  # another match's scoreline
    assert "score is 0-3" in str(envelope_problem(wrong_score))
    swapped = _good_env()
    swapped["meta"] = {**FIXTURE, "goals": {"h": 0, "a": 1}}  # same total, goal on the wrong team
    assert envelope_problem(swapped) is not None
    own_goal = _good_env()  # the only goal is an own goal credited to the other side: allowed
    own_goal["shots"]["h"][0]["result"] = "OwnGoal"
    assert envelope_problem(own_goal) is None


@respx.mock
def test_fetch_match_recovers_with_cache_busting_url() -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        # plain URL -> stale pre-match snapshot; ?matchId= -> sibling; ...&_=ts -> the real page
        if "_" in request.url.params:
            return httpx.Response(200, text=_page(GOOD))
        return httpx.Response(200, text=_page(SIBLING if request.url.params else PRE_MATCH))

    route = respx.get("https://www.fotmob.com/matches/arsenal-vs-man-city/abc").mock(
        side_effect=answer
    )
    http = _client()
    try:
        payload = FotMobExtractor(http).fetch_match(FIXTURE, season=2026)
    finally:
        http.close()
    assert route.call_count == 3
    assert envelope_problem(json.loads(payload.data)) is None


@respx.mock
def test_fetch_match_never_returns_unverified_data() -> None:
    respx.get("https://www.fotmob.com/matches/arsenal-vs-man-city/abc").mock(
        return_value=httpx.Response(200, text=_page(SIBLING))
    )
    http = _client()
    try:
        with pytest.raises(FotMobMismatchError, match="page is match 999"):
            FotMobExtractor(http).fetch_match(FIXTURE, season=2026)
    finally:
        http.close()


@respx.mock
def test_unresolved_match_is_skipped_not_fatal_and_cache_self_heals(
    tmp_settings: Settings,
) -> None:
    tmp_settings.ingest = IngestConfig(min_delay_seconds=0.0, max_retries=1, timeout_seconds=5.0)
    respx.get(url__startswith="https://www.fotmob.com/leagues/47").mock(
        return_value=httpx.Response(200, text=_page(LEAGUE_PROPS))
    )
    match_route = respx.get("https://www.fotmob.com/matches/arsenal-vs-man-city/abc").mock(
        return_value=httpx.Response(200, text=_page(SIBLING))
    )
    raw = tmp_settings.raw_dir / "fotmob" / "2026"
    raw.mkdir(parents=True)
    bad = raw / "match_111.json"
    bad.write_text(json.dumps({**_good_env(), "shots": {"h": [], "a": []}}))  # old bad cache file

    # The bad cached file is detected and dropped; FotMob still serves the wrong page -> unresolved
    first = extract_season(tmp_settings, 2026, sources=("fotmob",))
    assert first.unresolved == 1 and not bad.exists()
    assert _load_raw_frames(tmp_settings)["raw_understat_shots"].empty

    # Once FotMob serves the right page the match is fetched and stored
    match_route.mock(return_value=httpx.Response(200, text=_page(GOOD)))
    second = extract_season(tmp_settings, 2026, sources=("fotmob",))
    assert second.unresolved == 0 and bad.exists()
    assert len(_load_raw_frames(tmp_settings)["raw_understat_shots"]) == 3


def test_loader_excludes_invalid_fotmob_files(tmp_settings: Settings) -> None:
    raw = tmp_settings.raw_dir / "fotmob" / "2026"
    raw.mkdir(parents=True)
    (raw / "match_111.json").write_text(json.dumps(_good_env()))
    other = {**_good_env(), "match_id": "222", "shots": {"h": [], "a": []}}
    other["meta"] = {**FIXTURE, "id": "222", "h": {"id": "1", "title": "Chelsea"}}
    (raw / "match_222.json").write_text(json.dumps(other))
    frames = _load_raw_frames(tmp_settings)
    assert list(frames["raw_understat_matches"]["match_id"]) == ["111"]

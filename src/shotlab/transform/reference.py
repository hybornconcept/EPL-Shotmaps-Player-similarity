"""Cheap reference tables (clubs, FPL players with prices/points, fixtures with scores).

Built from two small raw files (FPL bootstrap-static and Understat league dates) so they can be
refreshed on their own with `shotlab bootstrap` before the heavier per-match extraction.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pandas as pd

from shotlab.extract.pipeline import pair_key
from shotlab.logging import get_logger
from shotlab.settings import Settings
from shotlab.transform.etl import write_parquet

log = get_logger(__name__)

_POS = {1: "GKP", 2: "DEF", 3: "MID", 4: "FWD"}


def _teams_frame(settings: Settings) -> pd.DataFrame:
    t = pd.read_csv(settings.teams_csv_path)
    return pd.DataFrame(
        {
            "team_id": t["team_key"].astype(str),
            "team_name": t["canonical_name"].astype(str),
            "initials": t["initials"].astype(str),
            "primary_color": t["primary_color"].astype(str),
            "secondary_color": t["secondary_color"].astype(str),
            "understat_name": t["understat_name"].astype(str),
            "fpl_short": t["fpl_short"].astype(str),
        }
    )


def _fpl_players(settings: Settings, teams: pd.DataFrame) -> pd.DataFrame:
    by_short = dict(zip(teams["fpl_short"], teams["team_id"], strict=False))
    rows: list[dict[str, Any]] = []
    for fpath in sorted((settings.raw_dir / "fpl_api").glob("*/bootstrap_static.json")):
        season = int(fpath.parent.name)
        boot = json.loads(fpath.read_text(encoding="utf-8"))
        fpl_teams = {int(t["id"]): t for t in boot.get("teams", [])}
        for el in boot.get("elements", []):
            club = fpl_teams.get(int(el.get("team", 0)), {})
            name = f"{el.get('first_name', '')} {el.get('second_name', '')}".strip()
            rows.append(
                {
                    "season": season,
                    "fpl_player_id": str(el["id"]),
                    "player_name": name or str(el.get("web_name", "")),
                    "web_name": str(el.get("web_name", "")),
                    "team_id": by_short.get(str(club.get("short_name", "")), ""),
                    "team_name": str(club.get("name", "Unknown")),
                    "position_group": _POS.get(int(el.get("element_type", 3)), "MID"),
                    "price_m": float(el.get("now_cost", 0)) / 10.0,
                    "total_points": int(el.get("total_points", 0) or 0),
                    "status": str(el.get("status", "")),
                }
            )
    return pd.DataFrame(rows)


def _fixtures(settings: Settings, teams: pd.DataFrame) -> pd.DataFrame:
    by_us = dict(zip(teams["understat_name"], teams["team_id"], strict=False))
    rows: list[dict[str, Any]] = []
    files = [
        *sorted((settings.raw_dir / "understat").glob("*/league_dates.json")),
        *sorted((settings.raw_dir / "fotmob").glob("*/league_dates.json")),
    ]
    seen: set[tuple[int, str, str]] = set()
    for fpath in files:
        data = json.loads(fpath.read_text(encoding="utf-8"))
        season = int(data["season"])
        for m in data.get("dates", []):
            key = (season, *pair_key(m))
            if key in seen:  # same fixture from Understat and FotMob: keep the first (Understat)
                continue
            seen.add(key)
            done = bool(m.get("isResult"))
            h, a = m.get("h", {}), m.get("a", {})
            goals, xg = m.get("goals", {}), m.get("xG", {})
            rows.append(
                {
                    "season": season,
                    "match_id": str(m["id"]),
                    "match_date": pd.Timestamp(str(m.get("datetime", ""))[:10]),
                    "home_team_id": by_us.get(str(h.get("title")), ""),
                    "away_team_id": by_us.get(str(a.get("title")), ""),
                    "home_team": str(h.get("title", "")),
                    "away_team": str(a.get("title", "")),
                    "home_goals": int(goals["h"]) if done and goals.get("h") is not None else None,
                    "away_goals": int(goals["a"]) if done and goals.get("a") is not None else None,
                    "home_xg": float(xg["h"]) if done and xg.get("h") is not None else None,
                    "away_xg": float(xg["a"]) if done and xg.get("a") is not None else None,
                    "is_finished": done,
                }
            )
    df = pd.DataFrame(rows)
    if not df.empty:
        df["home_goals"] = df["home_goals"].astype("Int64")
        df["away_goals"] = df["away_goals"].astype("Int64")
    return df


def build_reference_tables(settings: Settings) -> dict[str, int]:
    """Write teams, fpl_players and fixtures Parquet files; return row counts."""
    teams = _teams_frame(settings)
    out: dict[str, pd.DataFrame] = {
        "teams": teams,
        "fpl_players": _fpl_players(settings, teams),
        "fixtures": _fixtures(settings, teams),
    }
    sort = {
        "teams": ["team_id"],
        "fpl_players": ["season", "fpl_player_id"],
        "fixtures": ["season", "match_date", "match_id"],
    }
    counts: dict[str, int] = {}
    wdir: Path = settings.warehouse_dir
    for name, df in out.items():
        if df.empty and name != "teams":
            continue
        write_parquet(df, wdir / f"{name}.parquet", sort_by=sort[name])
        counts[name] = len(df)
    log.info("reference_tables_built", tables=counts)
    return counts

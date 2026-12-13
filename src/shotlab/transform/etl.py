"""Flat DuckDB/Parquet ETL transform runner and offline demo data seeder."""

from __future__ import annotations

import csv
import io
import json
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from shotlab.extract.fotmob import envelope_problem
from shotlab.extract.http import RawPayload
from shotlab.extract.pipeline import pair_key, save_raw_payload
from shotlab.logging import get_logger
from shotlab.settings import Settings, load_similarity_config, season_label
from shotlab.transform.features import compute_per90_features
from shotlab.transform.shots import compute_player_shooting_summary
from shotlab.transform.similarity import compute_similarity_and_scores

log = get_logger(__name__)

_FPL_POS_MAP = {1: "GKP", 2: "DEF", 3: "MID", 4: "FWD"}


@dataclass(frozen=True, slots=True)
class TransformSummary:
    table_rows: dict[str, int]


def write_parquet(df: pd.DataFrame, dst: Path, sort_by: list[str] | None = None) -> Path:
    """Write DataFrame atomically as ZSTD-compressed Parquet."""
    work = df.copy()
    if sort_by:
        keys = [k for k in sort_by if k in work.columns]
        if keys and not work.empty:
            work = work.sort_values(keys, kind="mergesort").reset_index(drop=True)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(".parquet.tmp")
    table = pa.Table.from_pandas(work, preserve_index=False)
    pq.write_table(table, tmp, compression="zstd", write_statistics=True)
    os.replace(tmp, dst)
    return dst


def _load_raw_frames(settings: Settings) -> dict[str, pd.DataFrame]:
    shot_rows: list[dict[str, Any]] = []
    match_rows: list[dict[str, Any]] = []
    roster_rows: list[dict[str, Any]] = []

    # Understat (cached history) first, then FotMob; FotMob duplicates of a match already stored
    # from Understat are skipped so xG is never double counted.
    match_files = [
        *sorted((settings.raw_dir / "understat").glob("*/match_*.json")),
        *sorted((settings.raw_dir / "fotmob").glob("*/match_*.json")),
    ]
    seen_pairs: set[tuple[int, str, str]] = set()
    excluded: list[str] = []
    if match_files:
        for fpath in match_files:
            data = json.loads(fpath.read_text(encoding="utf-8"))
            from_fotmob = fpath.parent.parent.name == "fotmob"
            # Guard: a FotMob file that is not the finished, score-consistent match never loads
            if from_fotmob and (problem := envelope_problem(data)):
                excluded.append(f"{data.get('match_id')}: {problem}")
                continue
            _h, _a = pair_key(data.get("meta", {}))
            pair = (int(data["season"]), _h, _a)
            if pair in seen_pairs and from_fotmob:
                continue
            seen_pairs.add(pair)
            fetched_at = datetime.fromtimestamp(fpath.stat().st_mtime, tz=UTC).isoformat()
            match_id = str(data["match_id"])
            season = int(data["season"])
            league = str(data.get("league", settings.league))
            meta = data.get("meta", {})
            shots_obj = data.get("shots", {})
            rosters_obj = data.get("rosters", {})

            all_shots = list(shots_obj.get("h", [])) + list(shots_obj.get("a", []))
            sample_shot = all_shots[0] if all_shots else {}
            h_team = str(meta.get("h", {}).get("title") or sample_shot.get("h_team") or "Home")
            a_team = str(meta.get("a", {}).get("title") or sample_shot.get("a_team") or "Away")
            m_date = str(meta.get("datetime") or sample_shot.get("date") or f"{season}-08-15")[:10]
            h_goals = int(meta.get("goals", {}).get("h", sample_shot.get("h_goals", 0)) or 0)
            a_goals = int(meta.get("goals", {}).get("a", sample_shot.get("a_goals", 0)) or 0)
            h_xg = float(meta.get("xG", {}).get("h", 0.0) or 0.0)
            a_xg = float(meta.get("xG", {}).get("a", 0.0) or 0.0)

            match_rows.append(
                {
                    "match_id": match_id,
                    "league": league,
                    "season": season,
                    "match_date": m_date,
                    "home_team": h_team,
                    "away_team": a_team,
                    "home_goals": h_goals,
                    "away_goals": a_goals,
                    "home_xg": h_xg
                    if h_xg > 0
                    else sum(float(s["xG"]) for s in shots_obj.get("h", [])),
                    "away_xg": a_xg
                    if a_xg > 0
                    else sum(float(s["xG"]) for s in shots_obj.get("a", [])),
                    "is_finished": bool(meta.get("isResult", True)),
                    "fetched_at": fetched_at,
                }
            )

            for side_key, side_shots in (
                ("h", shots_obj.get("h", [])),
                ("a", shots_obj.get("a", [])),
            ):
                for s in side_shots:
                    shot_rows.append(
                        {
                            "shot_id": str(s["id"]),
                            "league": league,
                            "season": int(s.get("season", season)),
                            "match_id": match_id,
                            "match_date": str(s.get("date", m_date))[:10],
                            "minute": int(s.get("minute", 0)),
                            "h_a": str(s.get("h_a", side_key)),
                            "h_team": str(s.get("h_team", h_team)),
                            "a_team": str(s.get("a_team", a_team)),
                            "player_id": str(s["player_id"]),
                            "player": str(s["player"]),
                            "player_assisted": s.get("player_assisted") or "",
                            "x_norm": float(s["X"]),
                            "y_norm": float(s["Y"]),
                            "xg": float(s["xG"]),
                            "result": str(s["result"]),
                            "situation": str(s.get("situation", "OpenPlay")),
                            "shot_type": str(s.get("shotType", "Other")),
                            "last_action": s.get("lastAction") or "",
                            "fetched_at": fetched_at,
                        }
                    )

            for side_key, team_name in (("h", h_team), ("a", a_team)):
                side_roster = rosters_obj.get(side_key, {})
                entries = side_roster.values() if isinstance(side_roster, dict) else side_roster
                for r in entries:
                    roster_rows.append(
                        {
                            "player_id": str(r["player_id"]),
                            "player": str(r["player"]),
                            "match_id": match_id,
                            "league": league,
                            "season": season,
                            "match_date": m_date,
                            "team_name": team_name,
                            "minutes": int(r.get("time", 0) or 0),
                            "position": r.get("position") or "",
                            "own_goals": int(r.get("own_goals", 0) or 0),
                            "fetched_at": fetched_at,
                        }
                    )

    if excluded:  # visible but not fatal: these matches are refetched by the next extract run
        log.warning("fotmob_matches_excluded", count=len(excluded), examples=excluded[:5])

    fpl_stat_rows: list[dict[str, Any]] = []
    fc_root = settings.raw_dir / "fpl_core"
    if fc_root.exists():
        for fpath in sorted(fc_root.glob("*/gw_*.csv")):
            season = int(fpath.parent.name)
            gw = int(fpath.stem.split("_")[-1])
            fetched_at = datetime.fromtimestamp(fpath.stat().st_mtime, tz=UTC).isoformat()
            df_csv = pd.read_csv(fpath)
            for row in df_csv.to_dict(orient="records"):
                pct_val = row.get("accurate_passes_pct", row.get("accurate_passes_percent", 0.0))
                fpl_stat_rows.append(
                    {
                        "fpl_player_id": str(row.get("player_id", row.get("element", ""))),
                        "match_id": str(row.get("match_id", "")),
                        "league": settings.league,
                        "season": season,
                        "gameweek": int(row.get("gameweek", gw)),
                        "minutes_played": int(row.get("minutes_played", 0) or 0),
                        "accurate_passes": float(row.get("accurate_passes", 0.0) or 0.0),
                        "accurate_passes_pct": float(pct_val or 0.0),
                        "final_third_passes": float(row.get("final_third_passes", 0.0) or 0.0),
                        "accurate_long_balls": float(row.get("accurate_long_balls", 0.0) or 0.0),
                        "chances_created": float(row.get("chances_created", 0.0) or 0.0),
                        "xa": float(row.get("xa", 0.0) or 0.0),
                        "successful_dribbles": float(row.get("successful_dribbles", 0.0) or 0.0),
                        "touches_opposition_box": float(
                            row.get("touches_opposition_box", 0.0) or 0.0
                        ),
                        "accurate_crosses": float(row.get("accurate_crosses", 0.0) or 0.0),
                        "xg": float(row.get("xg", 0.0) or 0.0),
                        "total_shots": float(row.get("total_shots", 0.0) or 0.0),
                        "shots_on_target": float(row.get("shots_on_target", 0.0) or 0.0),
                        "xgot": float(row.get("xgot", 0.0) or 0.0),
                        "tackles_won": float(row.get("tackles_won", 0.0) or 0.0),
                        "interceptions": float(row.get("interceptions", 0.0) or 0.0),
                        "blocks": float(row.get("blocks", 0.0) or 0.0),
                        "clearances": float(row.get("clearances", 0.0) or 0.0),
                        "recoveries": float(row.get("recoveries", 0.0) or 0.0),
                        "duels_won": float(row.get("duels_won", 0.0) or 0.0),
                        "fetched_at": fetched_at,
                    }
                )

    fpl_player_rows: list[dict[str, Any]] = []
    fa_root = settings.raw_dir / "fpl_api"
    if fa_root.exists():
        for fpath in sorted(fa_root.glob("*/bootstrap_static.json")):
            season = int(fpath.parent.name)
            fetched_at = datetime.fromtimestamp(fpath.stat().st_mtime, tz=UTC).isoformat()
            boot = json.loads(fpath.read_text(encoding="utf-8"))
            teams_by_id = {int(t["id"]): str(t["name"]) for t in boot.get("teams", [])}
            for el in boot.get("elements", []):
                first = el.get("first_name", "")
                second = el.get("second_name", "")
                full_name = f"{first} {second}".strip() or str(el.get("web_name", ""))
                fpl_player_rows.append(
                    {
                        "fpl_player_id": str(el["id"]),
                        "player_name": full_name,
                        "team_name": teams_by_id.get(int(el.get("team", 0)), "Unknown"),
                        "position_group": _FPL_POS_MAP.get(int(el.get("element_type", 3)), "MID"),
                        "season": season,
                        "fetched_at": fetched_at,
                    }
                )

    return {
        "raw_understat_shots": pd.DataFrame(shot_rows)
        if shot_rows
        else pd.DataFrame(
            columns=[
                "shot_id",
                "league",
                "season",
                "match_id",
                "match_date",
                "minute",
                "h_a",
                "h_team",
                "a_team",
                "player_id",
                "player",
                "player_assisted",
                "x_norm",
                "y_norm",
                "xg",
                "result",
                "situation",
                "shot_type",
                "last_action",
                "fetched_at",
            ]
        ),
        "raw_understat_matches": pd.DataFrame(match_rows)
        if match_rows
        else pd.DataFrame(
            columns=[
                "match_id",
                "league",
                "season",
                "match_date",
                "home_team",
                "away_team",
                "home_goals",
                "away_goals",
                "home_xg",
                "away_xg",
                "is_finished",
                "fetched_at",
            ]
        ),
        "raw_understat_rosters": pd.DataFrame(roster_rows)
        if roster_rows
        else pd.DataFrame(
            columns=[
                "player_id",
                "player",
                "match_id",
                "league",
                "season",
                "match_date",
                "team_name",
                "minutes",
                "position",
                "own_goals",
                "fetched_at",
            ]
        ),
        "raw_fpl_core_stats": pd.DataFrame(fpl_stat_rows)
        if fpl_stat_rows
        else pd.DataFrame(
            columns=[
                "fpl_player_id",
                "match_id",
                "league",
                "season",
                "gameweek",
                "minutes_played",
                "accurate_passes",
                "accurate_passes_pct",
                "final_third_passes",
                "accurate_long_balls",
                "chances_created",
                "xa",
                "successful_dribbles",
                "touches_opposition_box",
                "accurate_crosses",
                "xg",
                "total_shots",
                "shots_on_target",
                "xgot",
                "tackles_won",
                "interceptions",
                "blocks",
                "clearances",
                "recoveries",
                "duels_won",
                "fetched_at",
            ]
        ),
        "raw_fpl_players": pd.DataFrame(fpl_player_rows)
        if fpl_player_rows
        else pd.DataFrame(
            columns=[
                "fpl_player_id",
                "player_name",
                "team_name",
                "position_group",
                "season",
                "fetched_at",
            ]
        ),
    }


def _build_shooting_summary(shots: pd.DataFrame, player_matches: pd.DataFrame) -> pd.DataFrame:
    if shots.empty or player_matches.empty:
        return pd.DataFrame()

    mins_df = player_matches.groupby(["league", "season", "player_id", "team_id"], as_index=False)[
        "minutes"
    ].sum()
    mins_lookup = {
        (str(r.league), int(r.season), str(r.player_id), str(r.team_id)): int(r.minutes)
        for r in mins_df.itertuples(index=False)
    }

    rows: list[dict[str, Any]] = []
    group_cols = ["league", "season", "season_label", "player_id", "team_id"]
    for keys, grp in shots.loc[~shots["is_own_goal"].astype(bool)].groupby(group_cols, sort=True):
        league, _season, s_label, pid, tid = keys
        season_int = int(grp["season"].iloc[0])
        mins = mins_lookup.get((str(league), season_int, str(pid), str(tid)), 0)
        all_sum = compute_player_shooting_summary(grp, mins, exclude_penalties=False)
        np_sum = compute_player_shooting_summary(grp, mins, exclude_penalties=True)
        last_row = grp.iloc[-1]
        rows.append(
            {
                "league": str(league),
                "season": season_int,
                "season_label": str(s_label),
                "player_id": str(pid),
                "player_name": str(last_row["player_name"]),
                "team_id": str(tid),
                "team_name": str(last_row["team_name"]),
                "team_initials": str(last_row["team_initials"]),
                "team_color": str(last_row["team_color"]),
                "minutes": int(mins),
                "shots": all_sum.shots,
                "np_shots": np_sum.shots,
                "goals": all_sum.goals,
                "np_goals": np_sum.goals,
                "xg": round(all_sum.xg, 4),
                "npxg": round(np_sum.xg, 4),
                "xg_per_shot": round(all_sum.xg_per_shot, 4) if all_sum.xg_per_shot else None,
                "npxg_per_shot": round(np_sum.xg_per_shot, 4) if np_sum.xg_per_shot else None,
                "goals_per_90": round(all_sum.goals_per_90, 4) if all_sum.goals_per_90 else None,
                "np_goals_per_90": round(np_sum.goals_per_90, 4) if np_sum.goals_per_90 else None,
                "xg_per_90": round(all_sum.xg_per_90, 4) if all_sum.xg_per_90 else None,
                "npxg_per_90": round(np_sum.xg_per_90, 4) if np_sum.xg_per_90 else None,
                "avg_distance_yards": round(all_sum.avg_distance_yards, 2)
                if all_sum.avg_distance_yards is not None
                else None,
                "np_avg_distance_yards": round(np_sum.avg_distance_yards, 2)
                if np_sum.avg_distance_yards is not None
                else None,
                "right_foot_shots": all_sum.right_foot_shots,
                "left_foot_shots": all_sum.left_foot_shots,
                "head_shots": all_sum.head_shots,
                "other_shots": all_sum.other_shots,
                "np_right_foot_shots": np_sum.right_foot_shots,
                "np_left_foot_shots": np_sum.left_foot_shots,
                "np_head_shots": np_sum.head_shots,
                "np_other_shots": np_sum.other_shots,
            }
        )
    return pd.DataFrame(rows)


def run_transform(settings: Settings) -> TransformSummary:
    """Transform raw JSON/CSV data with DuckDB SQL and domain logic into Parquet."""
    sim_cfg = load_similarity_config(settings.root_dir)
    raw_frames = _load_raw_frames(settings)
    teams_df = pd.read_csv(settings.teams_csv_path)

    conn = duckdb.connect(database=":memory:")
    table_rows: dict[str, int] = {}
    try:
        conn.execute(f"SET memory_limit = '{settings.duckdb.memory_limit}'")
        conn.execute(f"SET threads = {int(settings.duckdb.threads)}")
        conn.execute("SET TimeZone = 'UTC'")

        # Register seed & raw DataFrames so DuckDB SQL files can query them directly
        conn.register("seed_teams", teams_df)
        for name, df in raw_frames.items():
            conn.register(name, df)

        # Execute numbered SQL transforms
        # (teams -> matches -> seasons -> shots -> player_matches -> fpl_stats)
        sql_dfs: dict[str, pd.DataFrame] = {}
        for sql_path in sorted(settings.resolved_sql_dir.glob("*.sql")):
            conn.execute(sql_path.read_text(encoding="utf-8"))
            tbl_name = sql_path.stem.split("_", 1)[1]
            tdf = conn.execute(f"SELECT * FROM {tbl_name}").df()
            sql_dfs[tbl_name] = tdf
            sort_cols = {
                "teams": ["team_id"],
                "matches": ["season", "match_id"],
                "seasons": ["season"],
                "shots": ["season", "shot_id"],
                "player_matches": ["season", "match_id", "player_id"],
                "fpl_stats": ["season", "gameweek", "fpl_player_id"],
            }.get(tbl_name)
            write_parquet(tdf, settings.warehouse_dir / f"{tbl_name}.parquet", sort_by=sort_cols)
            table_rows[tbl_name] = len(tdf)

        # Aggregate player-season shooting stats using the same function as Streamlit
        shots_df = sql_dfs.get("shots", pd.DataFrame())
        pm_df = sql_dfs.get("player_matches", pd.DataFrame())
        shooting_df = _build_shooting_summary(shots_df, pm_df)
        write_parquet(
            shooting_df,
            settings.warehouse_dir / "player_shooting_summary.parquet",
            sort_by=["season", "player_id", "team_id"],
        )
        table_rows["player_shooting_summary"] = len(shooting_df)

        # Derive per-90 features, category scores, and top-K player similarity
        fpl_stats = sql_dfs.get("fpl_stats", pd.DataFrame())
        teams_tbl = sql_dfs.get("teams", pd.DataFrame())
        seasons_tbl = sql_dfs.get("seasons", pd.DataFrame())

        features_df = compute_per90_features(fpl_stats, min_minutes=1)
        if not features_df.empty and not teams_tbl.empty:
            team_meta = teams_tbl.set_index("team_id")[
                ["team_name", "initials", "primary_color"]
            ].to_dict("index")
            season_map = (
                dict(
                    zip(
                        seasons_tbl["season"].astype(int),
                        seasons_tbl["season_label"].astype(str),
                        strict=False,
                    )
                )
                if not seasons_tbl.empty
                else {}
            )
            features_df["season_label"] = (
                features_df["season"].astype(int).map(lambda s: season_map.get(s, season_label(s)))
            )
            features_df["team_name"] = features_df["team_id"].map(
                lambda t: team_meta.get(t, {}).get("team_name", t)
            )
            features_df["team_initials"] = features_df["team_id"].map(
                lambda t: team_meta.get(t, {}).get("initials", str(t)[:3].upper())
            )
            features_df["team_color"] = features_df["team_id"].map(
                lambda t: team_meta.get(t, {}).get("primary_color", "#6C757D")
            )

        write_parquet(
            features_df,
            settings.warehouse_dir / "player_features.parquet",
            sort_by=["season", "player_id"],
        )
        table_rows["player_features"] = len(features_df)

        target_season = (
            int(features_df["season"].max()) if not features_df.empty else settings.current_season
        )
        season_feats = (
            features_df.loc[features_df["season"] == target_season].copy()
            if not features_df.empty
            else pd.DataFrame()
        )
        scores_df, sim_df = compute_similarity_and_scores(season_feats, sim_cfg)
        write_parquet(
            scores_df,
            settings.warehouse_dir / "player_scores.parquet",
            sort_by=["season", "player_id"],
        )
        write_parquet(
            sim_df,
            settings.warehouse_dir / "player_similarity.parquet",
            sort_by=["season", "player_a_id", "rank"],
        )
        table_rows["player_scores"] = len(scores_df)
        table_rows["player_similarity"] = len(sim_df)

        from shotlab.transform.reference import build_reference_tables

        for name, n in build_reference_tables(settings).items():
            if name != "teams":
                table_rows[name] = n

        log.info("transform_complete", table_rows=table_rows)
        return TransformSummary(table_rows=table_rows)
    finally:
        conn.close()


def seed_demo_raw(settings: Settings) -> None:
    """Populate deterministic offline demo raw payloads for 2022/23 and current season."""
    rng = np.random.default_rng(42)
    fixed_ts = datetime(2026, 12, 12, 6, 0, 0, tzinfo=UTC)

    players = [
        ("8260", "355", "Erling Haaland", "Manchester City", "FWD", 2022),
        ("8260", "355", "Erling Haaland", "Manchester City", "FWD", 2026),
        ("7322", "17", "Bukayo Saka", "Arsenal", "MID", 2026),
        ("1250", "328", "Mohamed Salah", "Liverpool", "MID", 2026),
        ("8497", "182", "Cole Palmer", "Chelsea", "MID", 2026),
        ("5553", "18", "Declan Rice", "Arsenal", "MID", 2026),
        ("6888", "3", "William Saliba", "Arsenal", "DEF", 2026),
        ("833", "311", "Virgil van Dijk", "Liverpool", "DEF", 2026),
        ("2496", "348", "Rodri", "Manchester City", "MID", 2026),
        ("647", "401", "Alexander Isak", "Newcastle United", "FWD", 2026),
        ("614", "12", "Martin Odegaard", "Arsenal", "MID", 2026),
        ("5220", "499", "Son Heung-Min", "Tottenham", "FWD", 2026),
        ("6681", "45", "Ollie Watkins", "Aston Villa", "FWD", 2026),
        ("7768", "99", "Bruno Fernandes", "Manchester United", "MID", 2026),
        ("7829", "360", "Phil Foden", "Manchester City", "MID", 2026),
        ("8117", "318", "Trent Alexander-Arnold", "Liverpool", "DEF", 2026),
        ("9001", "110", "Jarrod Bowen", "West Ham", "MID", 2026),
        ("9002", "111", "Bryan Mbeumo", "Brentford", "MID", 2026),
        ("9003", "112", "Morgan Gibbs-White", "Nottingham Forest", "MID", 2026),
        ("9004", "113", "Josko Gvardiol", "Manchester City", "DEF", 2026),
        ("9005", "114", "Pedro Porro", "Tottenham", "DEF", 2026),
        ("9006", "115", "Matheus Cunha", "Wolverhampton Wanderers", "FWD", 2026),
    ]

    opponents = [
        "Arsenal",
        "Chelsea",
        "Liverpool",
        "Tottenham",
        "Newcastle United",
        "Aston Villa",
        "Brighton",
        "Everton",
    ]
    shot_id_counter = 100_000

    for season in (2022, settings.current_season):
        season_players = [p for p in players if p[5] == season]
        season_teams = sorted({p[3] for p in season_players})
        n_matches = 10 if season == 2022 else len(season_teams)
        for idx in range(n_matches):
            mid = f"{season}{idx + 1:02d}"
            m_date = f"{season}-09-{(idx % 20) + 1:02d}"
            h_team = "Manchester City" if season == 2022 else season_teams[idx]
            a_team = opponents[idx % len(opponents)]
            if a_team == h_team:
                a_team = "Fulham"

            h_shots: list[dict[str, Any]] = []
            a_shots: list[dict[str, Any]] = []
            h_roster: dict[str, dict[str, Any]] = {}
            a_roster: dict[str, dict[str, Any]] = {}

            home_shooters = [p for p in season_players if p[3] == h_team] or season_players[:2]
            away_shooters = [p for p in season_players if p[3] == a_team] or [season_players[-1]]

            for p in home_shooters:
                uid, _, pname, _, pos, _ = p
                h_roster[uid] = {
                    "player_id": uid,
                    "player": pname,
                    "time": "90",
                    "position": pos,
                    "own_goals": "0",
                }
                n_shots = 4 if uid == "8260" else 3
                for s_i in range(n_shots):
                    shot_id_counter += 1
                    is_pen = uid == "8260" and idx == 0 and s_i == 0
                    is_goal = s_i == 0 and idx % 2 == 0
                    xg = 0.76 if is_pen else float(np.round(rng.uniform(0.04, 0.42), 4))
                    x = 0.885 if is_pen else float(np.round(rng.uniform(0.78, 0.96), 4))
                    y = 0.50 if is_pen else float(np.round(rng.uniform(0.28, 0.72), 4))
                    h_shots.append(
                        {
                            "id": str(shot_id_counter),
                            "minute": str(10 + s_i * 17 + idx),
                            "result": "Goal"
                            if is_goal
                            else rng.choice(["SavedShot", "BlockedShot", "MissedShots"]),
                            "X": str(x),
                            "Y": str(y),
                            "xG": str(xg),
                            "player": pname,
                            "player_id": uid,
                            "h_a": "h",
                            "situation": "Penalty"
                            if is_pen
                            else str(
                                rng.choice(["OpenPlay", "OpenPlay", "FromCorner", "SetPiece"])
                            ),
                            "season": str(season),
                            "shotType": str(rng.choice(["LeftFoot", "RightFoot", "Head"])),
                            "match_id": mid,
                            "h_team": h_team,
                            "a_team": a_team,
                            "player_assisted": "Kevin De Bruyne"
                            if season == 2022
                            else "Bukayo Saka",
                            "lastAction": "Pass",
                            "date": f"{m_date} 15:00:00",
                        }
                    )

            for p in away_shooters:
                uid, _, pname, _, pos, _ = p
                a_roster[uid] = {
                    "player_id": uid,
                    "player": pname,
                    "time": "90",
                    "position": pos,
                    "own_goals": "0",
                }
                for s_i in range(6):
                    shot_id_counter += 1
                    is_goal = s_i == 0 and idx % 3 == 0
                    a_shots.append(
                        {
                            "id": str(shot_id_counter),
                            "minute": str(15 + s_i * 11),
                            "result": "Goal" if is_goal else "SavedShot",
                            "X": str(round(float(rng.uniform(0.75, 0.94)), 4)),
                            "Y": str(round(float(rng.uniform(0.30, 0.70)), 4)),
                            "xG": str(round(float(rng.uniform(0.03, 0.25)), 4)),
                            "player": pname,
                            "player_id": uid,
                            "h_a": "a",
                            "situation": "OpenPlay",
                            "season": str(season),
                            "shotType": "RightFoot",
                            "match_id": mid,
                            "h_team": h_team,
                            "a_team": a_team,
                            "player_assisted": "",
                            "lastAction": "Pass",
                            "date": f"{m_date} 15:00:00",
                        }
                    )

            envelope = {
                "match_id": mid,
                "season": season,
                "league": settings.league,
                "meta": {
                    "id": mid,
                    "isResult": True,
                    "datetime": f"{m_date} 15:00:00",
                    "h": {"title": h_team},
                    "a": {"title": a_team},
                    "goals": {
                        "h": sum(1 for s in h_shots if s["result"] == "Goal"),
                        "a": sum(1 for s in a_shots if s["result"] == "Goal"),
                    },
                },
                "shots": {"h": h_shots, "a": a_shots},
                "rosters": {"h": h_roster, "a": a_roster},
            }
            save_raw_payload(
                settings.raw_dir,
                RawPayload(
                    source="understat",
                    url=f"demo://understat/match/{mid}",
                    season=season,
                    entity_id=f"match_{mid}",
                    content_type="json",
                    data=json.dumps(envelope).encode(),
                    fetched_at=fixed_ts,
                ),
                full_refresh=True,
            )

    cur_players = [p for p in players if p[5] == settings.current_season]
    team_names = sorted({p[3] for p in cur_players})
    team_id_map = {t: i + 1 for i, t in enumerate(team_names)}
    pos_rev = {"GKP": 1, "DEF": 2, "MID": 3, "FWD": 4}
    bootstrap = {
        "teams": [{"id": tid, "name": tname} for tname, tid in team_id_map.items()],
        "elements": [
            {
                "id": int(fid),
                "first_name": pname.split(" ")[0],
                "second_name": " ".join(pname.split(" ")[1:]) or pname,
                "web_name": pname.split(" ")[-1],
                "team": team_id_map[tname],
                "element_type": pos_rev[pos],
            }
            for _, fid, pname, tname, pos, _ in cur_players
        ],
    }
    save_raw_payload(
        settings.raw_dir,
        RawPayload(
            source="fpl_api",
            url="demo://fpl/bootstrap-static",
            season=settings.current_season,
            entity_id="bootstrap_static",
            content_type="json",
            data=json.dumps(bootstrap).encode(),
            fetched_at=fixed_ts,
        ),
        full_refresh=True,
    )

    profiles: dict[str, tuple[float, float, float, float]] = {
        "MID_WINGER": (38.0, 2.8, 0.55, 0.8),
        "MID_DM": (65.0, 1.1, 0.12, 2.8),
        "DEF": (58.0, 0.4, 0.06, 3.2),
        "FWD": (18.0, 1.3, 0.65, 0.6),
    }
    for gw in range(1, 11):
        buf = io.StringIO()
        writer = csv.DictWriter(
            buf,
            fieldnames=[
                "player_id",
                "match_id",
                "gameweek",
                "minutes_played",
                "accurate_passes",
                "accurate_passes_pct",
                "final_third_passes",
                "accurate_long_balls",
                "chances_created",
                "xa",
                "successful_dribbles",
                "touches_opposition_box",
                "accurate_crosses",
                "xg",
                "total_shots",
                "shots_on_target",
                "xgot",
                "tackles_won",
                "interceptions",
                "blocks",
                "clearances",
                "recoveries",
                "duels_won",
            ],
        )
        writer.writeheader()
        for _, fid, pname, _, pos, _ in cur_players:
            if pname in {"Declan Rice", "Rodri"}:
                p_base, c_base, s_base, d_base = profiles["MID_DM"]
            elif pos == "MID":
                p_base, c_base, s_base, d_base = profiles["MID_WINGER"]
            elif pos == "DEF":
                p_base, c_base, s_base, d_base = profiles["DEF"]
            else:
                p_base, c_base, s_base, d_base = profiles["FWD"]

            mins = 90 if int(fid) % 7 != 0 or gw <= 8 else 45
            writer.writerow(
                {
                    "player_id": fid,
                    "match_id": f"{settings.current_season}{gw:02d}",
                    "gameweek": gw,
                    "minutes_played": mins,
                    "accurate_passes": round(p_base + float(rng.uniform(-4, 4)), 1),
                    "accurate_passes_pct": round(82.0 + float(rng.uniform(-4, 8)), 1),
                    "final_third_passes": round(p_base * 0.25 + float(rng.uniform(0, 3)), 1),
                    "accurate_long_balls": round(p_base * 0.08 + float(rng.uniform(0, 2)), 1),
                    "chances_created": round(c_base + float(rng.uniform(0, 1.5)), 1),
                    "xa": round(c_base * 0.14 + float(rng.uniform(0, 0.2)), 3),
                    "successful_dribbles": round(c_base * 0.8 + float(rng.uniform(0, 1.5)), 1),
                    "touches_opposition_box": round(s_base * 8.0 + float(rng.uniform(0, 3)), 1),
                    "accurate_crosses": round(c_base * 0.5 + float(rng.uniform(0, 1.2)), 1),
                    "xg": round(s_base * 0.7 + float(rng.uniform(0, 0.35)), 3),
                    "total_shots": round(s_base * 4.5 + float(rng.uniform(0, 2)), 1),
                    "shots_on_target": round(s_base * 2.0 + float(rng.uniform(0, 1)), 1),
                    "xgot": round(s_base * 0.75 + float(rng.uniform(0, 0.3)), 3),
                    "tackles_won": round(d_base * 0.7 + float(rng.uniform(0, 1.5)), 1),
                    "interceptions": round(d_base * 0.5 + float(rng.uniform(0, 1.0)), 1),
                    "blocks": round(d_base * 0.3 + float(rng.uniform(0, 0.8)), 1),
                    "clearances": round(d_base * 0.9 + float(rng.uniform(0, 1.5)), 1),
                    "recoveries": round(d_base * 1.4 + float(rng.uniform(0, 2.0)), 1),
                    "duels_won": round(d_base * 1.6 + float(rng.uniform(0, 2.5)), 1),
                }
            )
        save_raw_payload(
            settings.raw_dir,
            RawPayload(
                source="fpl_core",
                url=f"demo://fpl_core/gw_{gw:02d}.csv",
                season=settings.current_season,
                entity_id=f"gw_{gw:02d}",
                content_type="csv",
                data=buf.getvalue().encode(),
                fetched_at=fixed_ts,
            ),
            full_refresh=True,
        )
    log.info("demo_raw_seeded", seasons=[2022, settings.current_season], players=len(cur_players))

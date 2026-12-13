"""Typer CLI for the shotlab ETL pipeline and Streamlit app."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated

import typer

from shotlab.extract import backfill_seasons, default_sources, extract_season
from shotlab.extract.essentials import fetch_team_logos
from shotlab.load import (
    bq_table_has_rows,
    get_bq_client,
    publish_to_bigquery,
    record_etl_run,
    run_quality_checks,
)
from shotlab.logging import configure_logging
from shotlab.settings import describe_settings, get_settings
from shotlab.transform import run_transform, seed_demo_raw
from shotlab.transform.reference import build_reference_tables

app = typer.Typer(
    name="shotlab",
    help="Premier League shot map and player similarity ETL pipeline & Streamlit app.",
    no_args_is_help=True,
)


def _init_logging() -> None:
    settings = get_settings()
    configure_logging(log_format=settings.log_format)


@app.command()
def essentials(
    force: bool = typer.Option(False, "--force", help="Re-download badges already cached."),
    if_missing: bool = typer.Option(
        False, "--if-missing", help="Skip when BigQuery already has the club badges (CI default)."
    ),
    publish: bool = typer.Option(
        False, "--publish", help="Publish teams + team_logos to BigQuery."
    ),
) -> None:
    """Run-once data: clubs (names, colours) and club badges. Regular runs never touch these."""
    _init_logging()
    settings = get_settings()
    if if_missing and publish:
        client = get_bq_client(settings)
        if bq_table_has_rows(client, settings.bq_dataset, "team_logos", min_rows=20):
            typer.echo("Essentials already in BigQuery; skipping (use --force to refresh).")
            return
    fetch_team_logos(settings, force=force)  # needs the FPL club list, fetched on demand
    counts = build_reference_tables(settings)  # writes teams.parquet from config/teams.csv
    typer.echo(f"Essentials built: {counts.get('teams', 0)} clubs")
    if publish:
        pub = publish_to_bigquery(settings, tables=("teams", "team_logos"))
        typer.echo(f"Published to {pub.dataset}: {pub.table_rows}")


@app.command()
def bootstrap(
    season: int | None = typer.Option(None, "--season", "-s", help="Season start year."),
    publish: bool = typer.Option(
        False, "--publish", help="Publish the reference tables to BigQuery."
    ),
) -> None:
    """Stage 1 (cheap, 2 requests): clubs, FPL players (names, price, points), fixtures + scores."""
    _init_logging()
    settings = get_settings()
    target = season if season is not None else settings.current_season
    league_src = "fotmob_league" if settings.shot_source == "fotmob" else "understat_league"
    summary = extract_season(settings, target, sources=("fpl_api", league_src))
    counts = build_reference_tables(settings)
    typer.echo(f"Bootstrap {target}: requests_saved={summary.fetched} tables={counts}")
    if publish:
        pub = publish_to_bigquery(settings, tables=tuple(counts))
        typer.echo(f"Published to {pub.dataset}: {pub.table_rows}")


@app.command()
def config() -> None:
    """Show every setting, its env var name, current value, and where the value comes from."""
    settings = get_settings()
    rows = describe_settings(settings)
    width = max(len(r[0]) for r in rows)
    for name, value, src in rows:
        typer.echo(f"{name:<{width}}  {value}  [{src}]")
    typer.echo("")
    typer.echo("Files: config/settings.yaml, config/similarity.yaml, config/teams.csv, .env")
    typer.echo("External: GOOGLE_APPLICATION_CREDENTIALS (optional ADC), GITHUB secrets/vars")


@app.command()
def probe(
    season: int | None = typer.Option(None, "--season", "-s", help="Season start year."),
) -> None:
    """Check that the free shot source (FotMob) is reachable from this machine / CI runner."""
    from shotlab.extract import (
        FotMobBlockedError,
        FotMobExtractor,
        FotMobMismatchError,
        PoliteHttpClient,
    )

    _init_logging()
    settings = get_settings()
    target = season if season is not None else settings.current_season
    http = PoliteHttpClient(settings.ingest)
    try:
        fm = FotMobExtractor(http, league=settings.league, base_url=settings.fotmob_base_url)
        dates = json.loads(fm.fetch_league_dates(target).data)["dates"]
        done = [m for m in dates if m.get("isResult")]
        typer.echo(f"fixtures={len(dates)} finished={len(done)}")
        if not done:
            typer.echo("No finished matches yet; nothing to test shots against.")
            return
        # Oldest + newest finished match: the oldest shares its page address with a fixture that is
        # still to be played, which is exactly where FotMob serves stale or sibling pages.
        unverified = 0
        for sample in {m["id"]: m for m in (done[0], done[-1])}.values():
            who = f"{sample['h']['title']} v {sample['a']['title']}"
            try:
                env = json.loads(fm.fetch_match(sample, season=target).data)
            except FotMobMismatchError as exc:
                unverified += 1
                typer.echo(f"match {who}: NOT VERIFIED - {exc}", err=True)
                continue
            n_h, n_a = len(env["shots"]["h"]), len(env["shots"]["a"])
            xg = sum(float(s["xG"]) for s in env["shots"]["h"] + env["shots"]["a"])
            # Minutes per team should add up to ~990 (11 players x 90); far off = lineups changed
            mins = [sum(int(p["time"]) for p in env["rosters"][k].values()) for k in ("h", "a")]
            typer.echo(
                f"match {who}: verified, shots={n_h}+{n_a} xG_total={xg:.2f} "
                f"minutes={mins[0]}/{mins[1]} (expect ~990 each)"
            )
            if not all(900 <= m <= 1200 for m in mins):
                typer.echo("WARNING: roster minutes look wrong; per-90 would be off.", err=True)
        if unverified:
            raise typer.Exit(code=2)
    except FotMobBlockedError as exc:
        typer.echo(f"FotMob blocked or changed: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    finally:
        http.close()


@app.command()
def extract(
    season: int | None = typer.Option(
        None, "--season", "-s", help="Season start year (e.g. 2026 for 2026/27)."
    ),
    source: Annotated[
        list[str] | None,
        typer.Option(
            "--source",
            help="Sources: fotmob, fotmob_league, understat, understat_league, fpl_core, fpl_api.",
        ),
    ] = None,
    since: str | None = typer.Option(
        None, "--since", help="Only fetch matches on or after YYYY-MM-DD."
    ),
    full_refresh: bool = typer.Option(
        False, "--full-refresh", help="Re-fetch payloads already on disk."
    ),
) -> None:
    """Extract raw payloads from upstream sources into data/raw/."""
    _init_logging()
    settings = get_settings()
    target_season = season if season is not None else settings.current_season
    sources = tuple(source) if source else default_sources(settings)
    since_date = date.fromisoformat(since) if since else None

    summary = extract_season(
        settings, target_season, sources=sources, since=since_date, full_refresh=full_refresh
    )
    typer.echo(
        f"Extract complete for {summary.season}: "
        f"fetched={summary.fetched}, skipped={summary.skipped}"
    )


@app.command()
def backfill(
    start_season: int | None = typer.Option(
        None, "--start-season", help="First season start year (default from settings)."
    ),
    end_season: int | None = typer.Option(
        None, "--end-season", help="Last season start year (default current season)."
    ),
    full_refresh: bool = typer.Option(
        False, "--full-refresh", help="Re-fetch payloads already on disk."
    ),
) -> None:
    """Resumably extract multiple seasons from 2022/23 onward."""
    _init_logging()
    settings = get_settings()
    summaries = backfill_seasons(
        settings, start_season=start_season, end_season=end_season, full_refresh=full_refresh
    )
    for s in summaries:
        typer.echo(f"Season {s.season}: fetched={s.fetched}, skipped={s.skipped}")


@app.command()
def transform() -> None:
    """Transform raw files with DuckDB SQL and analytics logic into Parquet."""
    _init_logging()
    settings = get_settings()
    summary = run_transform(settings)
    typer.echo(f"Transform complete: {summary.table_rows}")


@app.command()
def check(
    season: int | None = typer.Option(None, "--season", "-s", help="Season for run log."),
) -> None:
    """Run data quality checks against data/warehouse/*.parquet."""
    _init_logging()
    settings = get_settings()
    target_season = season if season is not None else settings.current_season
    started = datetime.now(UTC)
    report = run_quality_checks(settings)

    for res in report.results:
        icon = "PASS" if res.passed else ("FAIL" if res.severity == "error" else "WARN")
        typer.echo(f"[{icon}] ({res.severity}) {res.check_name}: {res.detail}")

    import pandas as pd

    shots_p = settings.warehouse_dir / "shots.parquet"
    fpl_p = settings.warehouse_dir / "fpl_stats.parquet"
    shots_rows = len(pd.read_parquet(shots_p)) if shots_p.exists() else 0
    fpl_rows = len(pd.read_parquet(fpl_p)) if fpl_p.exists() else 0

    status = "success" if report.passed else "failed"
    record_etl_run(
        settings=settings,
        season=target_season,
        status=status,
        shots_rows=shots_rows,
        fpl_rows=fpl_rows,
        duration_seconds=(datetime.now(UTC) - started).total_seconds(),
        started_at=started,
        report=report,
    )
    if not report.passed:
        typer.echo(f"Quality checks failed with {report.error_failures} error(s).", err=True)
        raise typer.Exit(code=1)


@app.command()
def run(
    season: int | None = typer.Option(
        None, "--season", "-s", help="Season start year (default current)."
    ),
    full_refresh: bool = typer.Option(False, "--full-refresh", help="Re-fetch raw payloads."),
    publish: bool = typer.Option(
        False,
        "--publish",
        help="Publish to BigQuery after checks pass (needs SHOTLAB_GCP_PROJECT).",
    ),
) -> None:
    """Run the full ETL pipeline: extract -> transform -> check [-> publish to BigQuery]."""
    _init_logging()
    settings = get_settings()
    target_season = season if season is not None else settings.current_season
    started = datetime.now(UTC)
    t0 = time.perf_counter()

    ex_summary = extract_season(settings, target_season, full_refresh=full_refresh)
    tr_summary = run_transform(settings)
    dq_report = run_quality_checks(settings)
    elapsed = time.perf_counter() - t0
    status = "success" if dq_report.passed else "failed"

    run_id = record_etl_run(
        settings=settings,
        season=target_season,
        status=status,
        shots_rows=tr_summary.table_rows.get("shots", 0),
        fpl_rows=tr_summary.table_rows.get("fpl_stats", 0),
        duration_seconds=elapsed,
        started_at=started,
        report=dq_report,
    )
    typer.echo(
        f"ETL run {run_id} ({status}) in {elapsed:.1f}s | "
        f"fetched={ex_summary.fetched} | shots={tr_summary.table_rows.get('shots', 0)}"
    )
    if not dq_report.passed:
        for result in dq_report.results:
            if not result.passed and result.severity == "error":
                typer.echo(
                    f"[FAIL] ({result.severity}) {result.check_name}: {result.detail}",
                    err=True,
                )
        raise typer.Exit(code=1)
    if publish:
        pub = publish_to_bigquery(settings, run_id=run_id)
        typer.echo(f"Published to {pub.dataset}: {pub.table_rows}")


@app.command()
def publish(
    run_id: str | None = typer.Option(None, "--run-id", help="Run to publish (default latest)."),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Validate schemas and row counts locally; no BigQuery calls."
    ),
    tables: str | None = typer.Option(
        None,
        "--tables",
        help="Comma-separated tables only (skips the run gate), e.g. teams,fixtures.",
    ),
) -> None:
    """Publish data/warehouse/*.parquet to BigQuery (season-partition replace)."""
    _init_logging()
    settings = get_settings()
    only = tuple(t.strip() for t in tables.split(",")) if tables else None
    summary = publish_to_bigquery(settings, run_id=run_id, dry_run=dry_run, tables=only)
    label = "Dry run OK" if dry_run else "Published"
    typer.echo(
        f"{label}: {summary.dataset} | partitions={summary.partitions_loaded} | "
        f"{summary.table_rows}"
    )


@app.command()
def demo(
    launch: bool = typer.Option(False, "--launch", help="Launch Streamlit after ETL demo."),
) -> None:
    """Seed offline sample data, run ETL transform + checks, and optionally open Streamlit."""
    _init_logging()
    settings = get_settings()
    started = datetime.now(UTC)
    t0 = time.perf_counter()

    seed_demo_raw(settings)
    tr_summary = run_transform(settings)
    dq_report = run_quality_checks(settings)
    elapsed = time.perf_counter() - t0
    status = "success" if dq_report.passed else "failed"

    run_id = record_etl_run(
        settings=settings,
        season=settings.current_season,
        status=status,
        shots_rows=tr_summary.table_rows.get("shots", 0),
        fpl_rows=tr_summary.table_rows.get("fpl_stats", 0),
        duration_seconds=elapsed,
        started_at=started,
        report=dq_report,
    )
    typer.echo(
        f"Demo ETL {run_id} ({status}) in {elapsed:.2f}s | "
        f"shots={tr_summary.table_rows.get('shots', 0)} | "
        f"similarity_rows={tr_summary.table_rows.get('player_similarity', 0)}"
    )
    if not dq_report.passed:
        raise typer.Exit(code=1)
    if launch:
        _launch_streamlit(settings.root_dir)


@app.command(name="app")
def launch_app() -> None:
    """Launch the Streamlit web application."""
    settings = get_settings()
    _launch_streamlit(settings.root_dir)


def _launch_streamlit(root_dir: Path) -> None:
    app_path = root_dir / "app" / "streamlit_app.py"
    if not app_path.exists():
        typer.echo(f"Streamlit app entrypoint not found: {app_path}", err=True)
        raise typer.Exit(code=1)
    cmd = [sys.executable, "-m", "streamlit", "run", str(app_path)]
    raise SystemExit(subprocess.call(cmd, cwd=str(root_dir)))


if __name__ == "__main__":
    app()

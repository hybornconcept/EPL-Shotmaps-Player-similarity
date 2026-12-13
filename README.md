# shotlab

Premier League shot map and player similarity ETL pipeline and Streamlit app.

## Quickstart

```bash
uv sync --locked --group dev
uv run shotlab demo --launch
```

Run the live ETL pipeline locally and open the app separately:

```bash
uv run shotlab run
uv run shotlab app
```

## ETL Pipeline & App

1. **Extract (`shotlab extract` / `shotlab backfill`)**: Fetches FotMob match shots, xG & minutes (free; Understat is offline since Nov 2026 and kept only as a legacy source), FPL-Core-Insights per-match player stats, and Official FPL API player master into `data/raw/`.
2. **Transform (`shotlab transform`)**: An in-memory DuckDB session executes `sql/*.sql` and `src/shotlab/transform/` analytics to write ZSTD Parquet tables into `data/warehouse/`.
3. **Load & Check (`shotlab check`)**: Validates data quality assertions and serves the Parquet tables to Streamlit via `DuckDBRepository`.
4. **Streamlit (`shotlab app`)**: Three pages (`app/streamlit_app.py`):
   - **Shot map**: Half-pitch shot map sized by xG with average shot distance, foot/head splits, per-90 rates, and PNG export.
   - **Player similarity**: Winsorized z-score percentile scores (Passing, Defending, Creation, Shooting) and full-vector cosine similarity with CSV and PNG exports.
   - **Glossary**: project abbreviations, with pipeline run history, row counts, and data quality checks.

## CLI Commands

- `uv run shotlab demo [--launch]` — Seed offline sample data, run ETL + checks, and optionally launch Streamlit.
- `uv run shotlab probe` — Check that FotMob is reachable and shots/xG parse (also the *Probe shot source* workflow).
- `uv run shotlab extract [--season YYYY]` — Extract raw payloads from upstream sources.
- `uv run shotlab backfill [--start-season 2022]` — Resumably extract seasons from 2022/23 onward.
- `uv run shotlab transform` — Transform `data/raw/` into `data/warehouse/*.parquet`.
- `uv run shotlab check` — Run data quality checks.
- `uv run shotlab run` — Full ETL (`extract` -> `transform` -> `check`).
- `uv run shotlab app` — Launch Streamlit app.

## Cloud deployment (BigQuery + GitHub Actions + Streamlit)

- **Schedule**: `.github/workflows/etl.yml` runs `shotlab run --publish` at 05:00 UTC on odd days of
  the month (about every 2 days) and on demand (Actions -> Run workflow; tick *backfill* the first time).
- **Publish**: `shotlab publish` replaces only the `season` partitions it has locally (WRITE_TRUNCATE
  on `table$season`), replaces `teams`, and appends the run's `etl_runs`/`dq_results` rows.
  Failed quality checks block publishing. `shotlab publish --dry-run` validates without credentials.
- **App**: set `SHOTLAB_BACKEND=bigquery`, `SHOTLAB_GCP_PROJECT`, `SHOTLAB_BQ_DATASET`, and provide a
  read-only service account via Streamlit secrets (`[gcp_service_account]`) or ADC.

| Name | Where | Value |
| --- | --- | --- |
| `GCP_SA_KEY` | GitHub secret | Publisher service-account JSON (BigQuery Data Editor + Job User) |
| `GCP_PROJECT` | GitHub variable | GCP project ID |
| `BQ_DATASET`, `BQ_LOCATION` | GitHub variables (optional) | default `shotlab`, `US` |

## What runs when (essentials once, everything else regularly)

| Stage | Command | How often | What |
| --- | --- | --- | --- |
| Essentials | `shotlab essentials --if-missing --publish` | **Once** (skips itself when BigQuery already has the badges; tick *refresh_essentials* to redo) | Clubs, colours, club badges -> `teams`, `team_logos` |
| Reference | `shotlab bootstrap --publish` | Every run | FPL players + current club (picks up January moves), fixtures |
| Shots + stats | `shotlab run --publish` | Every run, incremental | FotMob shots/xG/minutes, FPL-Core stats, features, similarity |

Club badges are the clubs' trademarks (source: the Premier League badge CDN via the free FPL API);
use for non-commercial showcase only. If a badge is missing the app shows a coloured initials pill.
The Premier League and PITCH IQ logos from the reference images are intentionally not used.

## Staged pulls (save requests)

1. `uv run shotlab bootstrap --publish` - 2 requests: clubs, FPL players (names, price, points),
   fixtures with scores. Tables: `teams`, `fpl_players`, `fixtures`.
2. `uv run shotlab run --publish` - per-match shots and gameweek stats, only what is new.

All settings, source URLs and the credentials path live in `.env` (see `.env.example`);
`uv run shotlab config` prints each value and where it comes from.

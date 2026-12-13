# shotlab

**From match feeds to trusted football analytics.** shotlab is an end-to-end Premier League data
pipeline and Streamlit scouting app for shot maps, player profiles, and similarity analysis.

[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![DuckDB](https://img.shields.io/badge/Warehouse-DuckDB-FFF000?logo=duckdb&logoColor=black)](https://duckdb.org/)
[![Streamlit](https://img.shields.io/badge/App-Streamlit-FF4B4B?logo=streamlit&logoColor=white)](https://streamlit.io/)
[![ETL workflow](https://github.com/hybornconcept/EPL-Shotmaps-Player-similarity/actions/workflows/etl.yml/badge.svg)](https://github.com/hybornconcept/EPL-Shotmaps-Player-similarity/actions/workflows/etl.yml)

![shotlab data pipeline architecture](images/pipeline.png)

## At a glance

| Area | What shotlab provides |
| --- | --- |
| **Competition** | English Premier League (EPL), with season selection driven by configuration |
| **Sources** | FotMob match/shot data, FPL-Core-Insights player-match statistics, and the Official FPL API |
| **Storage** | Incremental raw-file cache plus typed Zstandard-compressed Parquet tables |
| **Analytics** | Shot summaries, per-90 player features, category scores, and cosine-similarity rankings |
| **Quality** | DuckDB-based validation checks, run history, and publish blocking on critical failures |
| **Serving** | Streamlit backed by local DuckDB/Parquet or optional Google BigQuery |
| **Pages** | Shot map, Player similarity, and a searchable Glossary |

The application is designed to work locally with a deterministic demo dataset; live ingestion and
cloud publishing are optional.

## Pipeline architecture

| Stage | What happens | Main implementation and outputs |
| --- | --- | --- |
| **Extract** | Fetches fixtures, shots, player-match stats, and player reference data. | `src/shotlab/extract/`; source payloads are cached under `data/raw/<source>/<season>/`. |
| **Cache** | Skips unchanged payloads and safely replaces changed files. | Content hashes, temporary files, and atomic replacement support resumable runs. |
| **Transform** | Deduplicates, types, joins, and derives analytical datasets. | Numbered DuckDB SQL in `sql/` plus Python transforms in `src/shotlab/transform/`. |
| **Validate** | Checks data bounds, uniqueness, score reconciliation, dates/minutes, and similarity ranges. | `src/shotlab/load/checks.py`; error-level failures stop publishing. |
| **Persist** | Writes the local warehouse as Parquet. | `data/warehouse/`; tables use Zstandard compression. |
| **Publish** | Optionally loads tables into BigQuery. | Season tables are range-partitioned and replaced by season partition; reference and run tables have dedicated handling. |
| **Serve** | Reads warehouse data into the Streamlit pages. | `app/data_access.py` selects DuckDB or BigQuery via `SHOTLAB_BACKEND`. |
| **Automate** | Runs quality checks and scheduled ingestion/publishing. | `.github/workflows/etl.yml`, scheduled for 05:00 UTC every other day, with manual backfill options. |

### Source handling

| Source | Data used | Notes |
| --- | --- | --- |
| [FotMob](https://www.fotmob.com/) | Fixtures, scores, shot events, xG, coordinates, and lineups/minutes. | Default shot source. Each match page is verified (right match, finished, shot goals equal the score) before it is cached; finished matches are fetched once. |
| [FPL-Core-Insights](https://github.com/olbauday/FPL-Core-Insights) | Per-match passing, creation, shooting, and defending statistics. | Supplies recent-season player features for the similarity model. |
| [Official FPL API](https://fantasy.premierleague.com/api/) | Player IDs, positions, clubs, and reference information. | Used to enrich current-season player records. |
| [Understat](https://understat.com/) | Legacy fixtures, shots, and roster data. | The adapter remains available for explicitly selected legacy pulls; Understat has been offline since November 2026. |

Raw source records are retained separately from transformed warehouse tables. The transform layer
normalizes source differences before the app or downstream analysis consumes the data.

## Warehouse data model

The table grain is explicit so analysts can select the right level of detail and avoid accidental
double counting.

| Table | Grain | Primary use |
| --- | --- | --- |
| `teams` | One row per club | Canonical club IDs, names, initials, and colours |
| `team_logos` | One row per club badge | Club-badge display in the app |
| `matches` | One row per match | Match dates, scores, xG, and completion state |
| `seasons` | One row per league-season | Season labels, date bounds, and current-season flag |
| `shots` | One row per shot | Shot location, xG, result, body part, situation, and teams |
| `player_matches` | One row per player per match | Player minutes, position, club, and own goals |
| `fpl_stats` | One row per player per match | Source statistics used to build per-90 features |
| `fixtures` | One row per FPL fixture | Fixture schedule and available scores |
| `fpl_players` | One row per FPL player per season | Player identity, position, and club mapping |
| `player_shooting_summary` | One row per player, club, and season | Goals, shots, xG, minutes, and shot-map summaries |
| `player_features` | One row per outfield player per season | Per-90 feature vector and player/club metadata |
| `player_scores` | One row per scored player | Passing, defending, creation, and shooting scores |
| `player_similarity` | One row per target-player/comparator pair | Similarity percentage, rank, category scores, and deltas |
| `etl_runs` | One row per pipeline run | Run status, timing, and processed row counts |
| `dq_results` | One row per check per run | Quality-check status, severity, and diagnostic detail |

The season tables are persisted locally as `data/warehouse/<table>.parquet`. Reference data and
run logs are also available to the app through the selected repository backend.

## Analytics

### Shot map

The Shot map page filters by team and player, displays shot outcomes on an `mplsoccer` pitch, and
supports export as PNG. Shot coordinates are normalized, then mapped to a 120 x 80 yard pitch.
Shot markers encode xG; the page also reports player shooting summaries such as goals, xG, and
average shot distance.

### Player similarity

The model compares outfield players using FPL-Core-Insights features. Goalkeepers are excluded
from the feature transform. Its calculation is:

1. Convert count statistics to per-90 rates: `season total / minutes played * 90`. Pass accuracy is
   aggregated as a minutes-weighted mean instead of a count rate.
2. Keep players above the selected minutes threshold and apply the chosen position scope.
3. Clip each feature to the configured population quantiles (1st and 99th percentiles by default),
   then standardize it to a z-score. Constant-valued features become zero.
4. Average each player's available feature z-scores within a metric group, rank that average as a
   population percentile, and scale it to 0-10.
5. Apply the feature-group weights to the standardized vectors and rank candidates by cosine
   similarity. Higher minutes and then player ID provide deterministic tie-breaks.

For group `g`, the similarity vector scales its feature values by the square root of the group
weight. The displayed similarity is:

```text
similarity_pct = 100 * clip(cosine_similarity(target_vector, candidate_vector), 0, 1)
```

The group scores are relative percentiles, not raw-stat totals. Changing group weights changes the
similarity ranking, not the four displayed category scores. The UI can compare within the target's
position group or across all selected positions. Category deltas are percentages unless the
target's score is below the configured near-zero threshold, in which case point differences are
shown. Negative deltas mean the target's category score is higher.

The linked [Player Similarity Models article](https://steveaq.github.io/Player-Similarity-Models/)
is a useful modeling reference, but it describes a different approach involving min-max scaling,
PCA/K-means, and Euclidean distance in a reduced space. shotlab's primary ranking uses weighted
cosine similarity on the full standardized feature vector; Euclidean rank is diagnostic only.

### Dashboard pages

| Page | What it answers |
| --- | --- |
| **Shot map** | Where and how did a player shoot? How did shot outcome, xG, and distance vary? |
| **Player similarity** | Which eligible players have the closest statistical profile to the selected target? |
| **Glossary** | What do the project abbreviations, source terms, and metric labels mean? |

The Player similarity page includes sortable and styled table modes, position filters, feature-group
weights, CSV export, and PNG export. The Glossary also retains pipeline run and data-quality
information.

## Quality and reliability

Critical checks run against the transformed warehouse before the pipeline publishes to BigQuery.

| Check | What it protects |
| --- | --- |
| `shots_bounds` | xG and normalized shot coordinates remain within valid bounds |
| `shot_id_unique` | A shot is not duplicated in the warehouse |
| `match_goal_reconciliation` | Shot goals and player own goals reconcile to finished-match scores |
| `temporal_and_minutes` | Match dates and player minutes remain within valid limits |
| `similarity_bounds` | Similarity percentages remain within 0-100 |

Each run and its check results are persisted in `etl_runs` and `dq_results`. Failed error-level
checks return a non-zero status and block publishing, rather than silently publishing invalid
analytics. Extraction is resumable; use `--full-refresh` when a source payload must be fetched
again.

## Quick start

Requirements: Python 3.12 and [uv](https://docs.astral.sh/uv/).

```powershell
uv sync --locked --group dev
$env:SHOTLAB_BACKEND = "duckdb"
uv run shotlab demo --launch
```

`demo` creates offline sample data, runs the transforms and checks, and `--launch` opens the
Streamlit app. Setting the backend explicitly keeps the demo local even if a personal `.env` file
selects BigQuery.

To start the app after the demo is built:

```powershell
$env:SHOTLAB_BACKEND = "duckdb"
uv run shotlab app
```

### Run the live pipeline

```powershell
# Check that the configured shot source is reachable
uv run shotlab probe

# Bootstrap club/player reference data
uv run shotlab bootstrap

# Process the configured season: extract -> transform -> quality checks
uv run shotlab run

# Optional historical extraction and cloud publish
uv run shotlab backfill --start-season 2022
uv run shotlab run --publish
```

`shotlab backfill` uses the configured starting season when `--start-season` is omitted.
`shotlab publish --dry-run` validates local table schemas and row counts without contacting
BigQuery.

### CLI reference

| Command | Purpose |
| --- | --- |
| `uv run shotlab demo [--launch]` | Seed deterministic offline data, transform it, check it, and optionally launch the app |
| `uv run shotlab probe` | Make a small, informational source-availability check |
| `uv run shotlab essentials --if-missing --publish` | Build/publish club reference data and badges once |
| `uv run shotlab bootstrap [--publish]` | Refresh club/player reference tables and fixtures |
| `uv run shotlab extract --season 2026` | Extract one season; `--source` can select an explicit provider |
| `uv run shotlab backfill --start-season 2022` | Extract a season range incrementally |
| `uv run shotlab transform` | Rebuild transformed Parquet tables from cached raw data |
| `uv run shotlab check` | Run quality checks and write run/check history |
| `uv run shotlab run [--publish]` | Run extraction, transforms, checks, and optional publish |
| `uv run shotlab publish --dry-run` | Validate a local publish without BigQuery calls |
| `uv run shotlab app` | Launch Streamlit |
| `uv run shotlab config` | Print effective settings and their source |

### Similarity from Python

The app and CLI call the same transform function. Supply a player-feature DataFrame for one season:

```python
from shotlab.settings import load_similarity_config
from shotlab.transform.similarity import compute_similarity_and_scores

cfg = load_similarity_config()
scores, similar_players = compute_similarity_and_scores(
    features_df=player_features_df,
    cfg=cfg,
    min_minutes=450,
    target_player_id="17",
)
```

`scores` contains the metric-group ratings; `similar_players` contains the ranked comparator rows,
similarity percentages, and category deltas. Configure feature groups, weights, quantile limits,
and display thresholds in `config/similarity.yaml`.

## Configuration and cloud deployment

Settings can be provided through shell environment variables, `.env`, `config/settings.yaml`, or
the application defaults. Higher-precedence sources override lower-precedence sources. Start from
[`.env.example`](.env.example); keep `.env` and service-account credentials private.

| Setting | Example | Purpose |
| --- | --- | --- |
| `SHOTLAB_BACKEND` | `duckdb` or `bigquery` | Select local Parquet/DuckDB or BigQuery |
| `SHOTLAB_DATA_DIR` | `data` | Root for local raw files and warehouse tables |
| `SHOTLAB_SHOT_SOURCE` | `fotmob` | Choose FotMob or the legacy Understat adapter |
| `SHOTLAB_CURRENT_SEASON` | `2026` | Override the calendar-derived season start year |
| `SHOTLAB_BACKFILL_START_SEASON` | `2022` | Default first season for backfill |
| `SHOTLAB_GCP_PROJECT` | `your-project-id` | Google Cloud project for BigQuery |
| `SHOTLAB_BQ_DATASET` | `shotlab` | BigQuery dataset |
| `SHOTLAB_BQ_LOCATION` | `US` | BigQuery dataset location |
| `SHOTLAB_GCP_CREDENTIALS_FILE` | `credentials.json` | Local service-account file path |
| `SHOTLAB_GCP_CREDENTIALS_JSON` | Set in a secret store only | Service-account JSON content for CI/secrets |
| `SHOTLAB_INGEST__MIN_DELAY_SECONDS` | `1.1` | Delay between requests |
| `SHOTLAB_INGEST__MAX_RETRIES` | `3` | Retry limit for transient request failures |

### GitHub Actions and BigQuery

The ETL workflow runs at 05:00 UTC every other day and can also be started manually. Its normal
sequence is:

1. Install the locked environment and run Ruff plus pytest.
2. Restore the raw-data cache to avoid unnecessary upstream requests.
3. Run the one-time essentials step when needed, then probe the source.
4. Refresh reference data, extract new match/player data, transform, and run quality checks.
5. Publish only after the quality gate passes.

Configure these repository settings for cloud publishing; never put credential JSON in this
README, source files, or a committed `.env`:

| GitHub setting | Type | Used for |
| --- | --- | --- |
| `GCP_SA_KEY` | Secret | Publisher service-account JSON |
| `GCP_PROJECT` | Variable | Google Cloud project ID |
| `BQ_DATASET` | Variable (optional) | Dataset name; defaults to `shotlab` |
| `BQ_LOCATION` | Variable (optional) | Dataset location; defaults to `US` |

BigQuery season tables are range-partitioned on `season`. Each publish replaces only the season
partitions present in the local warehouse; absent seasons are left untouched. `teams` and
`team_logos` are replaced as reference tables, while run and quality records are appended.

For a Streamlit deployment, set `SHOTLAB_BACKEND=bigquery`, configure the project and dataset, and
provide a read-only service account through Streamlit secrets or Application Default Credentials.

## Development

```powershell
uv sync --locked --group dev
uv run ruff check src app tests
uv run pytest -q
```

The tests cover extraction/parsing, ETL transforms, BigQuery schema and publishing behavior, data
quality checks, visualization rendering, and Streamlit page smoke tests.

### Project layout

```text
app/
  data_access.py              Cached DuckDB/BigQuery access for Streamlit
  streamlit_app.py            Navigation and app configuration
  views/                      Shot map, player similarity, glossary
config/
  settings.yaml               Runtime defaults
  similarity.yaml             Feature groups and model weights
  teams.csv                   Canonical club names, IDs, and colours
data/
  raw/                        Incremental source cache (local, git-ignored)
  warehouse/                  Parquet warehouse (local, git-ignored)
images/
  pipeline.png                End-to-end architecture diagram
sql/                          Ordered DuckDB staging/intermediate transforms
src/shotlab/
  extract/                    Source clients and resumable extraction
  transform/                  SQL-backed ETL and football analytics
  load/                       Parquet repositories, checks, BigQuery publishing
  viz/                        Shot-map, similarity-table, and theme renderers
  cli.py                      `shotlab` command-line interface
  settings.py                 Typed settings and configuration loading
tests/                        Unit, integration, and Streamlit smoke tests
```

## Limitations and responsible use

- FotMob and FPL source schemas can change; parsing checks and the quality gate are designed to
  surface unexpected changes. Matches FotMob cannot serve correctly are left out and retried on the
  next run (`fixture_shot_coverage` warning), never guessed.
- FotMob's [terms](https://www.fotmob.com/tos.txt) restrict automated and bulk retrieval and limit
  use to personal, non-commercial purposes. This project keeps to a polite, cached, incremental
  pull and does not redistribute the raw data. Keep the repository and dashboard non-commercial,
  or obtain FotMob's written consent before using the data commercially.
- Understat is currently offline. Its extractor is retained as an explicit legacy source; it is
  not the default and is still covered by tests.
- FPL-Core-Insights provides recent-season match statistics, while the Official FPL API supplies
  current-season reference data. Historical shot coverage and similarity-feature coverage may
  therefore differ.
- Goalkeepers are excluded from the current similarity feature transform. Category scores are
  population-relative and should be interpreted alongside minutes, role, and team context.
- Club badges are trademarks. Upstream data and media have their own terms; use this project and
  its source data for non-commercial research/showcase as applicable.

The application code is licensed under the MIT License; see [`LICENSE`](LICENSE). Source data,
club marks, and third-party services remain subject to their respective terms.

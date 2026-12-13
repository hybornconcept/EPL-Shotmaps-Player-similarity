# Football shots warehouse: implementation plan

Dec 12, 2026 · @franklyn

## Read me first

This plan describes a uv-managed Python project that ingests Premier League shot data, stores it as Parquet through DuckDB, serves it from BigQuery and shows two Streamlit pages. It contains no code. It is written for an AI implementer to follow in order.

**Rules for the implementing AI**

- Build in the phase order under "Build order". Do not start a phase until the previous exit gate passes.
- Run the Phase 0 spikes before relying on anything marked **Verify**.
- Every module ships with tests and docstrings. Every phase ends with a green CI run and updated docs.
- No dbt. All transformations are plain SQL files that DuckDB runs.
- Never commit raw third-party data, credentials, or the two reference images.
- When something is not covered, take the default in "Risks and open decisions", record it as a short ADR, and continue.

**Corrections to the brief**

1. **Output 2 cannot be rebuilt as pictured.** The reference table uses FBref advanced stats for Europe's top five leagues. FBref lost those stats on 20 January 2026 when Opta ended the data deal. Free 2026/27 data supports a Premier League-only version built on FPL-Core-Insights match stats, and its scores are not comparable to the original.
2. **No free source is both fully reliable and current for shots with coordinates.** Understat is the practical choice. It is an unofficial source, so it sits behind an adapter that can be swapped.
3. **The BigQuery sandbox is a poor fit.** Sandbox tables expire after 60 days, and the sandbox does not support DML (no MERGE, UPDATE or DELETE) or streaming. The plan defaults to enabling billing on the project, where the free tier of 10 GB storage and 1 TB of queries per month still applies, and adds a budget alert. All loads use load jobs, so a sandbox fallback still works.
4. **BigQuery is larger than this data needs.** A Premier League season holds roughly ten thousand shots, so DuckDB alone could serve the app. BigQuery stays because you asked for a hosted warehouse. The app also gets a DuckDB backend so it runs offline and in tests.
5. **The similarity blog's method loses information.** It reduces 21 metrics to two PCA components, and K-means is fitted but never used for the ranking. The rebuild compares players on the full feature vector.
6. **The Athletic's numbers come from Opta.** Understat's xG model differs, so match the style and layout of the reference, not its exact totals.
7. **The shot map notebook could not be read** when this plan was written because the fetch failed. Phase 0 must read it and record which techniques are reused.

## Scope and the two outputs

The app has two pages, one per reference image, both limited to the Premier League in version 1.

|  | Output 1: shot map | Output 2: similarity table |
| --- | --- | --- |
| Reference | Haaland, non-penalty shots, 2022/23 | Saka, PIQ similarity results, 23/24 |
| Primary source | Understat shots and minutes | FPL-Core-Insights player match stats |
| Default scope | Seasons 2022/23 to current, any player | Current season, outfield players over a minutes threshold |
| What it shows | Every shot on a half pitch, sized by xG, plus a stat panel | Ranked similar players with four scores and score deltas |
| Build-time output | Gold fact table and per-player summary mart | Gold feature, score and similarity marts |

**Out of scope for version 1:** other leagues (the schema carries a league column so they can be added later), live in-match updates, user accounts, building an xG model, and any commercial use.

**Branding.** Use the project's own title and styling. Club badges are fetched once by `shotlab essentials` and stored in BigQuery (`team_logos`); fall back to coloured initials badges when missing. Do not use the Premier League logo or the PITCH IQ branding. Keep the two reference images in `docs/reference/`, which is gitignored, as private design references only.

## Data sources

Shots come from Understat, player match statistics come from FPL-Core-Insights, and every source sits behind the same adapter interface so any one can be replaced.

| Source | Provides | Role | Main risk and mitigation |
| --- | --- | --- | --- |
| Understat | Shot events with x and y on a 0 to 1 scale, xG, result, situation, body part, minute, assisting player, and per-match player minutes | Primary for Output 1 | Unofficial; the site moved to AJAX loading, which broke older scrapers. Throttle, cache raw responses, credit Understat, non-commercial use only |
| FPL-Core-Insights (GitHub CSV, refreshed twice daily) | Per-match player stats: passes, chances created, tackles, interceptions, recoveries, duels, dribbles, xG, xA, xGOT, touches in the box; team Elo | Primary for Output 2 | Single maintainer. Snapshot raw files, contract-test the columns, attribute with a link |
| Official FPL API | Player master list, positions, teams, fixtures, season totals | Identity backbone and fallback features | Schema can change. Contract-test it |
| pl-catalogue (GitHub CSV) | Understat-derived shots with coordinates, weekly | Secondary shots adapter and cross-check | Single maintainer, weekly refresh |
| StatsBomb open data | Licensed open event data, historical competitions only | Test fixtures and development parity, not current Premier League | Attribution required |
| Reep Register | Cross-provider player and team ID crosswalk | Identity resolution | **Verify** coverage for Premier League players in Phase 0 |

**Not used:** FBref advanced stats (removed in January 2026), Opta and Stats Perform feeds, and paid APIs.

**Adapter contract.** Each adapter lists matches since a date, fetches shots and player minutes for a match, and returns untouched raw payloads plus fetch metadata: source, URL, fetched\_at and a content hash.

**Understat access (Verify).** Use a maintained client (the `jeke-understat-scrapper` fork of `understatapi` handles the AJAX change) pinned to an exact version. If it fails the Phase 0 spike, write a thin client against the endpoints seen in the browser's network tab. Field names such as shot type, situation and result must be confirmed against live responses.

**Politeness rules.** Wait at least 1 second between requests, retry with backoff, send a descriptive user agent, and skip anything already fetched. Raw payloads stay in private storage and never enter git.

## Architecture and data layers

Data moves one way from sources to the app, and the Parquet lake holds the state at every step.

&#91;embedded content: architecture · 3 sources, 3 Parquet layers, 2 serving backends\]

DuckDB runs the numbered SQL files that turn raw into bronze, silver and gold. The quality gate sits between gold and publishing. The app reads BigQuery in production and the same gold files locally, selected by one backend setting.

## uv project setup and repository layout

Create one uv-managed package with a `src` layout, Python 3.12 pinned, and a committed `uv.lock`; the placeholder name is `shotlab`.

**uv rules**

- Initialise with uv as a packaged application, pin the interpreter in `.python-version` and `requires-python`, and add every dependency with `uv add`. Never call pip directly.
- Split dependencies into runtime and a `dev` group (pytest, pytest-cov, pytest-mock, respx, hypothesis, ruff, mypy, pandas-stubs, pre-commit). CI and local work use `uv sync --locked --group dev` and `uv run`.
- Runtime libraries: duckdb, pyarrow, pandas, numpy, scikit-learn, httpx, tenacity, pydantic, pydantic-settings, PyYAML, typer, structlog, google-cloud-bigquery, google-cloud-storage, db-dtypes, matplotlib, mplsoccer, streamlit. Plotly only if the optional interactive shot map is built.
- Streamlit Community Cloud picks its dependency file in this order: `uv.lock`, Pipfile, environment.yml, requirements.txt, pyproject.toml. A committed `uv.lock` is therefore used first.
- **Verify in Phase 0:** that the deployed environment installs the project package itself and does not pull the `dev` group. Configure uv so the `dev` group is not a default group. If the cloud build cannot install the package, fall back to a requirements file exported from the lock file inside `app/`.

**Layering rules.** `domain` is pure logic with no I/O. `viz` takes DataFrames and returns figures. `repositories` is the only place the app's serving SQL lives. The `app` imports only `repositories` and `viz`.

```text
shotlab/
├── pyproject.toml, uv.lock, .python-version
├── README.md, LICENSE, CHANGELOG.md, Makefile, .env.example
├── .gitignore, .pre-commit-config.yaml, .streamlit/config.toml
├── config/
│   ├── settings.yaml          leagues, seasons, thresholds, paths
│   ├── similarity.yaml        feature groups, weights, minutes threshold
│   ├── schemas/               one YAML per table (single source of truth)
│   └── seeds/                 manual ID overrides, team names and colours
├── sql/
│   ├── bronze/                numbered read-and-land queries
│   ├── silver/                numbered cleaning and conforming queries
│   ├── gold/                  numbered mart queries
│   └── checks/                data quality assertions, one file each
├── src/shotlab/
│   ├── settings.py, logging.py, cli.py
│   ├── sources/               base, understat, fpl_core, fpl_api, pl_catalogue,
│   │                          statsbomb_open, reep
│   ├── ingest/                runner, raw_store, manifests
│   ├── warehouse/             duckdb_session, build, parquet_layout,
│   │                          bigquery_schema, publish, state_sync
│   ├── quality/               checks, report
│   ├── domain/                coordinates, shots, features, scoring, similarity
│   ├── repositories/          base, duckdb_repo, bigquery_repo
│   └── viz/                   theme, shotmap, similarity_table, fonts/
├── app/
│   ├── streamlit_app.py       router built with st.navigation
│   ├── views/                 shot_map, player_similarity, about_data
│   └── components/            filters, badges, downloads
├── data/                      gitignored: raw, bronze, silver, gold, exports
├── tests/
│   ├── unit, integration, contract, app, visual
│   ├── fixtures/              small recorded or synthetic inputs
│   └── golden/                reference PNGs for visual tests
├── docs/
│   ├── architecture.md, methodology.md, data_dictionary.md
│   ├── sources_and_licensing.md, runbook.md
│   ├── adr/                   decision records
│   └── reference/             gitignored private design references
└── .github/workflows/         ci.yml, pipeline.yml
```

**Command line.** Expose one `shotlab` command with `ingest`, `build`, `check`, `publish`, `run` (all stages), `backfill` and `app`. The Makefile wraps the common sequences, including `make demo` (sample data, DuckDB backend, app running).

## Pipeline design: ingest, DuckDB, Parquet, BigQuery

The pipeline runs seven idempotent stages, and Parquet files are the system of record until the last stage copies them into BigQuery.

| Stage | What happens | Output |
| --- | --- | --- |
| 1. Ingest | Adapters fetch new or changed matches since the last run, with rate limiting and retries. Raw payloads are saved untouched with a manifest row | `raw/<source>/<season>/<fetch_date>/` |
| 2. Bronze | DuckDB reads raw files with explicit schemas and writes Parquet (ZSTD) partitioned by season. Adds lineage columns: source, fetched\_at, raw file, row hash | `bronze/<source>/season=YYYY/` |
| 3. Silver | Numbered SQL files type, deduplicate (latest fetch wins on the natural key), standardise enums, convert coordinates, flag penalties and own goals, and build dimensions | `silver/<table>/season=YYYY/` |
| 4. Gold | SQL and domain functions produce the app's marts: shots fact, player-season shooting summary, features, scores, similarity | `gold/<table>/` |
| 5. Quality gate | SQL assertions, row-count deltas and freshness checks. Any error-level failure stops the run before publishing | `ops` tables and a report file |
| 6. Publish | Parquet is loaded to BigQuery with load jobs, never streaming or DML. Details below | BigQuery `silver`, `gold`, `ops` datasets |
| 7. Serve | The app reads gold tables only, through the repository layer | Streamlit pages |

**DuckDB usage.** Use an in-memory connection per run, with Parquet as the persisted state, so nothing depends on a `.duckdb` file. Set memory and thread limits from settings. Each SQL file is one statement-set with a header comment naming its inputs and outputs. A small runner executes the files in numeric order and records timing and row counts. There is no dbt; lineage is documented in `docs/architecture.md` and checked by a test that every SQL file's declared inputs exist.

**BigQuery publishing**

- Generate each table's BigQuery schema from the YAML in `config/schemas/`. Never autodetect. A test compares that schema with the Parquet schema.
- Load by month partition: a load job with truncate disposition targeting `table$YYYYMM` replaces only the months that contain new or changed matches, so re-runs are idempotent without MERGE.
- Small dimension and mart tables load into a `_stage` table, then a copy job replaces the live table. This swap is atomic and needs no DML.
- After publishing, compare row counts and a column checksum between Parquet and BigQuery. A mismatch fails the run.
- Datasets: `shotlab_silver`, `shotlab_gold`, `shotlab_ops`, all in one location (US) with the GCS bucket. Raw and bronze stay in Parquet only, which keeps BigQuery small.
- `fact_shots` is partitioned by match month on `match_date`, clustered by `league, season, player_id`, and requires a partition filter. Set no table expiry on a billed project.

**Cost and security**

- Every app query sets a maximum bytes billed (start at 100 MB), uses query parameters, and hits only gold tables. Results are cached for 6 hours.
- Create a budget alert at 1 USD on the project.
- Use two service accounts. The pipeline account has Data Editor on the datasets, Job User, and Storage Object Admin on the bucket. The app account has Data Viewer and Job User only.
- GitHub Actions authenticates with Workload Identity Federation, so no JSON key is stored. Streamlit Community Cloud needs the read-only account's JSON key in app secrets. **Verify** this in Phase 0 and plan a 90-day key rotation.

**Backfill.** The `backfill` command loads seasons 2022/23 onward, one request per match at 1 to 1.5 seconds spacing. Expect about 380 requests per season, and make it resumable.

## Data model

Silver holds clean, source-conformed tables and gold holds the denormalised marts the app reads; every table is defined once in `config/schemas/` and the data dictionary is generated from those files.

| Table | Layer | Grain | Key columns |
| --- | --- | --- | --- |
| `shots` | silver | One shot | shot\_id, league, season, match\_id, match\_date, minute, team\_id, opponent\_team\_id, is\_home, player\_id, assisted\_by\_player\_id, x\_norm, y\_norm, x\_yards, y\_yards, xg, result, is\_goal, situation, body\_part, is\_penalty, is\_own\_goal, last\_action, source, fetched\_at |
| `matches` | silver | One match | match\_id, season, match\_date, home and away team, goals, xg per side |
| `player_matches` | silver | One player in one match | player\_id, match\_id, team\_id, minutes, position, source |
| `fpl_player_match_stats` | silver | One player in one match | player\_id, match\_id, minutes\_played and the per-match counting stats used for features |
| `player_crosswalk` | silver | One canonical player | canonical\_player\_id, understat\_id, fpl\_id, reep\_id, normalised name, match method, confidence |
| `dim_player`, `dim_team`, `dim_season` | silver | One entity | Names, positions, colours, season dates |
| `fact_shots` | gold | One shot, denormalised | shots columns plus player, team and opponent names and season label |
| `mart_player_season_shooting` | gold | Player, team, season | shots, goals, xg, npxg, minutes, per-90 values, average distance, foot and head splits |
| `mart_player_features` | gold | Player, season snapshot | Per-90 features, minutes, position group |
| `mart_player_scores` | gold | Player, season snapshot | Passing, defending, creation and shooting scores |
| `mart_player_similarity` | gold | Player pair, snapshot | player\_a, player\_b, similarity, rank (top 50 per player) |
| `pipeline_runs`, `dq_results` | ops | One run, one check result | run\_id, git\_sha, per-source row counts, durations, check name, severity, outcome |

**Conventions**

- snake\_case names, UTC timestamps ending in `_at`, deterministic hash keys, and `source` plus `loaded_at` on every table.
- Coordinates are stored twice: the source's 0 to 1 values and a 120 by 80 yard version with the attacking goal at x = 120. All shots point the same way.
- Penalties are flagged, not dropped. Own goals are kept in the match tables and excluded from player shot counts.
- The shot summary statistics are computed by one domain function and reused by the build and the app, so the page and the mart cannot disagree.

**Identity resolution.** Understat and FPL use different player IDs. Build the crosswalk from the Reep Register first, then exact normalised-name matches within the same team and season, then fuzzy matches above a configured threshold. A seed file overrides the rest. Write an unmatched-players report every run. The shot map page needs only Understat IDs, so a crosswalk gap never blocks it.

## Output 1: Athletic-style shot map

The page redraws the reference layout for any Premier League player and season from Understat shots, and its totals will differ from the reference because the xG model differs.

**Page controls**

- **Season**, defaulting to the latest season flagged as current in `dim_season`, so the page moves to the next season by itself.
- **Team**: every club that has a shooter in that season, plus "All teams".
- **Player**, searchable and dependent on the team. It lists only players with at least one shot in that season for the selected team, so anyone who scored or shot appears. Own goals do not count as shots. Sort by shots, and show shot and goal counts beside each name. A player who changed clubs appears under both. A "Scorers only" switch limits the list to players with at least one goal.
- **Average shot distance slider**: a range slider in yards that narrows the player list to players whose season average shot distance lies inside it. Its bounds come from the players left after the team filter, and it resets when the team changes.
- **Shot distance slider**: a second range slider in yards that filters the individual shots on the chart, so the average distance and every stat on the panel recalculate. This is one reading of "a slider to vary average distance"; keep it if you want it, or drop it without touching the player-list slider.
- Other filters: exclude penalties (on by default, as in the reference), situation, body part, result, and minute range.
- A PNG download button and a caption showing when the data was last updated.

**Filter behaviour.** Order the widgets team, distance slider, player. Changing the team resets the player when the selection is no longer in the list. Options come from `mart_player_season_shooting`, one cached query per season, so no interaction scans the shots table. Keep the sliders to 0.5-yard steps, show an empty state with a reset button when no player matches, and keep every selection in the URL query parameters so a view can be shared.

**Chart layout, read from the reference image**

- Title is the player's name. Subtitle reads "All non-penalty shots for {team} in Premier League in {season}". A club initials badge sits top right.
- Legend row: five circles from "Low-quality chance" to "High-quality chance", sized with the same function as the markers. A second legend marks filled red as Goal and hollow as No Goal.
- Vertical half pitch with the goal at the top, dark background, thin light-grey lines, and a 120 by 80 yard coordinate system.
- Marker area is proportional to xG. Goals are filled red with a light edge. Non-goals are hollow with a grey edge and some transparency. Draw non-goals first so goals sit on top.
- An average-distance indicator: a vertical line from the goal line down to the mean shot distance, ending in a dot, labelled with the distance in yards on the left side.
- Right-hand stat column: Total shots, Right Foot, Left Foot, Head, Other.
- Bottom stat row: Goals (with per 90), xG (with per 90), and xG per shot.
- Sample the background, red and grey values from the reference image and store them as theme tokens in one `theme.py`.

**Calculation rules** (all in `domain`, unit-tested)

- Shots are every attempt including blocked ones. Own goals are excluded. Penalties are excluded when the filter is on.
- Per-90 values divide by the player's minutes in matches they appeared in, taken from Understat's player-match data for the same season and team filter.
- Average distance is the mean straight-line distance from each shot to the centre of the goal, in yards. Understat coordinates are fractions of the pitch, so the 120 by 80 conversion is an approximation. Say so in the methodology doc.
- xG per shot is total xG divided by shots. Show "n/a" when there are no shots.

**Rendering.** Use Matplotlib with mplsoccer's vertical half pitch for fidelity and a clean PNG export. Bundle one open-licence font (check its licence) so local and cloud renders match. An optional second tab can show a Plotly version with hover details (minute, opponent, situation); treat it as a stretch goal.

**Notebook.** In Phase 0, read McKay Johns' shot map notebook and record which techniques are reused (coordinate handling, marker scaling, text placement) in an ADR. This plan could not read it.

**Edge cases:** players with no shots, players who changed team mid-season (show a team selector or list both teams in the subtitle), two Understat IDs for one player, non-ASCII names, empty results after filtering (friendly message), and very dense overlap in the six-yard box.

**Done when:** the Haaland 2022/23 view, with penalties excluded, matches the reference's layout item by item, the golden-image test passes, the stat panel equals the gold mart for the same filters, and choosing a team lists only that team's shooters with the distance slider narrowing the list.

## Output 2: player similarity table

The page ranks the Premier League players most similar to a chosen player and mirrors the reference's columns, using FPL-Core-Insights match stats because FBref advanced stats are gone.

**Table columns:** Player, Club badge, Position, Percent similarity (with a bar), Passing, Defending, Creation, Shooting (0 to 10), and a percent-difference column for each score, coloured on a red-to-green scale. Add Minutes, and flag players below 900 minutes.

**What the reference does**, from the author's post: 21 FBref metrics per 90, filtered by position group and more than five 90s; Min-Max scaling; each score is a simple mean multiplied by 10 and rescaled to 4.5 to 9.5; PCA to two components; Euclidean distance on those two coordinates; similarity as (maximum distance minus distance) divided by maximum distance. K-means with 8 clusters is fitted but not used for the ranking.

**Rebuilt method and what changes**

1. **Population.** Premier League outfield players in the current season with at least the minutes threshold (default 450, adjustable). Compare within the same FPL position group (DEF, MID, FWD) by default, with an option for all outfield players.
2. **Features per 90** from FPL-Core-Insights player match stats, grouped as below. Progressive passes, progressive carries and shot-creating actions are not available free; document them as lost and keep a hook for adding them if a source appears.
3. **Preprocessing.** Winsorise at the 1st and 99th percentiles, then z-score within the population. This replaces Min-Max scaling, which one outlier distorts.
4. **Scores.** A weighted mean of each group's z-scores (weights in `similarity.yaml`, default equal), converted to a percentile within the population and shown on a 0 to 10 scale. The 4.5 to 9.5 display range is a config option.
5. **Similarity.** Cosine similarity on the full weighted z-score vector, shown as a percentage and floored at zero. No 2D PCA. Exclude the player themselves and break ties by minutes. Store Euclidean rank as a diagnostic.
6. **Percent difference.** (comparator score minus target score) divided by target score, times 100. Negative means the target scores higher, which is how the reference legend reads (inferred from the image). Show one decimal; the reference rounds to tens. If a target score is below 1.0, show the point difference instead to avoid dividing by near zero.

| Score | Per-90 features (FPL-Core-Insights columns) |
| --- | --- |
| Passing | accurate passes, accurate pass %, final-third passes, accurate long balls |
| Creation | chances created, xA, successful dribbles, touches in the opposition box, accurate crosses |
| Shooting | xG, total shots, shots on target, xGOT |
| Defending | tackles won, interceptions, blocks, clearances, recoveries, duels won |

**Verify** the exact column names against the current CSVs in Phase 0. Scores are not comparable to the original model, and the methodology doc must say so on its first page.

**Page controls:** target player (searchable), position-group mode, minutes slider, number of similar players (5 to 20), and an advanced panel for feature-group weights. Recompute live from the gold feature table with the same domain function the build uses, since the population is only a few hundred players.

**Rendering.** Show a styled HTML table for the reference look, with a toggle to a sortable Streamlit dataframe. Provide CSV download and a PNG export drawn with Matplotlib in the reference layout. Use initials badges, not crests.

**Model validation** (a script plus tests, reported in `methodology.md`)

- A player's similarity to themselves is 1, and similarity is symmetric and bounded.
- Neighbours mostly share the target's position group.
- Top-10 neighbours are stable between consecutive gameweeks, reported as a Jaccard overlap.
- A config list of known comparable pairs acts as a smoke test.
- Changing weights by 20 percent does not reorder the top 5 wildly; report the sensitivity.

**Done when:** the table for a chosen player matches the reference's structure, the validation report is generated, and the visual test passes.

## Streamlit app and hosting

One Streamlit app with three pages runs on Streamlit Community Cloud and reads BigQuery in production and local Parquet through DuckDB everywhere else.

**Structure**

- `app/streamlit_app.py` is the router, built with `st.navigation` over three views: Shot map, Player similarity, and About the data. Name the views folder `views`, not `pages`, so Streamlit's automatic page discovery does not collide with the router.
- About the data shows the last successful pipeline run, row counts, data-quality status, methodology links, and the required source credits.
- A backend setting (`duckdb` or `bigquery`) selects the repository implementation. Local default is `duckdb`. Cloud secrets set `bigquery`.
- Repositories return pandas DataFrames and own all serving SQL. A parity test runs the same calls against both backends.

**Performance and cost**

- Cache query results with a 6-hour TTL, keyed on the filter values. Cache the BigQuery client and DuckDB connection as resources. Close every Matplotlib figure after rendering.
- Targets: cached interactions respond in under 2 seconds, a cold shot map renders in under 4 seconds, and no interaction scans more than 50 MB in BigQuery.

**Behaviour and polish**

- Dark theme set in `.streamlit/config.toml` to match the charts, wide layout, and a consistent header and footer with source credits.
- Friendly empty states, a clear message if BigQuery is unreachable, and no stack traces shown to visitors.
- Accessibility: goals differ from non-goals by fill and edge as well as colour, charts get text summaries, and minimum font sizes are enforced in the theme.

**Hosting steps**

1. Push the repository to GitHub with `uv.lock` committed.
2. Create the Community Cloud app from `app/streamlit_app.py` on the main branch and select Python 3.12 in the advanced settings.
3. Paste secrets: backend, project ID, dataset names, and the read-only service account credentials.
4. Confirm the first load, then check the About page shows a recent pipeline run.

**Notes.** Idle apps go to sleep and wake on the next visit, so do not rely on in-memory state. **Verify** the free-tier resource limits and whether the repository must be public for your account during the Phase 0 deployment spike.

## Testing and data quality

Tests are layered so that a failure points at one place: pure logic, source contracts, the DuckDB build, the BigQuery load, the app, and the rendered images.

| Layer | What it proves | How |
| --- | --- | --- |
| Unit | Coordinate conversion, distance, per-90, foot and head mapping, penalty and own-goal rules, percentile scoring, cosine similarity, percent difference including the near-zero case | pytest, with Hypothesis property tests (similarity is symmetric and bounded, cosine is scale-invariant, per-90 is monotonic in goals) |
| Source contract | Each source still returns the fields and types the adapter expects | Recorded or synthetic fixtures with `respx` mocks; a nightly non-blocking canary that fetches one live match per source |
| Build integration | Fixtures flow raw to gold with correct row counts, keys and not-null columns; a second run produces identical output hashes; an incremental run adds only the new match | pytest against temporary directories |
| Warehouse | BigQuery schemas match Parquet schemas; the loader behaves with a mocked client; a real load into a test dataset succeeds and counts match | Mocks in CI; the real test runs inside the pipeline workflow and is opt-in locally |
| App | Each page renders its default state, filters change the output, and empty states show a message | Streamlit's `AppTest`; a DuckDB versus BigQuery parity test |
| Visual | The shot map and similarity table match golden PNGs within a tolerance | Fixed fonts, fixed seed, and a documented command to update goldens |
| Static | Style, types, secrets | ruff, mypy in strict mode on `domain` and `warehouse`, pre-commit, and a secrets scanner |

**Data-quality checks** run on every pipeline run as SQL files. Error-level failures block publishing, and warnings appear in the report.

- xG is between 0 and 1, and coordinates are between 0 and 1.
- `shot_id` is unique, and every shot references an existing match, player and team.
- Goals per match from shots, including own goals, equal the match score.
- Shots per match fall in a plausible range (warn outside 8 to 45).
- No match dates in the future, and no player has more than 120 minutes in a match.
- Freshness: during the season, the latest match date is within a configured number of days.
- Row counts do not move beyond a configured band against the previous run.
- Crosswalk coverage of minutes-weighted current-season players is at least 98 percent, and the unmatched list is written out.

**Gates in CI:** at least 90 percent coverage on `domain` and `warehouse`, zero ruff and mypy errors, and every test layer green except the opt-in cloud tests.

## CI/CD and operations

GitHub Actions runs two workflows: one validates every change, and one refreshes the data on a schedule and publishes it to BigQuery.

**CI workflow** (every pull request and push)

- Install uv with caching, run `uv sync --locked --group dev`, then ruff, mypy and pytest with the coverage gate.
- Run the app smoke tests and a docs check: links resolve and the generated data dictionary matches the schema files.

**Pipeline workflow** (scheduled twice daily, plus manual dispatch with season, source and full-refresh inputs)

1. Authenticate to Google Cloud with Workload Identity Federation.
2. Restore the Parquet state from the GCS bucket, since runners are ephemeral.
3. Ingest incrementally, build bronze, silver and gold, then run the quality gate.
4. Publish to BigQuery, verify counts and checksums, and write the run manifest to `ops`.
5. Upload the updated Parquet state back to the bucket.

Use a concurrency group so two runs never overlap, set job timeouts, and open a GitHub issue automatically on failure.

**State and storage.** Keep the lake in a private GCS bucket with prefixes `raw`, `bronze`, `silver` and `gold`, object versioning on, and a lifecycle rule that removes raw payloads after 90 days. Pick a bucket location that stays inside Google's Always Free storage allowance (**Verify** current eligible regions).

**Observability.** Emit JSON logs with structlog. Record every run in `ops.pipeline_runs` and every check in `ops.dq_results`. The About page shows the last successful run, and an alert fires when none has succeeded in 36 hours.

**Environments.** Local development uses DuckDB over local Parquet only. Production uses the real BigQuery project. The pipeline loads into stage tables, verifies them, then swaps them live.

**Security and maintenance**

- No secrets in git, an `.env.example` only, least-privilege service accounts, and a 90-day key rotation for the app account.
- Dependabot or Renovate keeps uv dependencies current, and every bump goes through CI.
- Semantic versioning with a `CHANGELOG.md`. Merging to main redeploys the app automatically.

## Documentation deliverables

Documentation is part of done: a new contributor must be able to clone the repository, run the demo and understand every decision without asking.

| Document | Contents |
| --- | --- |
| `README.md` | What and why, screenshots of both outputs, an architecture diagram, a three-command quickstart, data sources with attribution, and limitations |
| `docs/architecture.md` | Layers, flows, table lineage, the backend switch, and the security model |
| `docs/methodology.md` | Shot map calculations, the similarity method, how both differ from the references, and the validation report |
| `docs/data_dictionary.md` | Generated from `config/schemas/`; CI fails if it is stale |
| `docs/sources_and_licensing.md` | Each source's terms, the attribution text used in the app footer, the non-commercial note, and what must never be redistributed |
| `docs/runbook.md` | Re-running and backfilling, recovering from a failed publish, rotating keys, updating golden images, and handling a broken source |
| `docs/adr/` | One short record each: no dbt (plain SQL plus tests), Parquet plus BigQuery, source choice and adapters, similarity method, BigQuery billing versus sandbox, rendering stack, and the notebook review |
| `CONTRIBUTING.md`, `CHANGELOG.md`, `LICENSE` | Workflow, release notes, and the project's own licence |

Every public function has a docstring that states inputs, outputs and units. The About page in the app links to the methodology and licensing documents. Screenshots in the README come from a script so they can be regenerated.

## Build order and acceptance criteria

Build in eleven phases, and each phase ends with a gate that must pass before the next begins.

1. **Phase 0, spikes.** Read the shot map notebook. Fetch one match and one season from Understat and record the real field names. Pull FPL-Core-Insights and confirm its columns and freshness. Run a BigQuery load job and a copy-job swap in the chosen project. Deploy a hello-world Streamlit app from a uv lock file that reads BigQuery through secrets. Check Reep coverage. **Gate:** findings recorded as ADRs and every Verify item in this plan resolved or replaced.
2. **Phase 1, skeleton.** uv project, layout, settings, logging, CLI stub, pre-commit and CI. **Gate:** CI is green on the empty project and `uv run shotlab --help` works.
3. **Phase 2, ingest.** Adapters for Understat, FPL-Core-Insights and the FPL API, the raw store and manifests, with contract tests. **Gate:** fixture tests pass and one full season ingests, resumably.
4. **Phase 3, bronze and silver.** DuckDB runner, numbered SQL, Parquet layout, and the quality checks. **Gate:** builds are idempotent and 2022/23 and the current season have zero error-level failures.
5. **Phase 4, identity.** Crosswalk build, seeds and the unmatched report. **Gate:** coverage meets the 98 percent target.
6. **Phase 5, gold and domain logic.** Shot summary functions, features, scores and similarity, with unit and property tests. **Gate:** the validation script runs and the methodology draft exists.
7. **Phase 6, BigQuery and repositories.** Schemas from YAML, partition loads, stage-and-swap, verification, and both repository backends. **Gate:** publish succeeds in the real project and the parity test passes.
8. **Phase 7, Output 1.** Shot map page and PNG export. **Gate:** the layout checklist for the reference passes, and the golden image and AppTest tests are green.
9. **Phase 8, Output 2.** Similarity page, table export and validation report. **Gate:** same standard as Phase 7.
10. **Phase 9, automation.** Scheduled pipeline, alerts, run manifests. **Gate:** three consecutive scheduled runs succeed.
11. **Phase 10, polish.** README screenshots, ADRs, runbook, About page, performance and accessibility passes. **Gate:** a new contributor runs `make demo` and sees both pages with sample data in under 10 minutes.

**Global definition of done:** all tests and static checks pass in CI, coverage gates are met, documentation is current, no secrets or raw third-party data are in git, the hosted app loads from BigQuery, and the data page shows a pipeline run from the last 36 hours.

## Risks and open decisions

Each row names a risk or open choice and the default the implementer takes unless told otherwise.

| Risk or decision | Default | Reason |
| --- | --- | --- |
| Understat blocks scraping or changes its pages | Adapter interface, cached raw responses, nightly canary, pl-catalogue as a fallback shots source | The app keeps serving the last good data while the adapter is repaired |
| FPL-Core-Insights is abandoned or changes columns | Snapshot raw files, contract tests, and a reduced feature set from the official FPL API | Output 2 degrades instead of breaking |
| BigQuery sandbox versus billing | Enable billing on the project, set a 1 USD budget alert, no table expiry | Sandbox tables expire in 60 days and DML is unsupported. Loads use load jobs, so sandbox mode remains a fallback with daily full reloads |
| Terms of use and licensing | Non-commercial, credit every source, keep raw data private, show derived values only | Understat and the GitHub datasets are non-commercial; the repository's own code gets an open licence |
| Player ID mismatches | Reep first, then name and team matching, then a seed file | Wrong joins are worse than missing ones, so low-confidence matches are excluded and reported |
| Seasons covered | 2022/23 through the current season | Includes the Haaland reference season and keeps the backfill short |
| League scope | Premier League only, with a league column in every table | Extensible without a schema change |
| Minutes threshold for similarity | 450 minutes, adjustable in the app | It is mid-season, so higher values leave too few players |
| Project name | `shotlab` | Placeholder; rename before the first commit |
| Community Cloud limits | Cache aggressively, keep memory small, avoid background threads | Free hosting is resource-limited and sleeps when idle |
| Interactive Plotly shot map | Skipped in version 1 | The Matplotlib version is the reference match; add later if time allows |

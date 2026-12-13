# Changelog

## Unreleased

- Fix `match_goal_reconciliation` failures on the ETL workflow. FotMob serves ONE page for a pairing's home and
  away fixtures (the `#id` is browser-only), so it could return a stale pre-match snapshot or the sibling fixture.
  `FotMobExtractor.fetch_match` now verifies the page (right match id, shots present, shot goals == score) and retries
  with cache-busting URLs; unverified data is never cached. Cached files that fail the same check are refetched, the
  loader skips them, and missing matches surface as the warn-level `fixture_shot_coverage` check instead of failing
  the gate. The raw-data cache is now saved even when a later step fails.
- Understat has been offline since early Nov 2026. Add a free FotMob extractor (`extract/fotmob.py`) that reads
  FotMob's public pages and writes the same raw envelope, so transform/SQL/app are unchanged. Default shot source is
  now `SHOTLAB_SHOT_SOURCE=fotmob`; a blocked source is logged and skipped instead of failing the ETL.
- FotMob matches already covered by cached Understat data are skipped, so xG is never double counted.
- Add run-once `shotlab essentials` (clubs + badges -> BigQuery `team_logos`); the app shows badges in the shot map and similarity table, falling back to initials.
- Add `shotlab probe` and a manual *Probe shot source* workflow; add Coventry City and Hull City to `config/teams.csv`.

## 0.1.2

- Add `shotlab bootstrap` (clubs, FPL players with price/points, fixtures + scores in 2 requests) and `shotlab config`.
- Source URLs, credentials file/JSON and ingest settings now configurable via `.env`; env now overrides YAML.

## 0.1.1

- Add `shotlab publish` / `shotlab run --publish`: season-partition BigQuery publisher (no DML).
- Add `BigQueryRepository`; Streamlit selects backend via `SHOTLAB_BACKEND`.
- Add GitHub Actions workflow `etl.yml` (every 2 days + manual backfill).
- Fix: `current_season` was hardcoded in `config/settings.yaml` and would not roll over in Aug 2027.
- Fix: missing `uv.lock` (README used `uv sync --locked`); removed unused `google-cloud-storage`.
- Fix: Streamlit `use_container_width` deprecations; `make docs` reference removed.

## 0.1.0 - 2026-12-12

- Initial release of `shotlab` EPL shot map & player similarity warehouse.
- Idempotent raw -> bronze -> silver -> gold DuckDB/Parquet pipeline with quality gates.
- Current EPL season (2026/27) 2-day scheduled refresh + backfill support from 2022/23.
- BigQuery partition/stage-and-swap publisher and dual DuckDB/BigQuery repositories.
- Streamlit 3-page app: Shot map, Player similarity, About the data.

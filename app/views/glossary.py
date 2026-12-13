"""Glossary of project abbreviations, with pipeline health and source notes."""

from __future__ import annotations

import html

import streamlit as st
from app.data_access import (
    fetch_latest_dq_results,
    fetch_pipeline_runs,
    fetch_table_row_counts,
)

_ABBREVIATIONS = [
    (
        "ADC",
        "Application Default Credentials",
        "Google Cloud authentication fallback.",
        "Pipeline & cloud",
    ),
    (
        "API",
        "Application programming interface",
        "Interfaces used to retrieve football and reference data.",
        "Pipeline & cloud",
    ),
    (
        "BQ",
        "BigQuery",
        "Cloud warehouse backend; also used in environment variable names.",
        "Pipeline & cloud",
    ),
    (
        "CDN",
        "Content delivery network",
        "Serves club badge images from the FPL badge source.",
        "Web & formats",
    ),
    (
        "CI",
        "Continuous integration",
        "Automated checks and scheduled ETL workflows.",
        "Pipeline & cloud",
    ),
    (
        "CLI",
        "Command-line interface",
        "The `shotlab` commands for extraction, transforms, checks, and app launch.",
        "Pipeline & cloud",
    ),
    (
        "CSV",
        "Comma-separated values",
        "Tabular source files and similarity-result downloads.",
        "Web & formats",
    ),
    (
        "CSS",
        "Cascading Style Sheets",
        "Styling used by the custom analytics tables.",
        "Web & formats",
    ),
    ("DEF", "Defender", "FPL position-group code for defenders.", "Positions"),
    (
        "DF",
        "Defender",
        "Short position label shown in the player filters; maps to DEF.",
        "Positions",
    ),
    ("DQ", "Data quality", "Checks recorded alongside ETL runs.", "Pipeline & cloud"),
    (
        "ETL",
        "Extract, transform, load",
        "The pipeline that gathers, prepares, validates, and publishes data.",
        "Pipeline & cloud",
    ),
    (
        "EPL",
        "English Premier League",
        "The competition covered by the application.",
        "Football & metrics",
    ),
    (
        "FPL",
        "Fantasy Premier League",
        "Source of player identities, team assignments, and position codes.",
        "Football & metrics",
    ),
    (
        "FW",
        "Forward",
        "Short position label shown in the player filters; maps to FWD.",
        "Positions",
    ),
    ("FWD", "Forward", "FPL position-group code for forwards.", "Positions"),
    ("GK", "Goalkeeper", "Short position label; maps to the FPL code GKP.", "Positions"),
    (
        "GKP",
        "Goalkeeper",
        "FPL position-group code. Goalkeepers are excluded from similarity features.",
        "Positions",
    ),
    ("GCP", "Google Cloud Platform", "Cloud hosting and warehouse services.", "Pipeline & cloud"),
    (
        "GW",
        "Gameweek",
        "FPL match-round terminology used in per-match source data.",
        "Football & metrics",
    ),
    (
        "HTML",
        "HyperText Markup Language",
        "Markup used to render the styled similarity and glossary tables.",
        "Web & formats",
    ),
    (
        "HTTP",
        "Hypertext Transfer Protocol",
        "Protocol used to retrieve upstream football data.",
        "Web & formats",
    ),
    (
        "ID",
        "Identifier",
        "Stable player, team, match, and season keys used to join records.",
        "Data & storage",
    ),
    (
        "JSON",
        "JavaScript Object Notation",
        "Format used by upstream APIs and raw payloads.",
        "Web & formats",
    ),
    (
        "MF",
        "Midfielder",
        "Short position label shown in the player filters; maps to MID.",
        "Positions",
    ),
    ("MID", "Midfielder", "FPL position-group code for midfielders.", "Positions"),
    (
        "NP",
        "Non-penalty",
        "Shot-map counts with penalties excluded (for example, `np_shots`).",
        "Football & metrics",
    ),
    (
        "PCA",
        "Principal component analysis",
        "Used in the linked article's alternative model; shotlab does not reduce dimensions.",
        "Model & methods",
    ),
    (
        "P90",
        "Per 90 minutes",
        "Rate basis for count metrics: season total / minutes x 90.",
        "Football & metrics",
    ),
    (
        "K-means",
        "K-means clustering",
        "Clustering approach in the linked article; not used for this app's player ranking.",
        "Model & methods",
    ),
    ("PNG", "Portable Network Graphics", "Image format used for chart downloads.", "Web & formats"),
    (
        "SA",
        "Service account",
        "Google Cloud identity used for authorized warehouse access.",
        "Pipeline & cloud",
    ),
    (
        "SQL",
        "Structured Query Language",
        "Queries and transformations used by the warehouse pipeline.",
        "Data & storage",
    ),
    (
        "UTC",
        "Coordinated Universal Time",
        "Timezone used for pipeline timestamps and scheduling.",
        "Data & storage",
    ),
    (
        "URL",
        "Uniform Resource Locator",
        "Address of a web resource or upstream API.",
        "Web & formats",
    ),
    (
        "xA",
        "Expected assists",
        "Estimated value of chance creation; normalized per 90 in similarity features.",
        "Football & metrics",
    ),
    (
        "xG",
        "Expected goals",
        "Estimated chance that a shot results in a goal; used in maps and player features.",
        "Football & metrics",
    ),
    (
        "xGOT",
        "Expected goals on target",
        "Post-shot expected-goals estimate for shots that are on target.",
        "Football & metrics",
    ),
    (
        "YAML",
        "YAML Ain't Markup Language",
        "Human-readable configuration format used for app and model settings.",
        "Web & formats",
    ),
    (
        "ZSTD",
        "Zstandard",
        "Compression format used for local Parquet warehouse files.",
        "Data & storage",
    ),
    (
        "Club codes",
        "Club initials (for example, ARS or MCI)",
        "Club initials come from team reference data; codes are not a fixed abbreviation list.",
        "Football & metrics",
    ),
]

_CATEGORIES = [
    "All",
    "Football & metrics",
    "Positions",
    "Model & methods",
    "Pipeline & cloud",
    "Data & storage",
    "Web & formats",
]
_CATEGORY_COLORS = {
    "Football & metrics": "#1f4b64",
    "Positions": "#3d315f",
    "Model & methods": "#4c465a",
    "Pipeline & cloud": "#4b3263",
    "Data & storage": "#285544",
    "Web & formats": "#5c4327",
}


def _abbreviation_table(rows: list[tuple[str, str, str, str]]) -> str:
    rendered_rows = []
    for term, meaning, usage, category in rows:
        color = _CATEGORY_COLORS[category]
        rendered_rows.append(
            "<tr>"
            f'<td style="white-space:nowrap;"><span style="display:inline-block;padding:4px 9px;'
            f"border:1px solid #394150;border-radius:999px;background:#202632;"
            f'color:#f2f5f9;font-weight:700;">{html.escape(term)}</span></td>'
            f'<td style="min-width:190px;font-weight:600;">{html.escape(meaning)}</td>'
            f'<td style="min-width:330px;color:#c1c9d4;">{html.escape(usage)}</td>'
            f'<td style="white-space:nowrap;"><span style="display:inline-block;padding:3px 8px;'
            f'border-radius:999px;background:{color};color:#f5f7fa;font-size:11px;">'
            f"{html.escape(category)}</span></td>"
            "</tr>"
        )
    return (
        '<div style="overflow-x:auto;">'
        '<table style="width:100%;border-collapse:separate;border-spacing:0 4px;'
        'font-size:13px;color:#f2f5f9;">'
        '<thead><tr style="color:#aeb8c6;text-align:left;">'
        '<th style="padding:8px 10px;">Abbreviation</th>'
        '<th style="padding:8px 10px;">Meaning</th>'
        '<th style="padding:8px 10px;">How it appears in this project</th>'
        '<th style="padding:8px 10px;">Area</th>'
        f"</tr></thead><tbody>{''.join(rendered_rows)}</tbody></table></div>"
    )


def render_page() -> None:
    st.title("Glossary", icon=":material/menu_book:")
    st.markdown(
        "A guide to the football, model, data, and platform abbreviations used across shotlab."
    )

    filter_col, search_col = st.columns([3, 1], vertical_alignment="bottom")
    with filter_col:
        category = st.pills(
            "Browse by area",
            options=_CATEGORIES,
            selection_mode="single",
            default="All",
            key="glossary_category",
            width="stretch",
            wrap=True,
        )
    with search_col:
        query = (
            st.text_input(
                "Search terms",
                placeholder="Search...",
                key="glossary_search",
            )
            .strip()
            .casefold()
        )

    rows = [
        row
        for row in _ABBREVIATIONS
        if (category == "All" or row[3] == category)
        and (not query or any(query in value.casefold() for value in row))
    ]
    st.caption(f"{len(rows)} glossary entries")
    with st.container(border=True):
        st.markdown(_abbreviation_table(rows), unsafe_allow_html=True)

    with st.expander("Pipeline, data quality, and source notes", expanded=False):
        runs = fetch_pipeline_runs(limit=10)
        dq = fetch_latest_dq_results()
        counts = fetch_table_row_counts()

        c1, c2 = st.columns(2)
        with c1:
            st.subheader("Recent pipeline runs")
            if runs.empty:
                st.info("No pipeline runs recorded yet.")
            else:
                show_cols = [
                    column
                    for column in (
                        "run_id",
                        "season",
                        "status",
                        "shots_rows",
                        "fpl_rows",
                        "duration_seconds",
                        "finished_at",
                    )
                    if column in runs.columns
                ]
                st.dataframe(runs[show_cols], width="stretch", hide_index=True)

        with c2:
            st.subheader("Warehouse table row counts")
            if counts.empty:
                st.info("No warehouse tables built yet.")
            else:
                st.dataframe(counts, width="stretch", hide_index=True)

        st.subheader("Latest data quality checks")
        if dq.empty:
            st.info("No data quality results recorded yet.")
        else:
            show_dq = [
                column
                for column in ("check_name", "severity", "passed", "failed_count", "detail")
                if column in dq.columns
            ]
            st.dataframe(dq[show_dq], width="stretch", hide_index=True)

        st.subheader("Sources and methodology")
        st.markdown(
            """
            - **Shot map:** Shot coordinates, xG, body part, situation, and player minutes come
              from FotMob (Understat for 2022-25). Coordinates are normalized to a 120 x 80 yard
              pitch.
            - **Player similarity:** FPL-Core-Insights per-match statistics and the Official FPL
              API player master provide player features and metadata. The current model uses
              per-90 features, winsorized z-scores, 0-10 population-percentile group scores, and
              weighted full-vector cosine similarity.
            - **Licensing:** Upstream datasets are used for non-commercial research.
            """
        )


render_page()

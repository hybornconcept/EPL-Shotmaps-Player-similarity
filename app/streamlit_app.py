"""Streamlit entrypoint with st.navigation over Shot map, Player similarity, and Glossary."""

from __future__ import annotations

import sys
from pathlib import Path

import streamlit as st

_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(_ROOT), str(_ROOT / "src")):  # src/ fallback when shotlab is not pip-installed
    if _p not in sys.path:
        sys.path.insert(0, _p)

from app.data_access import fetch_has_data, fetch_pipeline_runs  # noqa: E402

st.set_page_config(
    page_title="shotlab · Premier League Analytics",
    page_icon="⚽",
    layout="wide",
    initial_sidebar_state="expanded",
)


def _render_footer() -> None:
    runs = fetch_pipeline_runs(limit=1)
    updated_txt = "Not yet run"
    if not runs.empty:
        ok_runs = runs.loc[runs["status"] == "success"]
        latest = ok_runs.iloc[0] if not ok_runs.empty else runs.iloc[0]
        updated_txt = f"Last updated: {str(latest['finished_at'])[:19]} UTC ({latest['status']})"

    st.divider()
    st.caption(
        f"{updated_txt} · Sources: FotMob (shots, xG & minutes; Understat for 2022-25), "
        "FPL-Core-Insights & Official FPL API (player stats). Non-commercial research use only."
    )


def main() -> None:
    if not fetch_has_data():
        st.title("shotlab · Premier League Analytics")
        st.warning(
            "No warehouse data found yet. Run `uv run shotlab demo` (sample data) or "
            "`uv run shotlab run` (live ETL), or check the BigQuery settings, then refresh."
        )
        return

    pages = [
        st.Page("views/shot_map.py", title="Shot map", icon="🎯", default=True),
        st.Page("views/player_similarity.py", title="Player similarity", icon="🧭"),
        st.Page("views/glossary.py", title="Glossary", icon="📖"),
    ]
    nav = st.navigation(pages)
    nav.run()
    _render_footer()


if __name__ == "__main__":
    main()

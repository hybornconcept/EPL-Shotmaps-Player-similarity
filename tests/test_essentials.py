"""Run-once essentials: club badges are fetched once, stored, and rendered by the viz layer."""

from __future__ import annotations

import base64
import io

import httpx
import matplotlib.pyplot as plt
import pandas as pd
import respx

from shotlab.extract import PoliteHttpClient
from shotlab.extract.essentials import PNG_MAGIC, fetch_team_logos
from shotlab.settings import IngestConfig, Settings
from shotlab.viz import logo_html, render_shotmap_figure

# 1x1 PNG so the tests need no image files
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


@respx.mock
def test_logos_fetched_once_and_cached(tmp_settings: Settings) -> None:
    boot = {
        "teams": [
            {"id": 1, "code": 3, "short_name": "ARS", "name": "Arsenal"},
            {"id": 2, "code": 99, "short_name": "ZZZ", "name": "Unmapped FC"},
        ],
        "elements": [],
    }
    (tmp_settings.raw_dir / "fpl_api" / str(tmp_settings.current_season)).mkdir(parents=True)
    (
        tmp_settings.raw_dir
        / "fpl_api"
        / str(tmp_settings.current_season)
        / "bootstrap_static.json"
    ).write_text(__import__("json").dumps(boot))
    badge = respx.get("https://resources.premierleague.com/premierleague/badges/100/t3.png").mock(
        return_value=httpx.Response(200, content=PNG)
    )
    http = PoliteHttpClient(IngestConfig(min_delay_seconds=0.0, max_retries=1, timeout_seconds=5.0))
    try:
        df = fetch_team_logos(tmp_settings, http)
        assert PNG.startswith(PNG_MAGIC)
        assert list(df["team_id"]) == ["arsenal"]  # unmapped club is skipped, not fatal
        assert (tmp_settings.warehouse_dir / "team_logos.parquet").exists()
        fetch_team_logos(tmp_settings, http)  # second run reads the cache
        assert badge.call_count == 1
    finally:
        http.close()


def test_logo_html_and_shotmap_fall_back_to_initials() -> None:
    b64 = base64.b64encode(PNG).decode()
    assert "data:image/png;base64" in logo_html("arsenal", "ARS", "#EF0107", {"arsenal": b64})
    assert "ARS" in logo_html("arsenal", "ARS", "#EF0107", {})  # no badge -> initials pill

    shots = pd.DataFrame(
        {
            "x_yards": [108.0],
            "y_yards": [40.0],
            "distance_yards": [12.0],
            "xg": [0.3],
            "is_goal": [True],
            "is_penalty": [False],
            "is_own_goal": [False],
            "body_part": ["Right Foot"],
        }
    )
    for logo in (b64, None):  # with and without a badge both render
        fig = render_shotmap_figure(
            shots, "Test Player", "Arsenal", "ARS", "#EF0107", "2026/27", 900, team_logo_b64=logo
        )
        buf = io.BytesIO()
        fig.savefig(buf, format="png")
        plt.close(fig)
        buf.seek(0)
        img = plt.imread(buf)
        h, w = img.shape[:2]
        corner = img[int(h * 0.06) : int(h * 0.12), int(w * 0.87) : int(w * 0.93), :3]
        assert corner.std() > 0  # badge (or initials pill) is actually drawn top right

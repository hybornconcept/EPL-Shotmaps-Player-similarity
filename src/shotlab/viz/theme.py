"""Theme tokens, badge helpers, and Matplotlib styling for shotlab."""

from __future__ import annotations

import html
import os
import tempfile
from pathlib import Path

# Ensure Matplotlib font cache works in restricted/sandbox environments
if "MPLCONFIGDIR" not in os.environ:
    home_mpl = Path.home() / ".matplotlib"
    try:
        home_mpl.mkdir(parents=True, exist_ok=True)
        probe = home_mpl / ".write_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
    except OSError:
        cache_dir = Path(tempfile.gettempdir()) / "shotlab_matplotlib"
        cache_dir.mkdir(parents=True, exist_ok=True)
        os.environ["MPLCONFIGDIR"] = str(cache_dir)

THEME: dict[str, str] = {
    "bg": "#0E1117",
    "surface": "#161B22",
    "surface_alt": "#1F2630",
    "border": "#30363D",
    "pitch_line": "#7D8590",
    "text": "#F0F6FC",
    "muted": "#8B949E",
    "goal_red": "#E63946",
    "goal_edge": "#FFB4A2",
    "miss_edge": "#A8B2BD",
    "accent": "#58A6FF",
    "delta_pos": "#3FB950",
    "delta_neg": "#F85149",
    "delta_neutral": "#8B949E",
}

FONT_FAMILY = "DejaVu Sans"


def contrast_text_color(hex_color: str) -> str:
    """Return dark or light text color with accessible contrast against hex_color."""
    cleaned = hex_color.strip().lstrip("#")
    if len(cleaned) != 6:
        return THEME["text"]
    try:
        r = int(cleaned[0:2], 16)
        g = int(cleaned[2:4], 16)
        b = int(cleaned[4:6], 16)
    except ValueError:
        return THEME["text"]
    luminance = (0.299 * r + 0.587 * g + 0.114 * b) / 255.0
    return "#0E1117" if luminance > 0.62 else "#F0F6FC"


def badge_html(initials: str, hex_color: str) -> str:
    """Render an inline HTML pill badge for a club's 3-letter initials."""
    safe_init = html.escape(initials[:4].upper())
    safe_bg = html.escape(hex_color)
    fg = contrast_text_color(hex_color)
    return (
        f'<span style="display:inline-block;padding:2px 8px;border-radius:4px;'
        f"background:{safe_bg};color:{fg};font-weight:700;font-size:11px;"
        f'letter-spacing:0.04em;">{safe_init}</span>'
    )


def logo_html(team_id: str, initials: str, color: str, logos: dict[str, str] | None) -> str:
    """Club badge image (base64 PNG from BigQuery) or, if missing, the coloured initials pill."""
    b64 = (logos or {}).get(team_id)
    if not b64:
        return badge_html(initials, color)
    return f'<img src="data:image/png;base64,{b64}" height="22" style="vertical-align:middle">'


def logo_array(b64: str | None):  # type: ignore[no-untyped-def]
    """Decode a base64 PNG into an image array for Matplotlib (None if no badge)."""
    if not b64:
        return None
    import base64
    import io

    import matplotlib.image as mpimg

    return mpimg.imread(io.BytesIO(base64.b64decode(b64)), format="png")


def apply_matplotlib_style() -> None:
    """Apply consistent dark theme defaults to Matplotlib rcParams."""
    import matplotlib.pyplot as plt

    plt.rcParams.update(
        {
            "figure.facecolor": THEME["bg"],
            "axes.facecolor": THEME["bg"],
            "savefig.facecolor": THEME["bg"],
            "text.color": THEME["text"],
            "axes.labelcolor": THEME["text"],
            "xtick.color": THEME["muted"],
            "ytick.color": THEME["muted"],
            "font.family": "sans-serif",
            "font.sans-serif": [FONT_FAMILY, "Arial", "Helvetica"],
            "font.size": 10,
        }
    )

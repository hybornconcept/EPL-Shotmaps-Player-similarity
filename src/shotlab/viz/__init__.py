"""Visualization helpers for shot maps and player similarity tables."""

from shotlab.viz.shotmap import render_shotmap_figure, xg_to_marker_size
from shotlab.viz.similarity_table import build_similarity_html, render_similarity_figure
from shotlab.viz.theme import THEME, badge_html, logo_array, logo_html

__all__ = [
    "THEME",
    "badge_html",
    "build_similarity_html",
    "logo_array",
    "logo_html",
    "render_shotmap_figure",
    "render_similarity_figure",
    "xg_to_marker_size",
]

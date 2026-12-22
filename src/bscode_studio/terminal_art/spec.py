"""Shared geometry, limits and the error type of the terminal art line."""

from __future__ import annotations

W, H, FPS = 1080, 1920, 30
CELL_W, CELL_H = 9, 12  # one character on the 1080 px canvas
COLS, ROWS = 120, 103
ART_W, ART_H = COLS * CELL_W, ROWS * CELL_H  # 1080 x 1236, on top of the canvas
SAMPLE = 2  # reference pixels kept per cell side

MIN_SECONDS, MAX_SECONDS = 8.0, 15.0
SEARCH_SECONDS = 20.0  # how much of a clip is searched for a good loop
FADE_SECONDS = 0.6  # crossfade that hides the seam
STEP = 3  # loop lengths are multiples of 3 frames (0.1 s), so SECONDS reads well on screen
NAME = "bscode.dev"


class TerminalArtError(Exception):
    """The reference, link, audio or script cannot be used. Messages are shown in the panel."""

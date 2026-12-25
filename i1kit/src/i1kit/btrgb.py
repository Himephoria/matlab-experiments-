"""Exchange with Beyond RGB (checked against its 2.5.1 source).

Reference data: one column per patch, header `<column id>:<row number>`, listed
column by column (A:1, A:2, ..., B:1, ...); 36 rows, 380-730 nm at 10 nm; values 0..1.
Beyond RGB counts columns by the text before the colon.

Camera signals: its `BeyondRGB_M_color_*.csv` report ends with a `color_patch_avgs`
block of 6 rows (light 1 R,G,B then light 2 R,G,B), patches row by row. These are
flat-fielded values, so each light and channel carries its own unknown scale."""

from __future__ import annotations

import csv
from pathlib import Path

import numpy as np

from . import spectrum


def _col_id(i: int) -> str:
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def write_reference(path: Path, wl: np.ndarray, refl: np.ndarray, positions: list[list[int]],
                    rows: int, cols: int) -> None:
    """refl[i] belongs to the patch at positions[i] = [row, col] (0-based)."""
    grid = {tuple(p): spectrum.resample(wl, r, spectrum.GRID_10NM) for p, r in zip(positions, refl)}
    if len(grid) != rows * cols:
        raise ValueError(f"chart has {len(grid)} patches, not {rows} x {cols}")
    order = [(r, c) for c in range(cols) for r in range(rows)]
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Wavelength (nm)", *(f"{_col_id(c)}:{r + 1}" for r, c in order)])
        for i, x in enumerate(spectrum.GRID_10NM):
            w.writerow([int(x), *(f"{grid[p][i]:.4f}" for p in order)])


def read_patch_avgs(path: Path) -> np.ndarray:
    """Return signals[2 lights, patches (row-major), 3 channels]."""
    lines = Path(path).read_text().splitlines()
    start = next((i for i, l in enumerate(lines) if "color_patch_avgs" in l), None)
    if start is None:
        raise ValueError(f"{path}: no color_patch_avgs block")
    rows = []
    for line in lines[start + 1:]:
        cells = [c for c in line.split(",") if c.strip()]
        if not cells:
            break
        rows.append([float(c) for c in cells])
    if len(rows) != 6:
        raise ValueError(f"{path}: expected 6 rows of patch averages, found {len(rows)}")
    return np.array(rows).reshape(2, 3, -1).transpose(0, 2, 1)

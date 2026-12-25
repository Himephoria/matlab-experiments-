"""Spectra on a wavelength grid: resampling, CSV storage, and the colorimetry a
light needs (chromaticity, CCT, Duv)."""

from __future__ import annotations

import csv
from pathlib import Path

import numpy as np

from . import cie1931

GRID_10NM = np.arange(380.0, 731.0, 10.0)


def resample(wl: np.ndarray, values: np.ndarray, grid: np.ndarray) -> np.ndarray:
    """Linear interpolation onto `grid`. `values` may be 1-D or (n, len(wl))."""
    values = np.asarray(values, dtype=float)
    if values.ndim == 1:
        return np.interp(grid, wl, values)
    return np.array([np.interp(grid, wl, v) for v in values])


def write_table(path: Path, wl: np.ndarray, columns: dict[str, np.ndarray]) -> None:
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["wavelength_nm", *columns])
        for i, x in enumerate(wl):
            w.writerow([f"{x:g}", *(f"{v[i]:.6g}" for v in columns.values())])


def read_table(path: Path) -> tuple[np.ndarray, dict[str, np.ndarray]]:
    with open(path, newline="") as f:
        rows = list(csv.reader(f))
    data = np.array([[float(x) for x in r] for r in rows[1:] if r])
    return data[:, 0], {name: data[:, i] for i, name in enumerate(rows[0][1:], 1)}


def xyz(wl: np.ndarray, spd: np.ndarray) -> np.ndarray:
    cmf = np.array([cie1931.XBAR, cie1931.YBAR, cie1931.ZBAR])
    return resample(np.array(cie1931.WAVELENGTHS, float), cmf, wl) @ spd


def _uv(wl: np.ndarray, spd: np.ndarray) -> np.ndarray:
    X, Y, Z = xyz(wl, spd)
    d = X + 15 * Y + 3 * Z
    return np.array([4 * X / d, 6 * Y / d])  # CIE 1960 UCS


def _planck(wl: np.ndarray, t: float) -> np.ndarray:
    m = wl * 1e-9
    return 1.0 / (m**5 * np.expm1(1.438777e-2 / (m * t)))


def cct_duv(wl: np.ndarray, spd: np.ndarray) -> tuple[float, float]:
    """Correlated colour temperature and Duv (positive = above the Planckian locus,
    i.e. greenish). Both the source and the locus are integrated over the measured
    range only (380-730 nm), which is what the instrument can see."""
    uv = _uv(wl, spd)

    def dist(logt: float) -> float:
        return float(np.hypot(*(uv - _uv(wl, _planck(wl, np.exp(logt))))))

    lo, hi = np.log(1000.0), np.log(25000.0)
    grid = np.linspace(lo, hi, 200)
    best = grid[int(np.argmin([dist(g) for g in grid]))]
    step = grid[1] - grid[0]
    a, b = best - step, best + step
    for _ in range(60):  # golden-section refinement
        c, d = b - 0.618 * (b - a), a + 0.618 * (b - a)
        if dist(c) < dist(d):
            b = d
        else:
            a = c
    t = float(np.exp((a + b) / 2))
    locus = _uv(wl, _planck(wl, t))
    return t, float(np.hypot(*(uv - locus)) * np.sign(uv[1] - locus[1]))


def describe_light(wl: np.ndarray, spd: np.ndarray) -> dict[str, float]:
    X, Y, Z = xyz(wl, spd)
    t, duv = cct_duv(wl, spd)
    return {"x": X / (X + Y + Z), "y": Y / (X + Y + Z), "cct_K": t, "duv": duv,
            "peak_nm": float(wl[int(np.argmax(spd))])}

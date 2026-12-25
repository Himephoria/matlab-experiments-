"""Read the CGATS-style files ArgyllCMS writes (.ti3 from chartread, .sp from spotread)
and write the .ti2 chart definition chartread reads."""

from __future__ import annotations

import shlex
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np


@dataclass
class Cgats:
    keywords: dict[str, str] = field(default_factory=dict)
    fields: list[str] = field(default_factory=list)
    rows: list[list[str]] = field(default_factory=list)

    def column(self, name: str) -> list[str]:
        i = self.fields.index(name)
        return [r[i] for r in self.rows]


def parse(text: str) -> Cgats:
    """Parse the first table of a CGATS file."""
    out = Cgats()
    section = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line == "BEGIN_DATA_FORMAT":
            section = "format"
        elif line == "END_DATA_FORMAT":
            section = None
        elif line == "BEGIN_DATA":
            section = "data"
        elif line == "END_DATA":
            break
        elif section == "format":
            out.fields += line.split()
        elif section == "data":
            out.rows.append(shlex.split(line))
        else:
            parts = shlex.split(line)
            if len(parts) >= 2 and parts[0] != "KEYWORD":
                out.keywords[parts[0]] = parts[1]
    return out


def spectra(c: Cgats) -> tuple[np.ndarray, np.ndarray]:
    """Return (wavelengths, values) with one row of values per data set, as written
    in the file (percent for chartread reflectance, see SPECTRAL_NORM for .sp)."""
    bands = int(c.keywords["SPECTRAL_BANDS"])
    wl = np.linspace(float(c.keywords["SPECTRAL_START_NM"]),
                     float(c.keywords["SPECTRAL_END_NM"]), bands)
    idx = [i for i, f in enumerate(c.fields) if f.startswith("SPEC_")]
    if len(idx) != bands:
        raise ValueError(f"file declares {bands} bands but has {len(idx)} SPEC_ fields")
    values = np.array([[float(r[i]) for i in idx] for r in c.rows])
    return wl, values


def read_sp(path: Path) -> tuple[np.ndarray, np.ndarray]:
    """Read one spectrum saved by `spotread -O file.sp`. Values are divided by
    SPECTRAL_NORM, so reflectance and transmittance come out as 0..1."""
    c = parse(Path(path).read_text())
    wl, values = spectra(c)
    if len(values) != 1:
        raise ValueError(f"{path}: expected one spectrum, found {len(values)}")
    return wl, values[0] / float(c.keywords.get("SPECTRAL_NORM", "1"))


def read_ti3(path: Path) -> tuple[np.ndarray, list[str], np.ndarray]:
    """Read a chartread result: (wavelengths, SAMPLE_LOC labels, reflectance 0..1),
    rows in SAMPLE_ID order."""
    c = parse(Path(path).read_text())
    wl, values = spectra(c)
    order = np.argsort([int(x) for x in c.column("SAMPLE_ID")])
    labels = [c.column("SAMPLE_LOC")[i] for i in order]
    return wl, labels, values[order] / 100.0


def write_ti2(path: Path, labels: list[str], originator: str, instrument: str) -> None:
    """Write a hand-built chart definition for patch-by-patch reading (chartread -p).
    Expected values are placeholders (XYZ 30, RGB 50): no reference value goes in."""
    n = len(labels)
    lines = [
        "CTI2   ", "",
        'DESCRIPTOR "Argyll Calibration Target chart information 2"',
        f'ORIGINATOR "{originator}"',
        'KEYWORD "TARGET_INSTRUMENT"',
        f'TARGET_INSTRUMENT   "{instrument}"', "",
        'COLOR_REP   "RGB"',
        f"STEPS_IN_PASS   {n}",
        "PASSES_IN_STRIPS2   1",
        'STRIP_INDEX_PATTERN "A-Z, A-Z"',
        'PATCH_INDEX_PATTERN "0-9,@-9,@-9;1-999"',
        'INDEX_ORDER "STRIP_THEN_PATCH"', "",
        "NUMBER_OF_FIELDS 8",
        "BEGIN_DATA_FORMAT",
        "SAMPLE_ID SAMPLE_LOC XYZ_X XYZ_Y XYZ_Z RGB_R RGB_G RGB_B",
        "END_DATA_FORMAT", "",
        f"NUMBER_OF_SETS {n}",
        "BEGIN_DATA",
    ]
    for i, label in enumerate(labels, 1):
        lines.append(f'{i} "{label}" 30.0000 30.0000 30.0000 50.0000 50.0000 50.0000')
    lines.append("END_DATA")
    Path(path).write_text("\n".join(lines) + "\n")

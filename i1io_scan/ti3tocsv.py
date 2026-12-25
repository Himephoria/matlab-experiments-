#!/usr/bin/env python3
"""Argyll / ChromIQ .ti3 readings -> one CSV of reflectance spectra.

    python ti3tocsv.py <file.ti3 or folder of row files> -o readings.csv [--layout x.i1io.json]

Reflectance is written as a fraction (0-1) per wavelength. Wavelengths come from the
SPECTRAL_BANDS / SPECTRAL_START_NM / SPECTRAL_END_NM header lines, because the SPEC_nnn column
names are rounded in high-resolution mode. With --layout each row also gets the position of
the reading on the table in mm (x to the right, y towards the front). If a name was read more
than once, the last reading in file order is kept and the count is given in column n_read.
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path


def read_ti3(path):
    """Return (wavelengths, {loc: {"xyz": (...), "spec": [...]}} in file order)."""
    lines = Path(path).read_text(encoding="latin-1").splitlines()
    head = {}
    for line in lines:
        parts = line.split(None, 1)
        if len(parts) == 2 and parts[0].startswith("SPECTRAL_"):
            head[parts[0]] = float(parts[1].strip('"'))
    fields = lines[lines.index("BEGIN_DATA_FORMAT") + 1].split()
    spec = [i for i, f in enumerate(fields) if f.startswith("SPEC_")]
    if not spec:
        raise SystemExit(f"{path}: no spectral columns")
    n = int(head.get("SPECTRAL_BANDS", len(spec)))
    if n != len(spec):
        raise SystemExit(f"{path}: header says {n} bands, table has {len(spec)}")
    lo = head.get("SPECTRAL_START_NM", float(fields[spec[0]][5:]))
    hi = head.get("SPECTRAL_END_NM", float(fields[spec[-1]][5:]))
    wl = [round(lo + (hi - lo) * i / (n - 1), 3) for i in range(n)]
    out = []
    for line in lines[lines.index("BEGIN_DATA") + 1:]:
        if line.startswith("END_DATA"):
            break
        t = line.split()
        if len(t) < len(fields):
            continue
        row = dict(zip(fields, t))
        xyz = tuple(float(row[k]) for k in ("XYZ_X", "XYZ_Y", "XYZ_Z")) if "XYZ_Y" in row else None
        out.append((row["SAMPLE_LOC"].strip('"'), xyz, [float(t[i]) / 100.0 for i in spec]))
    return wl, out


def positions(layout):
    doc = json.loads(Path(layout).read_text(encoding="utf-8"))
    width = doc["paper_mm"][1]
    return {q["loc"]: (round(width - q["centre_mm"][1], 2), q["centre_mm"][0])
            for pg in doc["pages"] for s in pg["strips"] for q in s["patches"]}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("source")
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--layout")
    a = ap.parse_args(argv)
    src = Path(a.source)
    files = sorted(src.rglob("*.ti3")) if src.is_dir() else [src]
    if not files:
        raise SystemExit(f"no .ti3 files in {src}")
    wl, rows, count = None, {}, {}
    for f in files:
        w, data = read_ti3(f)
        if wl is not None and w != wl:
            raise SystemExit(f"{f}: wavelengths differ from the other files")
        wl = w
        for loc, xyz, spec in data:
            rows[loc] = (xyz, spec, f.name)
            count[loc] = count.get(loc, 0) + 1
    pos = positions(a.layout) if a.layout else {}
    with open(a.out, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["name", "x_mm", "y_mm", "n_read", "source", "X", "Y", "Z"]
                   + [f"R_{v:g}" for v in wl])
        for loc, (xyz, spec, name) in rows.items():
            x, y = pos.get(loc, ("", ""))
            w.writerow([loc, x, y, count[loc], name] + list(xyz or ("", "", ""))
                       + [f"{v:.5f}" for v in spec])
    print(f"{len(rows)} readings, {len(wl)} bands {wl[0]:g}-{wl[-1]:g} nm -> {a.out}")


if __name__ == "__main__":
    main()

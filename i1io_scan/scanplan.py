#!/usr/bin/env python3
"""Grid scan plan for an X-Rite i1iO 2 table driven by ChromIQ: no chart layout needed.

Writes <stem>.i1io.json and <stem>.ti2 for a rectangle scanned on an even grid, so that any
flat chart can be read as a map of spectra and the patches found in the data afterwards.

    python scanplan.py --rect 180 120 --step 5 -o out --stem utt_left

--rect WIDTH DEPTH   the rectangle in mm, as measured on the chart between three points you
                     can aim at exactly: its back-left, front-left and front-right corners
                     (e.g. three corners of a printed frame). WIDTH runs left-right.
--step MM            grid spacing (one value, or two: across the table, towards the front)
--inset MM           keep the grid this far inside the rectangle (default 0: points on the edge)

Point names are r<row>c<column>, row 1 at the back, column 1 at the left. Each reading is the
average over the instrument's 4.5 mm aperture (more when the head is lifted), so steps much
below 2 mm add little. NOT YET TRIED ON A REAL TABLE. Side-file rules: see gt2i1io.py.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import gt2i1io as g

SECONDS_PER_POINT, SECONDS_PER_ROW = 3.0, 10.0      # ChromIQ's figures for an original i1Pro
MARGIN = 3.0


def plan(width, depth, step_x, step_y, inset=0.0):
    """Return (side-file dict, list of points). Table mm: tx to the right, ty to the front."""
    if not (0 < width <= g.TABLE_ALONG_MM - 2 * MARGIN and 0 < depth <= g.TABLE_ACROSS_MM - 2 * MARGIN):
        raise SystemExit(f"the rectangle must be at most {g.TABLE_ALONG_MM - 2 * MARGIN:.0f} x "
                         f"{g.TABLE_ACROSS_MM - 2 * MARGIN:.0f} mm (width x depth)")
    if min(step_x, step_y) < 0.5:
        raise SystemExit("--step below 0.5 mm is finer than the table can usefully place")
    nx = int(math.floor((width - 2 * inset) / step_x + 1e-6)) + 1
    ny = int(math.floor((depth - 2 * inset) / step_y + 1e-6)) + 1
    page_w, page_d = width + 2 * MARGIN, depth + 2 * MARGIN

    def page(tx, ty):                        # ChromIQ: table = (paper_h - page_y, page_x)
        return [round(ty, 2), round(page_w - tx, 2)]

    points, strips = [], []
    for r in range(ny):
        ty = MARGIN + inset + r * step_y
        row = [{"name": f"r{r + 1}c{c + 1}", "tx": MARGIN + inset + c * step_x, "ty": ty,
                "row": r + 1, "col": c + 1} for c in range(nx)]
        points += row
        for i in range(0, nx, g.MAX_PER_STRIP):
            part = row[i:i + g.MAX_PER_STRIP]
            ys = [page(p["tx"], ty)[1] for p in part]
            strips.append({"x_mm": round(ty, 2),
                           "run_mm": [round(max(0.0, min(ys) - step_x / 2), 2),
                                      round(min(page_w, max(ys) + step_x / 2), 2)],
                           "patches": [{"loc": p["name"], "sample_id": 0, "centre_mm": page(p["tx"], ty)}
                                       for p in part]})
    for i, p in enumerate(points, 1):
        p["id"] = i
    ids = {p["name"]: p["id"] for p in points}
    for s in strips:
        for q in s["patches"]:
            q["sample_id"] = ids[q["loc"]]
    pages = [strips[i:i + g.MAX_STRIPS] for i in range(0, len(strips), g.MAX_STRIPS)]
    if any(sum(len(s["patches"]) for s in pg) > g.MAX_PER_PAGE for pg in pages):
        raise SystemExit("too many points for one page; use a larger --step")
    corners = (("top-left", MARGIN, MARGIN), ("bottom-left", MARGIN, MARGIN + depth),
               ("bottom-right", MARGIN + width, MARGIN + depth))
    aims = [{"number": n + 1, "corner_on_table": c, "target": "bracket", "patch": None,
             "page_mm": page(tx, ty)} for n, (c, tx, ty) in enumerate(corners)]
    doc = {"schema": 1, "instrument": "X-Rite i1iO", "table_model": "i1iO 2",
           "head_model": "i1Pro 2", "paper_mm": [round(page_d, 2), round(page_w, 2)],
           "orientation": "chart lies on the table as you read it: top edge at the back",
           "patch_mm": [round(step_y, 2), round(step_x, 2)], "page_count": len(pages),
           "pages": [{"page": n + 1, "aim_points": aims, "strips": pg} for n, pg in enumerate(pages)],
           "scan_grid": {"rect_mm": [width, depth], "step_mm": [step_x, step_y], "inset_mm": inset,
                         "columns": nx, "rows": ny},
           "made_by": "scanplan.py (not a ChromIQ layout)"}
    return doc, points


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--rect", nargs=2, type=float, required=True, metavar=("WIDTH", "DEPTH"))
    ap.add_argument("--step", nargs="+", type=float, required=True)
    ap.add_argument("--inset", type=float, default=0.0)
    ap.add_argument("--window-min", type=float, default=30.0,
                    help="minutes one instrument calibration lasts (original i1Pro: 30)")
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--stem", default="scan")
    a = ap.parse_args(argv)
    sx, sy = (a.step * 2)[:2]
    doc, points = plan(a.rect[0], a.rect[1], sx, sy, a.inset)
    for p in points:
        p["lab"] = None
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{a.stem}.i1io.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    g.write_ti2(out / f"{a.stem}.ti2", points, doc["paper_mm"][1], doc["paper_mm"][0], False)
    grid = doc["scan_grid"]
    rows = sum(len(pg["strips"]) for pg in doc["pages"])
    minutes = (len(points) * SECONDS_PER_POINT + rows * SECONDS_PER_ROW) / 60
    per_window = int(((a.window_min - 2) * 60) / (SECONDS_PER_POINT + SECONDS_PER_ROW / grid["columns"]))
    print(f"{grid['columns']} x {grid['rows']} = {len(points)} points, about {minutes:.0f} min; "
          f"one {a.window_min:.0f}-minute calibration covers about {per_window} points, so "
          f"{math.ceil(len(points) / per_window)} calibration(s)")
    if len(doc["pages"]) > 1:
        print(f"more than {g.MAX_STRIPS} rows: split over {len(doc['pages'])} pages; ChromIQ "
              "asks for the three aims again on each page", file=sys.stderr)
    print("aim at, in this order: back-left, front-left, front-right corner of the rectangle")
    print(f"wrote {out / (a.stem + '.i1io.json')} and {out / (a.stem + '.ti2')}")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Golden Thread profile .ini  ->  chart files for reading on an X-Rite i1iO 2 table with ChromIQ.

Reads the patch layout that ships with Golden Thread NXT (the [ROI Parameters] section of a
profile .ini) and writes the two files ChromIQ needs to read a chart patch by patch:
    <stem>.i1io.json   patch centres in mm ("side file")
    <stem>.ti2         patch names (and nominal colours when the .ini has them)

This script only writes input files for ChromIQ; it contains no ChromIQ code.
NOT YET TRIED ON A REAL TABLE.  Standard library only, Python >= 3.10.

    python gt2i1io.py inspect "Oversize Items.ini"
    python gt2i1io.py convert "Oversize Items.ini" -o out --stem ngtv2 \
        --span A0 M0 180.0 --span A0 A9 135.0

--span NAME1 NAME2 MM is a ruler measurement, centre to centre, between two patches: give one
along a row and one along a column.  The .ini holds positions only as fractions of an
unspecified frame, so the scale has to come from the chart itself.

Rules of the side file, as read from the ChromIQ source (commit 4236851):
  - page point (x, y) -> table point (paper_h - y, x)          workflow/i1io/table/scan.py:348
  - exactly three aim points, order top-left, bottom-left,
    bottom-right as seen on the table; target "bracket"         table/job.py:2455, scan.py:384
  - aimed corner must be 90 +/- 1 degree                        table/geometry.py:602
  - page at most 230 x 320 mm, everything on the page           workflow/i1io/pieces.py:400
  - at most 49 patches per strip, 37 strips, 1813 per page      table/caps.py:61
  - patch names at most 15 bytes                                layout_engine/alphix.py:543
"""
from __future__ import annotations

import argparse
import json
import math
import re
import statistics
import sys
import time
from pathlib import Path

TABLE_ACROSS_MM, TABLE_ALONG_MM = 230.0, 320.0   # depth (front-back), width (left-right)
MAX_PER_STRIP, MAX_STRIPS, MAX_PER_PAGE = 49, 37, 1813
PITCH_REFUSE_MM, PITCH_WARN_MM = 5.5, 7.0
D50 = (96.42, 100.0, 82.49)


# ---------------------------------------------------------------- reading the .ini

def read_ini(path):
    """Return (patches, header).  patches: list of dict(name, x, y, lab) in file order."""
    text = Path(path).read_bytes().decode("utf-8-sig", errors="replace")
    section, sections = None, {}
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip()
            sections.setdefault(section, [])
        elif "=" in line and section is not None:
            key, value = line.split("=", 1)
            sections[section].append((key.strip(), value.strip().strip('"')))
    roi = sections.get("ROI Parameters")
    if roi is None:
        raise SystemExit(f"{path}: no [ROI Parameters] section; is this a Golden Thread profile?")
    header, centres = {}, {}
    for key, value in roi:
        m = re.fullmatch(r"RGB_ROI_(\d+)", key)
        if m:
            parts = value.split(",")
            centres[int(m.group(1))] = (float(parts[0]), float(parts[1]))
        elif key in ("Height", "Width", "Circle_Diameter"):
            header[key] = float(value)
    labs = []
    for key, value in sections.get("CIELab Values", []):
        m = re.fullmatch(r"Patch[_ ](\w+)", key)
        if m:
            f = [float(v) for v in value.split(",")[:3]]
            labs.append((m.group(1), tuple(f) if len(f) == 3 else None))
    numbers = sorted(centres)
    if not numbers:
        raise SystemExit(f"{path}: no RGB_ROI_n entries")
    if labs and len(labs) != len(numbers):
        print(f"note: {len(numbers)} patch positions but {len(labs)} names in [CIELab Values]; "
              "using numbers as names", file=sys.stderr)
        labs = []
    patches = []
    for i, n in enumerate(numbers):
        name, lab = labs[i] if labs else (str(n), None)
        patches.append({"name": name, "x": centres[n][0], "y": centres[n][1], "lab": lab})
    names = [p["name"] for p in patches]
    if len(set(names)) != len(names):
        raise SystemExit(f"{path}: patch names are not unique")
    return patches, header


def detect_convention(patches):
    """The .ini files use three ways of writing a position; tell them apart from the values."""
    vals = sorted(abs(v) for p in patches for v in (p["x"], p["y"]))
    typical = vals[int(0.9 * (len(vals) - 1))]          # ignores a few broken entries
    if all(p["x"] >= 0 and p["y"] >= 0 for p in patches) and typical <= 1.0:
        return "fraction from top-left"
    return "centred percent" if typical > 1.5 else "centred fraction"


def to_unit_frame(patches, convention):
    """Add u, v: position as a fraction of the frame, u left to right, v top to bottom."""
    for p in patches:
        if convention == "fraction from top-left":
            p["u"], p["v"] = p["x"], p["y"]
        elif convention == "centred fraction":
            p["u"], p["v"] = p["x"] + 0.5, p["y"] + 0.5
        else:
            p["u"], p["v"] = p["x"] / 100.0 + 0.5, p["y"] / 100.0 + 0.5


# ---------------------------------------------------------------- rows and columns

def _cluster(values, tol):
    """Group sorted 1-D values; a gap above tol starts a new group. Returns index per value."""
    order = sorted(range(len(values)), key=values.__getitem__)
    idx, group = [0] * len(values), 0
    for a, b in zip(order, order[1:]):
        if values[b] - values[a] > tol:
            group += 1
        idx[b] = group
    return idx


def assign_lattice(patches):
    """Give every patch a row and a column index.

    From the names when they all read letter(s)+number (letter = column, number = row), else by
    clustering the positions.  Returns the list of (kind, index, position) lattice lines."""
    named = [re.fullmatch(r"([A-Za-z]+)(\d+)", p["name"]) for p in patches]
    if all(named):
        cols = sorted({m.group(1).upper() for m in named}, key=lambda s: (len(s), s))
        rows = sorted({int(m.group(2)) for m in named})
        for p, m in zip(patches, named):
            p["col"], p["row"] = cols.index(m.group(1).upper()), rows.index(int(m.group(2)))
    else:
        for axis, key in (("u", "col"), ("v", "row")):
            vals = [p[axis] for p in patches]
            uniq = sorted(set(round(v, 4) for v in vals))
            gaps = [b - a for a, b in zip(uniq, uniq[1:])]
            tol = 0.35 * statistics.median(gaps) if gaps else 1.0
            for p, i in zip(patches, _cluster(vals, tol)):
                p[key] = i
    for axis, key in (("u", "col"), ("v", "row")):
        lines = {}
        for p in patches:
            lines.setdefault(p[key], []).append(p[axis])
        centre = {k: statistics.median(v) for k, v in lines.items()}
        ks = sorted(centre)
        steps = [centre[b] - centre[a] for a, b in zip(ks, ks[1:]) if centre[b] > centre[a]]
        pitch = statistics.median(steps) if steps else 1.0
        for p in patches:
            p[key + "_pos"] = centre[p[key]]
            p[key + "_off"] = abs(p[axis] - centre[p[key]]) > 0.25 * pitch
        yield key, centre, pitch


def check_layout(patches):
    """Print what looks wrong; return the patches that sit off their row or column."""
    info = dict((k, (c, pitch)) for k, c, pitch in assign_lattice(patches))
    flagged = [p for p in patches if p["row_off"] or p["col_off"]
               or not (0 <= p["u"] <= 1 and 0 <= p["v"] <= 1)]
    return info, flagged


def regular_fit(centre):
    """Straight-line positions for lattice lines (median slope), for a chart known to be regular."""
    ks = sorted(centre)
    slopes = [(centre[b] - centre[a]) / (b - a) for i, a in enumerate(ks) for b in ks[i + 1:]]
    slope = statistics.median(slopes)
    offset = statistics.median(centre[k] - slope * k for k in ks)
    return {k: offset + slope * k for k in ks}


# ---------------------------------------------------------------- millimetres

def scale_from_spans(patches, spans, frame_mm):
    """mm per unit of u and of v."""
    if frame_mm:
        return float(frame_mm[0]), float(frame_mm[1])
    by = {p["name"].upper(): p for p in patches}
    su = sv = None
    for a, b, mm in spans or []:
        try:
            pa, pb = by[a.upper()], by[b.upper()]
        except KeyError as e:
            raise SystemExit(f"--span: no patch named {e.args[0]}")
        du, dv = abs(pa["u"] - pb["u"]), abs(pa["v"] - pb["v"])
        if du > 10 * dv and du > 0:
            su = float(mm) / du
        elif dv > 10 * du and dv > 0:
            sv = float(mm) / dv
        else:
            raise SystemExit(f"--span {a} {b}: the two patches must share a row or a column")
    if su is None or sv is None:
        raise SystemExit("need the size in mm: give --span twice (once along a row, once along "
                         "a column), or --frame-mm WIDTH HEIGHT")
    return su, sv


# ---------------------------------------------------------------- side file

def build_side_file(patches, su, sv, margin=10.0, patch_mm=None, aim=None, force=False):
    """patches need u, v.  Chart lies on the table as you read it: top at the back, left at left."""
    u0, v0 = min(p["u"] for p in patches), min(p["v"] for p in patches)
    for p in patches:                       # tx to the right, ty towards the front, in mm
        p["tx"] = (p["u"] - u0) * su + margin
        p["ty"] = (p["v"] - v0) * sv + margin
    width = max(p["tx"] for p in patches) + margin      # left-right on the table
    depth = max(p["ty"] for p in patches) + margin      # back-front on the table
    if width > TABLE_ALONG_MM or depth > TABLE_ACROSS_MM:
        raise SystemExit(f"patch area {width - 2 * margin:.0f} x {depth - 2 * margin:.0f} mm "
                         f"(+{margin:.0f} mm margin) does not fit the table's "
                         f"{TABLE_ALONG_MM:.0f} x {TABLE_ACROSS_MM:.0f} mm; "
                         "it would have to be read in parts, which this script cannot do yet")
    near = min(math.dist((a["tx"], a["ty"]), (b["tx"], b["ty"]))
               for i, a in enumerate(patches) for b in patches[i + 1:])
    if near < PITCH_REFUSE_MM and not force:
        raise SystemExit(f"closest patch centres are {near:.1f} mm apart; below "
                         f"{PITCH_REFUSE_MM} mm the 4.5 mm aperture cannot be placed reliably "
                         "(--force to write the files anyway)")
    if near < PITCH_WARN_MM:
        print(f"warning: closest patch centres are only {near:.1f} mm apart", file=sys.stderr)
    size = patch_mm or round(0.8 * near, 1)

    def page(p):                            # scan.py:348 inverted: page = (ty, width - tx)
        return [round(p["ty"], 2), round(width - p["tx"], 2)]

    rows = {}
    for p in patches:
        rows.setdefault(round(p["ty"], 0), []).append(p)
    strips = []
    for key in sorted(rows):
        line = sorted(rows[key], key=lambda p: p["tx"])
        for i in range(0, len(line), MAX_PER_STRIP):
            part = line[i:i + MAX_PER_STRIP]
            ys = [page(p)[1] for p in part]
            strips.append({
                "x_mm": round(statistics.mean(p["ty"] for p in part), 2),
                "run_mm": [round(max(0.0, min(ys) - size / 2), 2),
                           round(min(width, max(ys) + size / 2), 2)],
                "patches": [{"loc": p["name"], "sample_id": p["id"], "centre_mm": page(p)}
                            for p in part]})
    if len(strips) > MAX_STRIPS or len(patches) > MAX_PER_PAGE:
        raise SystemExit(f"{len(strips)} rows / {len(patches)} patches is more than one page "
                         f"may hold ({MAX_STRIPS} / {MAX_PER_PAGE})")
    aims = pick_aims(patches, aim)
    corners = ("top-left", "bottom-left", "bottom-right")
    doc = {
        "schema": 1, "instrument": "X-Rite i1iO", "table_model": "i1iO 2",
        "head_model": "i1Pro 2",
        "paper_mm": [round(depth, 2), round(width, 2)],
        "orientation": "chart lies on the table as you read it: its top edge at the back, "
                       "its left edge at the left",
        "patch_mm": [size, size],
        "page_count": 1,
        "pages": [{"page": 1,
                   "aim_points": [{"number": n + 1, "corner_on_table": c, "target": "bracket",
                                   "patch": None, "page_mm": page(p),
                                   "note": f"centre of patch {p['name']}"}
                                  for n, (c, p) in enumerate(zip(corners, aims))],
                   "strips": strips}],
        "made_by": "gt2i1io.py (not a ChromIQ layout)",
    }
    return doc, aims, near


def pick_aims(patches, names):
    """Three patch centres forming a right angle: top-left, bottom-left, bottom-right."""
    if names:
        by = {p["name"].upper(): p for p in patches}
        try:
            a = [by[n.upper()] for n in names]
        except KeyError as e:
            raise SystemExit(f"--aim: no patch named {e.args[0]}")
    else:
        best, a = 0.0, None
        for p2 in patches:
            above = [p for p in patches if abs(p["tx"] - p2["tx"]) < 0.3 and p["ty"] < p2["ty"]]
            right = [p for p in patches if abs(p["ty"] - p2["ty"]) < 0.3 and p["tx"] > p2["tx"]]
            if above and right:
                p1 = min(above, key=lambda p: p["ty"])
                p3 = max(right, key=lambda p: p["tx"])
                score = (p2["ty"] - p1["ty"]) * (p3["tx"] - p2["tx"])
                if score > best:
                    best, a = score, [p1, p2, p3]
        if a is None:
            raise SystemExit("no three patches form a right angle; name them with --aim")
    (x1, y1), (x2, y2), (x3, y3) = [(p["tx"], p["ty"]) for p in a]
    v1, v3 = (x1 - x2, y1 - y2), (x3 - x2, y3 - y2)
    n1, n3 = math.hypot(*v1), math.hypot(*v3)
    if min(n1, n3) < 20:
        raise SystemExit("aim patches are less than 20 mm apart; choose others with --aim")
    angle = math.degrees(math.acos((v1[0] * v3[0] + v1[1] * v3[1]) / (n1 * n3)))
    if abs(angle - 90) > 0.5 or not (y1 < y2 and x3 > x2):
        raise SystemExit(f"aim patches {[p['name'] for p in a]} do not form a right angle in "
                         f"the order top-left, bottom-left, bottom-right ({angle:.2f} deg)")
    return a


# ---------------------------------------------------------------- .ti2

def lab_to_xyz(lab):
    L, a, b = lab
    fy = (L + 16) / 116
    f = (fy + a / 500, fy, fy - b / 200)
    return tuple(w * (t ** 3 if t > 6 / 29 else 3 * (6 / 29) ** 2 * (t - 4 / 29))
                 for t, w in zip(f, D50))


def write_ti2(path, patches, width, depth, expected):
    out = ["CTI2   ", "",
           'DESCRIPTOR "Argyll Calibration Target chart information 2"',
           'ORIGINATOR "gt2i1io.py"',
           f'CREATED "{time.strftime("%a %b %d %H:%M:%S %Y")}"',
           'TARGET_INSTRUMENT "X-Rite i1iO"',
           'APPROX_WHITE_POINT "96.420000 100.000000 82.490000"',
           'COLOR_REP "iRGB"',
           f'PAPER_SIZE "{depth:.1f}x{width:.1f}"', "",
           "NUMBER_OF_FIELDS 8", "BEGIN_DATA_FORMAT",
           "SAMPLE_ID SAMPLE_LOC RGB_R RGB_G RGB_B XYZ_X XYZ_Y XYZ_Z ", "END_DATA_FORMAT", "",
           f"NUMBER_OF_SETS {len(patches)}", "BEGIN_DATA"]
    for p in sorted(patches, key=lambda p: p["id"]):
        # RGB is a placeholder: the chart is not a printer target. XYZ is the nominal colour
        # from the .ini when asked for, else a mid grey (then ChromIQ cannot tell rows apart).
        xyz = lab_to_xyz(p["lab"]) if expected and p["lab"] else lab_to_xyz((50, 0, 0))
        out.append(f'{p["id"]} "{p["name"]}" 50.00000 50.00000 50.00000 '
                   + " ".join(f"{v:.5f}" for v in xyz) + " ")
    out += ["END_DATA", ""]
    Path(path).write_text("\n".join(out), encoding="ascii")


# ---------------------------------------------------------------- commands

def load(args):
    patches, header = read_ini(args.ini)
    convention = detect_convention(patches)
    to_unit_frame(patches, convention)
    info, flagged = check_layout(patches)
    for i, p in enumerate(patches, 1):
        p["id"] = i
        if len(p["name"].encode("ascii", "replace")) > 15 or not p["name"].isascii():
            raise SystemExit(f"patch name {p['name']!r} is not 15 ASCII bytes or fewer")
    print(f"{Path(args.ini).name}: {len(patches)} patches, positions written as "
          f"'{convention}', {len(info['row'][0])} rows x {len(info['col'][0])} columns")
    sites = len(info["row"][0]) * len(info["col"][0])
    if sites != len(patches):
        print(f"  {sites - len(patches)} lattice sites hold no patch (separate blocks)")
    for key, label in (("row", "row"), ("col", "column")):
        c, pitch = info[key]
        ks = sorted(c)
        steps = [c[b] - c[a] for a, b in zip(ks, ks[1:])]
        odd = [f"{a}-{b}" for a, b, s in zip(ks, ks[1:], steps) if abs(s - pitch) > 0.25 * pitch]
        if odd:
            print(f"  {label} spacing is not even between {label}s {', '.join(odd)} "
                  "(fine for a chart in blocks; an error on a regular grid)")
    for p in flagged:
        print(f"  ! {p['name']}: written at ({p['x']}, {p['y']}), off its row/column or "
              "outside the frame")
    return patches, header, info, flagged


def cmd_inspect(args):
    load(args)


def cmd_convert(args):
    patches, header, info, flagged = load(args)
    if args.regular_grid:
        for axis, key in (("u", "col"), ("v", "row")):
            fit = regular_fit(info[key][0])
            for p in patches:
                p[axis] = fit[p[key]]
        print("  --regular-grid: every patch moved onto an evenly spaced grid")
    elif args.snap:
        for p in flagged:
            p["u"], p["v"] = p["col_pos"], p["row_pos"]
        print(f"  --snap: {len(flagged)} flagged patches moved to their row/column position")
    elif flagged:
        raise SystemExit("some positions look wrong (marked ! above). Use --snap to move them "
                         "onto their row and column, or --regular-grid if the chart is an "
                         "evenly spaced grid")
    su, sv = scale_from_spans(patches, args.span, args.frame_mm)
    doc, aims, near = build_side_file(patches, su, sv, patch_mm=args.patch_mm, aim=args.aim,
                                      force=args.force)
    depth, width = doc["paper_mm"]
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stem = args.stem or Path(args.ini).stem.replace(" ", "_")
    (out / f"{stem}.i1io.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    write_ti2(out / f"{stem}.ti2", patches, width, depth, args.expected_from_lab)
    print(f"  area {width:.0f} x {depth:.0f} mm incl. margin, closest centres {near:.1f} mm, "
          f"{len(doc['pages'][0]['strips'])} rows")
    print("  aim the cross hairs at the centres of, in this order: "
          + ", ".join(f"{p['name']} ({c})" for p, c in
                      zip(aims, ("back left", "front left", "front right"))))
    print(f"  wrote {out / (stem + '.i1io.json')} and {out / (stem + '.ti2')}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("inspect", help="show what the layout file holds")
    a.add_argument("ini")
    a.set_defaults(func=cmd_inspect)
    c = sub.add_parser("convert", help="write the .i1io.json and .ti2")
    c.add_argument("ini")
    c.add_argument("-o", "--out", required=True)
    c.add_argument("--stem")
    c.add_argument("--span", nargs=3, action="append", metavar=("NAME1", "NAME2", "MM"))
    c.add_argument("--frame-mm", nargs=2, type=float, metavar=("WIDTH", "HEIGHT"))
    c.add_argument("--snap", action="store_true")
    c.add_argument("--regular-grid", action="store_true")
    c.add_argument("--aim", nargs=3, metavar="NAME")
    c.add_argument("--patch-mm", type=float)
    c.add_argument("--expected-from-lab", action="store_true")
    c.add_argument("--force", action="store_true")
    c.set_defaults(func=cmd_convert)
    args = ap.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()

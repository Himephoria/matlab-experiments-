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
    bottom-right as seen on the table; aimed at patch centres   table/job.py:2455, scan.py:377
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

def read_ini(path, number_names=False):
    """Return (patches, header).  patches: list of dict(name, x, y, lab) in file order."""
    raw = Path(path).read_bytes()
    enc = "utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
    text = raw.decode(enc, errors="replace")
    section, sections = None, {}
    for line in text.splitlines():
        line = line.strip()
        m = re.match(r"\[([^\]]+)\]", line)
        if m:
            section = m.group(1).strip().lower()
            sections.setdefault(section, [])
        elif "=" in line and section is not None:
            key, value = line.split("=", 1)
            sections[section].append((key.strip(), value.strip().strip('"')))
    roi = sections.get("roi parameters")
    if roi is None:
        raise SystemExit(f"{path}: no [ROI Parameters] section; is this a Golden Thread profile?")
    centres = {}
    for key, value in roi:
        m = re.fullmatch(r"RGB_ROI_(\d+)", key, re.I)
        if not m:
            continue
        n = int(m.group(1))
        try:
            x, y = (float(v) for v in value.split(",")[:2])
        except ValueError:
            raise SystemExit(f"{path}: cannot read {key} = \"{value}\" as two numbers")
        if n in centres:
            raise SystemExit(f"{path}: {key} appears twice")
        centres[n] = (x, y)
    numbers = sorted(centres)
    if not numbers:
        raise SystemExit(f"{path}: no RGB_ROI_n entries")
    missing = sorted(set(range(1, numbers[-1] + 1)) - set(numbers))
    if missing:
        raise SystemExit(f"{path}: RGB_ROI numbers {missing[:10]} are missing, so patch names "
                         "cannot be matched to positions safely")
    labs = []
    for key, value in sections.get("cielab values", []):
        m = re.fullmatch(r"Patch[_ ](\w+)", key, re.I)
        if m:
            try:
                f = tuple(float(v) for v in value.split(",")[:3])
            except ValueError:
                f = ()
            labs.append((m.group(1), f if len(f) == 3 else None))
    if number_names or not labs:
        labs = None
    elif len(labs) != len(numbers):
        raise SystemExit(f"{path}: {len(numbers)} patch positions but {len(labs)} names in "
                         "[CIELab Values]. Use --number-names to name patches 1, 2, 3 ... "
                         "in the order of the file instead")
    patches = []
    for i, n in enumerate(numbers):
        name, lab = labs[i] if labs else (str(n), None)
        patches.append({"name": name, "x": centres[n][0], "y": centres[n][1], "lab": lab})
    names = [p["name"].upper() for p in patches]
    if len(set(names)) != len(names):
        raise SystemExit(f"{path}: patch names are not unique")
    return patches, {}


def detect_convention(patches):
    """The .ini files use three ways of writing a position; tell them apart from the values."""
    vals = [v for p in patches for v in (p["x"], p["y"])]
    mags = sorted(abs(v) for v in vals)
    typical = mags[int(0.9 * (len(mags) - 1))]          # ignores a few broken entries
    negative = sum(v < 0 for v in vals) / len(vals)     # centred files: about half
    if negative < 0.2 and typical <= 1.0:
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
    """Group 1-D values; a gap above tol starts a new group. Returns a group index per value."""
    order = sorted(range(len(values)), key=values.__getitem__)
    idx, group = [0] * len(values), 0
    for a, b in zip(order, order[1:]):
        if values[b] - values[a] > tol:
            group += 1
        idx[b] = group
    return idx


def _in_frame(p):
    return -0.02 <= p["u"] <= 1.02 and -0.02 <= p["v"] <= 1.02


def _spread(patches, axis, key):
    """Median distance of the patches from the median of their line."""
    lines = {}
    for p in patches:
        lines.setdefault(p[key], []).append(p[axis])
    med = {k: statistics.median(v) for k, v in lines.items()}
    return statistics.median(abs(p[axis] - med[p[key]]) for p in patches)


def assign_lattice(patches):
    """Give every patch a row and a column number; return how they were found."""
    named = [re.fullmatch(r"([A-Za-z]+)(\d+)", p["name"]) for p in patches]
    if all(named):
        def letter(m):
            v = 0
            for ch in m.group(1).upper():
                v = v * 26 + ord(ch) - 64
            return v
        best = None
        for how, ckey, rkey in (("letter = column, number = row", letter, lambda m: int(m.group(2))),
                                ("letter = row, number = column", lambda m: int(m.group(2)), letter)):
            for p, m in zip(patches, named):
                p["col"], p["row"] = ckey(m), rkey(m)
            score = _spread(patches, "u", "col") + _spread(patches, "v", "row")
            if best is None or score < best[0]:
                best = (score, how, [(p["col"], p["row"]) for p in patches])
        for p, (c, r) in zip(patches, best[2]):
            p["col"], p["row"] = c, r
        return "names (" + best[1] + ")"
    good = [p for p in patches if _in_frame(p)]
    near = statistics.median(min(math.dist((a["u"], a["v"]), (b["u"], b["v"]))
                                 for b in good if b is not a) for a in good)
    for axis, key in (("u", "col"), ("v", "row")):
        for p, i in zip(good, _cluster([p[axis] for p in good], 0.3 * near)):
            p[key] = i
    for p in patches:
        if not _in_frame(p):
            p["col"] = p["row"] = None
    return "positions"


def check_layout(patches):
    """Find lattice lines and the patches whose written position cannot be trusted.

    A patch is flagged when it lies outside the frame or off its row/column.  If the chart is a
    full grid (every row/column crossing holds a patch), a whole row or column that breaks the
    even spacing is flagged as well: there the majority of a line can be wrong together."""
    how = assign_lattice(patches)
    info, flagged = {}, set()
    placed = [p for p in patches if p["row"] is not None]
    for i, p in enumerate(patches):
        if p["row"] is None or not _in_frame(p):
            flagged.add(i)
    full = len({(p["row"], p["col"]) for p in placed}) == len(patches) == \
        len({p["row"] for p in placed}) * len({p["col"] for p in placed})
    for axis, key in (("u", "col"), ("v", "row")):
        lines = {}
        for p in placed:
            lines.setdefault(p[key], []).append(p[axis])
        centre = {k: statistics.median(v) for k, v in lines.items()}
        ks = sorted(centre)
        steps = [(centre[b] - centre[a]) / (b - a) for a, b in zip(ks, ks[1:])]
        pitch = statistics.median(steps) if steps else 1.0
        fit = regular_fit(centre) if len(ks) > 2 else dict(centre)
        bad_lines = {k for k in ks if full and abs(centre[k] - fit[k]) > 0.25 * abs(pitch)}
        for i, p in enumerate(patches):
            if p[key] is None:
                continue
            if p[key] in bad_lines or abs(p[axis] - centre[p[key]]) > 0.25 * abs(pitch):
                flagged.add(i)
        info[key] = {"centre": centre, "pitch": pitch, "fit": fit, "bad": sorted(bad_lines)}
    info["full"], info["how"] = full, how
    return info, [patches[i] for i in sorted(flagged)]


def regular_fit(centre):
    """Evenly spaced positions for lattice lines (median slope; a few bad lines do not pull it)."""
    ks = sorted(centre)
    slopes = [(centre[b] - centre[a]) / (b - a) for i, a in enumerate(ks) for b in ks[i + 1:]]
    slope = statistics.median(slopes)
    offset = statistics.median(centre[k] - slope * k for k in ks)
    return {k: offset + slope * k for k in ks}


# ---------------------------------------------------------------- millimetres

def scale_from_spans(patches, spans, frame_mm):
    """mm per unit of u and of v."""
    if frame_mm:
        if min(frame_mm) <= 0:
            raise SystemExit("--frame-mm: both sizes must be above 0")
        return float(frame_mm[0]), float(frame_mm[1])
    by = {p["name"].upper(): p for p in patches}
    found = {"u": [], "v": []}
    for a, b, mm in spans or []:
        try:
            mm = float(str(mm).replace(",", "."))
        except ValueError:
            raise SystemExit(f"--span {a} {b}: '{mm}' is not a length in mm")
        if not (mm > 0 and math.isfinite(mm)):
            raise SystemExit(f"--span {a} {b}: the length must be above 0")
        try:
            pa, pb = by[a.upper()], by[b.upper()]
        except KeyError as e:
            raise SystemExit(f"--span: no patch named {e.args[0]}")
        du, dv = abs(pa["u"] - pb["u"]), abs(pa["v"] - pb["v"])
        if du > 10 * dv and du > 0:
            found["u"].append(mm / du)
        elif dv > 10 * du and dv > 0:
            found["v"].append(mm / dv)
        else:
            raise SystemExit(f"--span {a} {b}: the two patches must share a row or a column")
    for axis, word in (("u", "row"), ("v", "column")):
        if not found[axis]:
            raise SystemExit("need the size in mm: give --span twice (once along a row, once "
                             "along a column), or --frame-mm WIDTH HEIGHT")
        if max(found[axis]) > 1.01 * min(found[axis]):
            raise SystemExit(f"the --span measurements along a {word} disagree by more than 1 %")
    return statistics.mean(found["u"]), statistics.mean(found["v"])


# ---------------------------------------------------------------- side file

def build_side_file(patches, su, sv, margin=10.0, patch_mm=None, aim=None, force=False):
    """patches need u, v.  Chart lies on the table as you read it: top at the back, left at left."""
    u0, v0 = min(p["u"] for p in patches), min(p["v"] for p in patches)
    span_w = (max(p["u"] for p in patches) - u0) * su
    span_d = (max(p["v"] for p in patches) - v0) * sv
    # the page is only the patch area plus a margin; shrink the margin before refusing a chart
    margin = max(3.0, min(margin, (TABLE_ALONG_MM - span_w) / 2, (TABLE_ACROSS_MM - span_d) / 2))
    for p in patches:                       # tx to the right, ty towards the front, in mm
        p["tx"] = (p["u"] - u0) * su + margin
        p["ty"] = (p["v"] - v0) * sv + margin
    width = max(p["tx"] for p in patches) + margin      # left-right on the table
    depth = max(p["ty"] for p in patches) + margin      # back-front on the table
    if width > TABLE_ALONG_MM or depth > TABLE_ACROSS_MM:
        raise SystemExit(f"outer patch centres span {span_w:.0f} x {span_d:.0f} mm; the table "
                         f"takes at most {TABLE_ALONG_MM - 6:.0f} x {TABLE_ACROSS_MM - 6:.0f} mm "
                         "(width x depth). It would have to be read in parts, which this "
                         "script cannot do yet")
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

    rows = {}                                # one strip per line of patches across the table
    for p, i in zip(patches, _cluster([p["ty"] for p in patches], 0.25 * near)):
        rows.setdefault(i, []).append(p)
    strips = []
    for key in sorted(rows):
        line = sorted(rows[key], key=lambda p: p["tx"])
        for i in range(0, len(line), MAX_PER_STRIP):
            part = line[i:i + MAX_PER_STRIP]
            ys = [page(p)[1] for p in part]
            strips.append({
                "x_mm": round(statistics.median(p["ty"] for p in part), 2),
                "run_mm": [round(max(0.0, min(ys) - size / 2), 2),
                           round(min(width, max(ys) + size / 2), 2)],
                "patches": [{"loc": p["name"], "sample_id": p["id"], "centre_mm": page(p)}
                            for p in part]})
    if len(strips) > MAX_STRIPS or len(patches) > MAX_PER_PAGE:
        raise SystemExit(f"{len(strips)} rows / {len(patches)} patches is more than one page "
                         f"may hold ({MAX_STRIPS} / {MAX_PER_PAGE})")
    aims = pick_aims(patches, aim)
    # ChromIQ refuses runs ending more than 20 mm beyond the aimed patches (pieces.py:423,
    # table_facts PAST_THE_AIMS_MM): positions out there rest on extrapolated aiming.
    left, right = min(a["tx"] for a in aims), max(a["tx"] for a in aims)
    back, front = min(a["ty"] for a in aims), max(a["ty"] for a in aims)
    over_w = max(left - min(p["tx"] for p in patches), max(p["tx"] for p in patches) - right)
    over_d = max(back - min(p["ty"] for p in patches), max(p["ty"] for p in patches) - front)
    if over_w + size / 2 > 20.0 and not force:
        raise SystemExit(f"patches lie up to {over_w:.0f} mm left or right of the aim patches "
                         f"{[a['name'] for a in aims]}; ChromIQ allows 20 mm. Choose patches "
                         "nearer the chart's corners with --aim TOPLEFT BOTTOMLEFT BOTTOMRIGHT")
    if over_d > 20.0:
        print(f"warning: patches lie up to {over_d:.0f} mm behind or in front of the aim "
              "patches; aiming errors grow out there", file=sys.stderr)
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
                   "aim_points": [{"number": n + 1, "corner_on_table": c, "target": "patch",
                                   "patch": p["name"], "page_mm": page(p)}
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
        best, a = (False, 0.0), None
        lo, hi = min(p["tx"] for p in patches), max(p["tx"] for p in patches)
        for p2 in patches:
            above = [p for p in patches if abs(p["tx"] - p2["tx"]) < 0.3 and p["ty"] < p2["ty"]]
            right = [p for p in patches if abs(p["ty"] - p2["ty"]) < 0.3 and p["tx"] > p2["tx"]]
            if above and right:
                p1 = min(above, key=lambda p: p["ty"])
                p3 = max(right, key=lambda p: p["tx"])
                # first: the aims span the chart left to right (ChromIQ's 20 mm rule);
                # then: the largest area enclosed
                covers = max(p2["tx"] - lo, hi - p3["tx"]) < 10.0
                score = (covers, (p2["ty"] - p1["ty"]) * (p3["tx"] - p2["tx"]))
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


def xyz_to_srgb(xyz):
    """D50 XYZ (Y = 100) to sRGB in percent, for the .ti2 device columns."""
    X, Y, Z = (v / 100 for v in xyz)
    lin = (3.1338561 * X - 1.6168667 * Y - 0.4906146 * Z,       # Bradford-adapted D50 matrix
           -0.9787684 * X + 1.9161415 * Y + 0.0334540 * Z,
           0.0719453 * X - 0.2289914 * Y + 1.4052427 * Z)
    return tuple(100 * max(0.0, min(1.0, 12.92 * c if c <= 0.0031308
                                    else 1.055 * c ** (1 / 2.4) - 0.055)) for c in lin)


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
        # Device RGB is required by ChromIQ although these are not printer charts.  With
        # --expected-from-lab both columns carry the nominal colour from the .ini; without it
        # every patch is declared the same mid grey, which tells ChromIQ nothing about rows
        # (so read such a chart patch by patch only).
        xyz = lab_to_xyz(p["lab"] if expected else (50, 0, 0))
        out.append(f'{p["id"]} "{p["name"]}" ' + " ".join(f"{v:.5f}" for v in xyz_to_srgb(xyz))
                   + " " + " ".join(f"{v:.5f}" for v in xyz) + " ")
    out += ["END_DATA", ""]
    Path(path).write_text("\n".join(out), encoding="ascii")


# ---------------------------------------------------------------- commands

def load(args):
    patches, _ = read_ini(args.ini, getattr(args, "number_names", False))
    convention = detect_convention(patches)
    to_unit_frame(patches, convention)
    info, flagged = check_layout(patches)
    for i, p in enumerate(patches, 1):
        p["id"] = i
        if not p["name"].isascii() or len(p["name"]) > 15:
            raise SystemExit(f"patch name {p['name']!r} is not 15 ASCII characters or fewer")
    rows, cols = info["row"]["centre"], info["col"]["centre"]
    print(f"{Path(args.ini).name}: {len(patches)} patches, positions written as "
          f"'{convention}'; {len(rows)} rows x {len(cols)} columns, found from {info['how']}")
    if not info["full"]:
        print(f"  not a full grid: {len(rows) * len(cols) - len(patches)} row/column crossings "
              "hold no patch (a chart in blocks). Uneven gaps cannot be checked on such a "
              "chart; compare the result with the chart before relying on it")
    for key, label in (("row", "row"), ("col", "column")):
        if info[key]["bad"]:
            print(f"  ! {label}(s) {info[key]['bad']} break the even spacing of the grid")
    for p in flagged:
        print(f"  ! {p['name']}: written at ({p['x']}, {p['y']})")
    if flagged:
        print(f"  {len(flagged)} positions marked ! cannot be trusted as written")
    return patches, info, flagged


def cmd_inspect(args):
    load(args)


def cmd_convert(args):
    patches, info, flagged = load(args)
    if args.expected_from_lab and any(p["lab"] is None for p in patches):
        raise SystemExit("--expected-from-lab: the file has no usable Lab value for "
                         + ", ".join(p["name"] for p in patches if p["lab"] is None)[:200])
    if args.regular_grid:
        if not info["full"]:
            raise SystemExit("--regular-grid needs a full grid; this chart is in blocks")
        moved = 0.0
        for axis, key in (("u", "col"), ("v", "row")):
            fit, pitch = info[key]["fit"], abs(info[key]["pitch"])
            for p in patches:
                if p not in flagged:
                    moved = max(moved, abs(fit[p[key]] - p[axis]) / pitch)
                p[axis] = fit[p[key]]
        print(f"  --regular-grid: all patches placed on an evenly spaced grid; unmarked "
              f"patches moved by at most {moved:.2f} of a patch pitch")
        if moved > 0.1 and not args.force:
            raise SystemExit("that is more than a tenth of the pitch, so the chart does not "
                             "look like an even grid (--force to accept)")
    elif flagged and args.keep_positions:
        if any(not _in_frame(p) for p in flagged):
            raise SystemExit("--keep-positions cannot be used: some patches lie outside the chart")
        print("  --keep-positions: marked positions used as written")
    elif flagged:
        raise SystemExit("stopped: positions marked ! look wrong. If the chart is an evenly "
                         "spaced grid, add --regular-grid. If the chart really is laid out "
                         "this way, add --keep-positions")
    su, sv = scale_from_spans(patches, args.span, args.frame_mm)
    print(f"  pitch {abs(info['col']['pitch']) * su:.2f} mm across, "
          f"{abs(info['row']['pitch']) * sv:.2f} mm down (check against the chart)")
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
    print("  aim the cross hairs at the CENTRES of these patches, in this order (in ChromIQ "
          "keep 'Aim at' on patch centres): "
          + ", ".join(f"{p['name']} ({c})" for p, c in
                      zip(aims, ("back left", "front left", "front right"))))
    print(f"  wrote {out / (stem + '.i1io.json')} and {out / (stem + '.ti2')}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("inspect", help="show what the layout file holds")
    a.add_argument("ini")
    a.add_argument("--number-names", action="store_true")
    a.set_defaults(func=cmd_inspect)
    c = sub.add_parser("convert", help="write the .i1io.json and .ti2")
    c.add_argument("ini")
    c.add_argument("-o", "--out", required=True)
    c.add_argument("--stem")
    c.add_argument("--span", nargs=3, action="append", metavar=("NAME1", "NAME2", "MM"))
    c.add_argument("--frame-mm", nargs=2, type=float, metavar=("WIDTH", "HEIGHT"))
    c.add_argument("--keep-positions", action="store_true")
    c.add_argument("--number-names", action="store_true")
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

"""Command line for i1kit."""

from __future__ import annotations

import argparse
import csv
import shutil
import sys
from pathlib import Path

import numpy as np

from . import argyll, btrgb, camera, cgats, spectrum
from .project import KINDS, Project, ProjectError


# ---------------------------------------------------------------- helpers

def _letters(i: int) -> str:
    return btrgb._col_id(i)


def chart_layout(rows: int, cols: int, order: str, letters: str, first_number: int,
                 labels_file: str | None) -> tuple[list[str], list[list[int]]]:
    """Labels as printed on the chart and [row, col] positions, both in reading order."""
    cells = ([(r, c) for r in range(rows) for c in range(cols)] if order == "rows"
             else [(r, c) for c in range(cols) for r in range(rows)])
    if labels_file:
        labels = [l.strip() for l in Path(labels_file).read_text().splitlines() if l.strip()]
        if len(labels) != len(cells):
            raise ProjectError(f"{labels_file} has {len(labels)} labels; chart has {len(cells)} patches")
    elif letters == "cols":
        labels = [f"{_letters(c)}{r + first_number}" for r, c in cells]
    else:
        labels = [f"{_letters(r)}{c + first_number}" for r, c in cells]
    if len(set(labels)) != len(labels):
        raise ProjectError("patch labels are not unique")
    return labels, [list(x) for x in cells]


def parse_weighted(specs: list[str]) -> list[tuple[str, float]]:
    out = []
    for s in specs:
        name, _, w = s.partition(":")
        out.append((name, float(w) if w else 1.0))
    return out


def compose_light(pr: Project, lights: list[str], filters: list[str]) -> tuple[np.ndarray, np.ndarray]:
    """Weighted sum of stored lights times stored filter transmittances, on the grid
    of the first light."""
    parts = parse_weighted(lights)
    wl, _ = pr.spectrum("lights", parts[0][0])
    spd = np.zeros_like(wl)
    for name, w in parts:
        lw, lv = pr.spectrum("lights", name)
        spd += w * spectrum.resample(lw, lv, wl)
    for name in filters:
        fw, fv = pr.spectrum("filters", name)
        spd *= spectrum.resample(fw, fv, wl)
    return wl, spd


def read_signals(path: Path) -> tuple[list[str], list[str], np.ndarray]:
    """signals.csv -> (lights, patches, values[lights, patches, channels]); complete grid required."""
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    chans = [k for k in rows[0] if k not in ("light", "patch")]
    lights = list(dict.fromkeys(r["light"] for r in rows))
    patches = list(dict.fromkeys(r["patch"] for r in rows))
    table = {(r["light"], r["patch"]): [float(r[c]) for c in chans] for r in rows}
    missing = [(l, p) for l in lights for p in patches if (l, p) not in table]
    if missing:
        raise ProjectError(f"signals are missing {len(missing)} light/patch pairs, e.g. {missing[0]}")
    return lights, patches, np.array([[table[l, p] for p in patches] for l in lights])


def write_signals(path: Path, lights: list[str], patches: list[str], values: np.ndarray) -> None:
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["light", "patch", *(f"ch{i + 1}" for i in range(values.shape[2]))])
        for i, l in enumerate(lights):
            for j, p in enumerate(patches):
                w.writerow([l, p, *(f"{v:.8g}" for v in values[i, j])])


def print_light(wl: np.ndarray, spd: np.ndarray) -> dict:
    d = spectrum.describe_light(wl, spd)
    white = abs(d["duv"]) < 0.05
    print(f"  x,y = {d['x']:.4f}, {d['y']:.4f}   peak = {d['peak_nm']:g} nm   "
          + (f"CCT = {d['cct_K']:.0f} K   Duv = {d['duv']:+.4f}" if white
             else "CCT/Duv: not near white, not meaningful"))
    return d


# ---------------------------------------------------------------- commands

def cmd_init(pr: Project, a) -> None:
    pr.init(a.serial)
    print(f"project ready at {pr.root.resolve()}")


def cmd_check(pr: Project, a) -> None:
    ports = argyll.list_ports(a.argyll_bin)
    print(f"spotread: {argyll.tool('spotread', a.argyll_bin)}")
    if not ports:
        print("no instrument found. Is it plugged in, and bound to the ArgyllCMS USB driver?")
        sys.exit(1)
    for p in ports:
        print(" ", p)


def cmd_list(pr: Project, a) -> None:
    pr.require()
    for kind in KINDS:
        print(f"{kind}: {', '.join(pr.names(kind)) or '-'}")


def cmd_chart(pr: Project, a) -> None:
    labels, positions = chart_layout(a.rows, a.cols, a.order, a.letters, a.first_number, a.labels_file)
    if a.resume:
        d = pr.latest("charts", a.name)
        ti2 = next(d.glob("*.ti2"))
    else:
        d = pr.new_dir("charts", a.name)
        ti2 = d / f"{a.name}.ti2"
        cgats.write_ti2(ti2, labels, instrument=a.target_instrument, originator=(
            f"i1kit chart {a.name}: {a.rows} rows x {a.cols} cols, read by {a.order}; "
            "SAMPLE_LOC is the label printed on the chart; expected values are placeholders"))
    if a.import_ti3:
        ti3 = Path(shutil.copy(a.import_ti3, d / f"{a.name}.ti3"))
    else:
        ti3 = argyll.chart(ti2, a.hires, a.resume, a.argyll_bin)
    wl, got, refl = cgats.read_ti3(ti3)
    if len(got) != len(labels):
        raise ProjectError(f"{ti3.name} holds {len(got)} of {len(labels)} patches; finish with --resume")
    if a.import_ti3 and a.keep_file_labels:
        labels = got
    elif got != labels and not a.import_ti3:
        raise ProjectError("patch labels in the .ti3 do not match the layout")
    spectrum.write_table(d / "reflectance.csv", wl, dict(zip(labels, refl)))
    pr.save_meta(d, kind="chart", name=a.name, rows=a.rows, cols=a.cols, order=a.order,
                 labels=labels, positions=positions, hires=a.hires, mode="reflective, instrument light",
                 source=str(a.import_ti3) if a.import_ti3 else "chartread -v -p -S")
    print(f"chart '{a.name}': {len(labels)} patches -> {d}")


def cmd_white(pr: Project, a) -> None:
    d = pr.new_dir("whites", a.name)
    if a.import_sp:
        wl, v = cgats.read_sp(shutil.copy(a.import_sp, d / "reading.sp"))
    else:
        wl, v = argyll.spot("reflective", d / "reading.sp", a.hires, a.argyll_bin)
    pr.save_spectrum(d, wl, v)
    pr.save_meta(d, kind="white", name=a.name, hires=a.hires, mode="reflective")
    print(f"white card '{a.name}': reflectance {v.min():.3f}..{v.max():.3f} -> {d}")


def cmd_light(pr: Project, a) -> None:
    mode = "ambient" if a.ambient else "tele"
    if mode == "tele" and not a.white:
        raise ProjectError("a tele reading needs --white CARD (the card it is pointed at), or use --ambient")
    card = pr.spectrum("whites", a.white) if mode == "tele" else None  # fail before measuring
    d = pr.new_dir("lights", a.name)
    if a.import_sp:
        wl, raw = cgats.read_sp(shutil.copy(a.import_sp, d / "reading.sp"))
    else:
        wl, raw = argyll.spot(mode, d / "reading.sp", a.hires, a.argyll_bin)
    spd = raw / spectrum.resample(*card, wl) if card else raw
    pr.save_spectrum(d, wl, spd)
    print(f"light '{a.name}' ({mode}) -> {d}")
    pr.save_meta(d, kind="light", name=a.name, mode=mode, hires=a.hires, white=a.white,
                 summary=print_light(wl, spd))


def cmd_filter(pr: Project, a) -> None:
    d = pr.new_dir("filters", a.name)
    mode = "ambient" if a.ambient else "tele"
    if a.import_sp:
        wl, v0 = cgats.read_sp(shutil.copy(a.import_sp[0], d / "open.sp"))
        w1, v1 = cgats.read_sp(shutil.copy(a.import_sp[1], d / "filtered.sp"))
    else:
        print("[i1kit] first reading WITHOUT the filter")
        wl, v0 = argyll.spot(mode, d / "open.sp", a.hires, a.argyll_bin)
        input("[i1kit] now put the filter in the light path, change nothing else, and press Enter: ")
        w1, v1 = argyll.spot(mode, d / "filtered.sp", a.hires, a.argyll_bin)
    t = spectrum.resample(w1, v1, wl) / np.where(v0 > 0, v0, np.nan)
    weak = v0 < 0.02 * v0.max()
    pr.save_spectrum(d, wl, np.nan_to_num(t))
    pr.save_meta(d, kind="filter", name=a.name, mode=mode, hires=a.hires,
                 low_signal_nm=[float(x) for x in wl[weak]])
    print(f"filter '{a.name}': transmittance {np.nanmin(t):.3f}..{np.nanmax(t):.3f} -> {d}")
    if weak.any():
        print(f"  note: the light is under 2% of its peak at {weak.sum()} wavelengths "
              f"({wl[weak].min():g}-{wl[weak].max():g} nm); transmittance there is unreliable")


def cmd_derive(pr: Project, a) -> None:
    wl, spd = compose_light(pr, a.light, a.filter)
    d = pr.new_dir("lights", a.name)
    pr.save_spectrum(d, wl, spd)
    print(f"light '{a.name}' = {' + '.join(a.light)}" + (f" x {' x '.join(a.filter)}" if a.filter else ""))
    pr.save_meta(d, kind="light", name=a.name, mode="derived", lights=a.light, filters=a.filter,
                 summary=print_light(wl, spd))


def cmd_show(pr: Project, a) -> None:
    wl, spd = pr.spectrum("lights", a.name)
    print(f"light '{a.name}' ({pr.latest('lights', a.name).name})")
    print_light(wl, spd)


def cmd_export_btrgb(pr: Project, a) -> None:
    wl, _, refl, meta = pr.chart(a.chart)
    btrgb.write_reference(Path(a.out), wl, refl, meta["positions"], meta["rows"], meta["cols"])
    print(f"wrote {a.out}: {meta['rows']} rows x {meta['cols']} cols for Beyond RGB")


def cmd_signals(pr: Project, a) -> None:
    if a.btrgb:
        if len(a.lights) != 2:
            raise ProjectError("--btrgb needs exactly two --lights (capture 1, capture 2)")
        _, labels, _, meta = pr.chart(a.chart)
        by_pos = {tuple(p): l for p, l in zip(meta["positions"], labels)}
        patches = [by_pos[r, c] for r in range(meta["rows"]) for c in range(meta["cols"])]
        values = btrgb.read_patch_avgs(a.file)
        if values.shape[1] != len(patches):
            raise ProjectError(f"{a.file} has {values.shape[1]} patches; chart '{a.chart}' has {len(patches)}")
        lights = a.lights
    else:
        lights, patches, values = read_signals(a.file)
    d = pr.new_dir("signals", a.name)
    shutil.copy(a.file, d / ("source" + Path(a.file).suffix))
    write_signals(d / "signals.csv", lights, patches, values)
    pr.save_meta(d, kind="signals", name=a.name, lights=lights, flat_fielded=bool(a.btrgb),
                 source=str(a.file))
    print(f"signals '{a.name}': {len(lights)} lights x {len(patches)} patches x {values.shape[2]} channels")
    if a.btrgb:
        print("  these are flat-fielded values: fit the camera with --free-gain")


def _stimuli(pr: Project, lights: list[str], chart: str, patches: list[str] | None = None):
    spds = [compose_light(pr, [l], []) for l in lights]
    wl = spds[0][0]
    cw, labels, refl, _ = pr.chart(chart)
    refl = spectrum.resample(cw, refl, wl)
    if patches is not None:
        missing = [p for p in patches if p not in labels]
        if missing:
            raise ProjectError(f"chart '{chart}' has no patch {missing[0]}")
        refl, labels = refl[[labels.index(p) for p in patches]], patches
    stim = np.array([spectrum.resample(w, s, wl)[None, :] * refl for w, s in spds])
    return wl, labels, stim


def cmd_camera_fit(pr: Project, a) -> None:
    lights, patches, sig = read_signals(pr.latest("signals", a.signals) / "signals.csv")
    wl, _, stim = _stimuli(pr, lights, a.chart, patches)
    scale = stim.max()
    res = camera.fit_with_holdout(stim / scale, sig, a.free_gain, a.holdout_every)
    q = res.pop("q") / scale
    gain = res.pop("gain")
    d = pr.new_dir("cameras", a.name)
    spectrum.write_table(d / "camera.csv", wl, {f"ch{i + 1}": row for i, row in enumerate(q)})
    pr.save_meta(d, kind="camera", name=a.name, signals=a.signals, chart=a.chart, lights=lights,
                 free_gain=a.free_gain, gain=gain.tolist(), **res)
    print(f"camera '{a.name}': {len(lights)} lights x {len(patches)} patches, "
          f"{len(res['holdout_patches'])} held out, smoothness {res['lambda']:.0e}")
    for name in ("train", "holdout"):
        print(f"  {name:8s} error, % of signal RMS per channel: "
              + "  ".join(f"{100 * e:.2f}" for e in res[f"{name}_rel_rms"]))
    print(f"  -> {d}")


def cmd_predict(pr: Project, a) -> None:
    meta = pr.meta("cameras", a.camera)
    qw, cols = spectrum.read_table(pr.latest("cameras", a.camera) / "camera.csv")
    wl, spd = compose_light(pr, a.light, a.filter)
    cw, labels, refl, _ = pr.chart(a.chart)
    stim = spd[None, :] * spectrum.resample(cw, refl, wl)
    q = spectrum.resample(qw, np.array(list(cols.values())), wl) * (len(qw) / len(wl))
    pred = stim @ q.T
    relative = a.relative_to
    if meta["free_gain"] and not relative:
        relative = labels[int(np.argmax(pred.sum(axis=1)))]
        print(f"camera was fitted with free gain, so only ratios are meaningful: "
              f"showing signals relative to patch {relative}")
    if relative:
        pred = pred / pred[labels.index(relative)]
    out = sys.stdout if a.out == "-" else open(a.out, "w", newline="")
    w = csv.writer(out)
    w.writerow(["patch", *cols])
    for l, p in zip(labels, pred):
        w.writerow([l, *(f"{v:.6g}" for v in p)])
    if out is not sys.stdout:
        out.close()
        print(f"wrote {a.out}")


# ---------------------------------------------------------------- parser

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="i1kit", description=__doc__)
    p.add_argument("--project", default=".", help="project folder (default: current folder)")
    p.add_argument("--argyll-bin", help="folder holding spotread and chartread")
    sub = p.add_subparsers(dest="command", required=True)

    def add(name, fn, help):
        s = sub.add_parser(name, help=help)
        s.set_defaults(fn=fn)
        return s

    s = add("init", cmd_init, "create a project folder")
    s.add_argument("--serial", help="instrument serial number, recorded with every measurement")
    add("check", cmd_check, "show the instruments ArgyllCMS can see")
    add("list", cmd_list, "list what the project holds")

    s = add("chart", cmd_chart, "read a chart patch by patch (contact)")
    s.add_argument("name")
    s.add_argument("--rows", type=int, required=True)
    s.add_argument("--cols", type=int, required=True)
    s.add_argument("--order", choices=["rows", "cols"], default="rows", help="reading order")
    s.add_argument("--letters", choices=["cols", "rows"], default="cols",
                   help="which axis the chart letters (default: columns A,B,..; rows numbered)")
    s.add_argument("--first-number", type=int, default=1)
    s.add_argument("--labels-file", help="one printed label per line, in reading order")
    s.add_argument("--hires", action="store_true")
    s.add_argument("--resume", action="store_true", help="continue the latest unfinished reading")
    s.add_argument("--target-instrument", default="X-Rite ColorMunki",
                   help="instrument name written into the .ti2")
    s.add_argument("--import-ti3", help="take readings from an existing chartread .ti3 instead")
    s.add_argument("--keep-file-labels", action="store_true",
                   help="with --import-ti3: use the labels in the file, in its order")

    s = add("white", cmd_white, "measure the white card's reflectance (contact)")
    s.add_argument("name")
    s.add_argument("--hires", action="store_true")
    s.add_argument("--import-sp")

    s = add("light", cmd_light, "measure a light: tele reading of the white card, card divided out")
    s.add_argument("name")
    s.add_argument("--white", help="white card the instrument is pointed at")
    s.add_argument("--ambient", action="store_true", help="use the ambient diffuser instead")
    s.add_argument("--hires", action="store_true")
    s.add_argument("--import-sp")

    s = add("filter", cmd_filter, "measure a filter's transmittance (two readings)")
    s.add_argument("name")
    s.add_argument("--ambient", action="store_true")
    s.add_argument("--hires", action="store_true")
    s.add_argument("--import-sp", nargs=2, metavar=("OPEN", "FILTERED"))

    s = add("derive", cmd_derive, "store a mix of lights and filters as a new light")
    s.add_argument("name")
    s.add_argument("--light", action="append", required=True, metavar="NAME[:WEIGHT]")
    s.add_argument("--filter", action="append", default=[])

    s = add("show", cmd_show, "chromaticity, CCT and Duv of a stored light")
    s.add_argument("name")

    s = add("export-btrgb", cmd_export_btrgb, "write a chart as a Beyond RGB reference file")
    s.add_argument("chart")
    s.add_argument("out")

    s = add("signals", cmd_signals, "import camera signals (light, patch, ch1.. CSV)")
    s.add_argument("name")
    s.add_argument("file")
    s.add_argument("--btrgb", action="store_true", help="file is a BeyondRGB_M_color_*.csv report")
    s.add_argument("--chart", help="with --btrgb: the chart that was photographed")
    s.add_argument("--lights", nargs="+", default=[], help="with --btrgb: light of capture 1 and 2")

    s = add("camera-fit", cmd_camera_fit, "solve the camera term and report held-out error")
    s.add_argument("name")
    s.add_argument("--signals", required=True)
    s.add_argument("--chart", required=True)
    s.add_argument("--free-gain", action="store_true",
                   help="unknown scale per light and channel (flat-fielded or unequal exposures)")
    s.add_argument("--holdout-every", type=int, default=4)

    s = add("predict", cmd_predict, "predict camera signals for a chart under any light and filter mix")
    s.add_argument("--camera", required=True)
    s.add_argument("--chart", required=True)
    s.add_argument("--light", action="append", required=True, metavar="NAME[:WEIGHT]")
    s.add_argument("--filter", action="append", default=[])
    s.add_argument("--relative-to", metavar="PATCH")
    s.add_argument("--out", default="-")
    return p


def main(argv: list[str] | None = None) -> None:
    a = build_parser().parse_args(argv)
    try:
        a.fn(Project(a.project), a)
    except (ProjectError, argyll.ArgyllError, ValueError, FileNotFoundError) as e:
        sys.exit(f"i1kit: {e}")


if __name__ == "__main__":
    main()

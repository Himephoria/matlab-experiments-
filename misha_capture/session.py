"""Whole-session steps: calibrate every band, check focus, capture a set."""
from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np

from .devices import Camera, Frame, Light
from .exposure import BandExposure, calibrate_band, crop, measure, scaled


def select_pass(cfg: dict, name: str, out: Path) -> tuple[dict, Path]:
    """One pass = one lens filter + the bands shot through it, with its own exposure, focus and files.

    Returns the config narrowed to that pass and its subfolder of the session.
    """
    p = cfg["passes"][name]
    unknown = [b for b in p["bands"] if b not in cfg["bands"]]
    if unknown:
        raise KeyError(f"pass {name}: bands not defined in [bands]: {', '.join(unknown)}")
    sub = dict(cfg, bands={b: cfg["bands"][b] for b in p["bands"]}, filter=p["filter"])
    sub["exposure"] = cfg["exposure"] | p.get("exposure", {})
    sub["focus"] = cfg["focus"] | p.get("focus", {})
    sub["frames"] = cfg["frames"] | p.get("frames", {})
    _write(out / name / "pass.json", {"pass": name, "filter": p["filter"], "bands": p["bands"]})
    return sub, out / name


def _frames(cfg: dict, kind: str, iso: int) -> int:
    """A band pushed to a higher ISO holds less light per frame, so it gets more frames:
    frames scale with ISO, up to frames.max_per_band."""
    f = cfg["frames"]
    return min(f["max_per_band"], f[kind] * max(1, iso // cfg["exposure"]["iso"]))


def _cal_path(out: Path, flat: bool) -> Path:
    return out / ("calibration_flat.json" if flat else "calibration.json")


def calibrate_all(camera: Camera, light: Light, cfg: dict, out: Path, flat: bool = False) -> list[BandExposure]:
    """Calibrate every band on the card in the ROI, or (flat=True) on the white board."""
    exp_cfg = dict(cfg["exposure"])
    if flat:
        exp_cfg["target"] = exp_cfg["flat_level"]
    elif exp_cfg["mode"] == "object":
        # Expose for the object itself: its brightest part goes just under saturation.
        exp_cfg |= {"roi": exp_cfg["object_roi"], "target": exp_cfg["object_level"],
                    "percentile": exp_cfg["object_percentile"]}
    else:
        # white_level is where a 100 % reflector would sit; the card sits below it by its reflectance.
        exp_cfg["target"] = exp_cfg["white_level"] * exp_cfg["card_reflectance"]
    if not 0.05 <= exp_cfg["target"] <= 0.92:
        raise ValueError(f"ROI target {exp_cfg['target']:.3f} of full scale is outside 0.05..0.92; "
                         "check the exposure levels and card_reflectance")
    shutter = exp_cfg["start_shutter"]
    fcfg = cfg["focus"]
    exp_cfg["autofocus"] = fcfg["mode"] == "per_band"
    if fcfg["mode"] == "once":
        light.set_channels(cfg["bands"][fcfg["reference_band"]])
        time.sleep(exp_cfg["settle_s"])
        camera.autofocus()
    results = []
    for band, channels in cfg["bands"].items():
        r = calibrate_band(camera, light, band, channels, exp_cfg, shutter, out / "calibration")
        shutter = r.shutter   # neighbouring bands usually need similar exposure
        results.append(r)
        flag = "ok" if r.converged else f"NOT CONVERGED: {r.note}"
        print(f"{band:>10}  ISO {r.iso:<5} {r.shutter:9.5f} s  drive {r.drive:5.3f}  "
              f"level {r.level:5.3f}  ({r.iterations} shots)  {flag}")
    _write(_cal_path(out, flat), [r.to_dict() for r in results])
    return results


def load_calibration(out: Path, flat: bool = False) -> list[dict]:
    """The flat set uses its own calibration if `calibrate-flat` was run, else the object's."""
    path = _cal_path(out, flat and _cal_path(out, True).exists())
    cal = json.loads(path.read_text())
    bad = [c["band"] for c in cal if not c["converged"]]
    if bad:
        raise RuntimeError(f"exposure not calibrated for: {', '.join(bad)}; fix and re-run calibrate")
    return cal


def _sharpness(frame: Frame, roi: dict) -> float:
    """Variance of the Laplacian over squared mean: contrast-normalised, exposure-independent."""
    a = crop(frame, roi).astype(np.float64) - frame.black
    lap = a[1:-1, 2:] + a[1:-1, :-2] + a[2:, 1:-1] + a[:-2, 1:-1] - 4 * a[1:-1, 1:-1]
    return float(lap.var() / a.mean() ** 2)


def focus_check(camera: Camera, light: Light, cfg: dict, out: Path) -> list[dict]:
    """Focus as configured, then report how sharp each band is at its calibrated exposure."""
    cal = {c["band"]: c for c in load_calibration(out)}
    fcfg = cfg["focus"]

    def illuminate(band: str) -> None:
        camera.set_iso(cal[band]["iso"])
        camera.set_shutter(cal[band]["shutter"])
        light.set_channels(scaled(cfg["bands"][band], cal[band]["drive"]))
        time.sleep(cfg["exposure"]["settle_s"])

    if fcfg["mode"] == "once":
        illuminate(fcfg["reference_band"])
        camera.autofocus()
    rows = []
    for band in cfg["bands"]:
        illuminate(band)
        if fcfg["mode"] == "per_band":
            camera.autofocus()
        rows.append({"band": band, "sharpness": _sharpness(camera.capture(out / "focus" / band), fcfg["roi"])})
    light.off()
    best = max(r["sharpness"] for r in rows)
    for r in rows:
        r["relative"] = r["sharpness"] / best
        print(f"{r['band']:>10}  sharpness {r['relative']:5.2f} of best")
    _write(out / "focus.json", rows)
    return rows


def capture_set(camera: Camera, light: Light, cfg: dict, out: Path, kind: str) -> list[dict]:
    """kind: 'target', 'flat' (white board in place of the object) or 'dark' (LEDs off).

    Darks are shot for each distinct ISO and shutter time used by the target and flat sets.
    """
    if kind == "dark":
        return _capture_darks(camera, light, cfg, out)
    cal = load_calibration(out, flat=kind == "flat")
    per_band_focus = cfg["focus"]["mode"] == "per_band" and kind == "target"
    log = []
    for c in cal:
        band = c["band"]
        frames = _frames(cfg, kind, c["iso"])
        camera.set_iso(c["iso"])
        camera.set_shutter(c["shutter"])
        light.set_channels(scaled(cfg["bands"][band], c["drive"]))
        time.sleep(cfg["exposure"]["settle_s"])
        if per_band_focus:
            camera.autofocus()
        full = {"cx": 0.5, "cy": 0.5, "w": 1.0, "h": 1.0}
        for n in range(1, frames + 1):
            frame = camera.capture(out / kind / (band if frames == 1 else f"{band}_{n:02d}"))
            m = measure(frame, full, 99.9)
            card = measure(frame, cfg["exposure"]["roi"], 50)
            row = {"band": band, "frame": n, "file": str(frame.path), "shutter": c["shutter"],
                   "drive": c["drive"], "iso": c["iso"],
                   "frame_p99.9": m.level, "frame_clipped": m.clipped,
                   "card_level": card.level, "card_clipped": card.clipped}
            if "black_roi" in cfg["exposure"]:   # light trap: what it reads above the dark frame is stray light
                row["black_level"] = measure(frame, cfg["exposure"]["black_roi"], 50).level
            log.append(row)
        warn = "  CLIPPED" if m.clipped > 0.001 else ""
        warn += "  CARD CLIPPED" if card.clipped > 0.001 else ""
        print(f"{kind:>6} {band:>10}  x{frames}  p99.9 {m.level:5.3f}  card {card.level:5.3f}{warn}")
    light.off()
    _write(out / f"{kind}.json", log)
    return log


def _capture_darks(camera: Camera, light: Light, cfg: dict, out: Path) -> list[dict]:
    settings = sorted({(c["iso"], c["shutter"]) for flat in (False, True) for c in load_calibration(out, flat)})
    light.off()
    time.sleep(cfg["exposure"]["settle_s"])
    log = []
    for iso, t in settings:
        frames = _frames(cfg, "dark", iso)
        camera.set_iso(iso)
        camera.set_shutter(t)
        for n in range(1, frames + 1):
            stem = f"iso{iso}_{t:.6f}s"
            frame = camera.capture(out / "dark" / (stem if frames == 1 else f"{stem}_{n:02d}"))
            m = measure(frame, {"cx": 0.5, "cy": 0.5, "w": 1.0, "h": 1.0}, 99.9)
            log.append({"iso": iso, "shutter": t, "frame": n, "file": str(frame.path), "frame_p99.9": m.level})
        print(f"  dark ISO {iso:<5} {t:10.5f} s  x{frames}  p99.9 {m.level:5.3f}")
    _write(out / "dark.json", log)
    return log


def _write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2))

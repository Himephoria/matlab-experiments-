"""Whole-session steps: calibrate every band, check focus, capture a set."""
from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np

from .devices import Camera, Frame, Light
from .exposure import BandExposure, calibrate_band, crop, measure, scaled


def calibrate_all(camera: Camera, light: Light, cfg: dict, out: Path) -> list[BandExposure]:
    exp_cfg = cfg["exposure"]
    shutter = exp_cfg["start_shutter"]
    results = []
    for band, channels in cfg["bands"].items():
        r = calibrate_band(camera, light, band, channels, exp_cfg, shutter, out / "calibration")
        shutter = r.shutter   # neighbouring bands usually need similar exposure
        results.append(r)
        flag = "ok" if r.converged else f"NOT CONVERGED: {r.note}"
        print(f"{band:>10}  {r.shutter:9.5f} s  drive {r.drive:5.3f}  "
              f"level {r.level:5.3f}  ({r.iterations} shots)  {flag}")
    _write(out / "calibration.json", [r.to_dict() for r in results])
    return results


def load_calibration(out: Path) -> list[dict]:
    cal = json.loads((out / "calibration.json").read_text())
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
    """kind: 'target', 'flat' (white board in place of the object) or 'dark' (LEDs off)."""
    cal = load_calibration(out)
    per_band_focus = cfg["focus"]["mode"] == "per_band" and kind == "target"
    log = []
    for c in cal:
        band = c["band"]
        camera.set_shutter(c["shutter"])
        if kind == "dark":
            light.off()
        else:
            light.set_channels(scaled(cfg["bands"][band], c["drive"]))
        time.sleep(cfg["exposure"]["settle_s"])
        if per_band_focus:
            camera.autofocus()
        frame = camera.capture(out / kind / band)
        full = {"cx": 0.5, "cy": 0.5, "w": 1.0, "h": 1.0}
        m = measure(frame, full, 99.9)
        log.append({"band": band, "file": str(frame.path), "shutter": c["shutter"],
                    "drive": c["drive"], "frame_p99.9": m.level, "frame_clipped": m.clipped})
        warn = "  CLIPPED" if m.clipped > 0.001 else ""
        print(f"{kind:>6} {band:>10}  p99.9 {m.level:5.3f}{warn}")
    light.off()
    _write(out / f"{kind}.json", log)
    return log


def _write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2))

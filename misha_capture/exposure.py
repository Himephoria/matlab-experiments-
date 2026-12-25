"""Expose-to-the-right calibration of one band on a white patch."""
from __future__ import annotations

import time
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from .devices import Camera, Frame, Light

CLIP_LEVEL = 0.98   # fraction of full scale counted as clipped
MIN_LEVEL = 0.01    # below this the reading is too noisy to scale from


@dataclass
class Measurement:
    level: float     # ROI percentile, 0..1 of (white - black)
    clipped: float   # fraction of ROI pixels at or above CLIP_LEVEL


@dataclass
class BandExposure:
    band: str
    shutter: float
    drive: float     # LED drive multiplier applied to the band's channel weights
    level: float
    clipped: float
    iterations: int
    converged: bool
    note: str = ""
    iso: int = 100

    def to_dict(self) -> dict:
        return asdict(self)


def crop(frame: Frame, roi: dict) -> np.ndarray:
    """roi = {cx, cy, w, h} as fractions of the frame."""
    h, w = frame.raw.shape
    x0 = int(round((roi["cx"] - roi["w"] / 2) * w))
    x1 = int(round((roi["cx"] + roi["w"] / 2) * w))
    y0 = int(round((roi["cy"] - roi["h"] / 2) * h))
    y1 = int(round((roi["cy"] + roi["h"] / 2) * h))
    return frame.raw[max(y0, 0):y1, max(x0, 0):x1]


def measure(frame: Frame, roi: dict, percentile: float) -> Measurement:
    norm = (crop(frame, roi).astype(np.float64) - frame.black) / (frame.white - frame.black)
    return Measurement(float(np.percentile(norm, percentile)), float(np.mean(norm >= CLIP_LEVEL)))


def scaled(channels: dict[str, float], drive: float) -> dict[str, float]:
    return {ch: w * drive for ch, w in channels.items()}


def _choose(ideal: float, speeds: list[float], trim_with_led: bool, min_drive: float,
            tol: float) -> tuple[float, float, str]:
    """Split an ideal exposure (seconds at full drive) into shutter and LED drive."""
    if trim_with_led:
        longer = [s for s in speeds if s >= ideal]
        if not longer:
            return speeds[-1], 1.0, "needs more than the longest shutter at full drive"
        t = longer[0]
        drive = ideal / t
        if drive < min_drive:
            return t, min_drive, "too bright even at shortest shutter and minimum drive"
        return t, drive, ""
    # Shutter only: never go over the target, so take the longest that fits.
    fits = [s for s in speeds if s <= ideal * (1 + tol)]
    if not fits:
        return speeds[0], 1.0, "too bright even at shortest shutter"
    note = "needs more than the longest shutter" if ideal > speeds[-1] * (1 + tol) else ""
    return fits[-1], 1.0, note


def calibrate_band(camera: Camera, light: Light, band: str, channels: dict[str, float],
                   cfg: dict, start_shutter: float, scratch: Path) -> BandExposure:
    """Iterate shutter (and optionally LED drive) until the white-patch ROI sits at the target.

    cfg keys: roi, target, tolerance, percentile, max_iterations, settle_s,
    trim_with_led, min_drive, iso, max_iso, max_shutter, and optionally autofocus: focus under this band as soon as
    the exposure is usable, because a defocused frame reads lower peaks than a sharp one.

    Starts at cfg["iso"]; if the band cannot reach the target within max_shutter at full
    drive, ISO is doubled, up to max_iso.
    """
    speeds = sorted(t for t in camera.shutter_speeds() if t <= cfg["max_shutter"])
    iso = cfg["iso"]
    camera.set_iso(iso)
    target, tol = cfg["target"], cfg["tolerance"]
    t = min(speeds, key=lambda s: abs(np.log(s / start_shutter)))
    drive, note, seen = 1.0, "", set()
    m = Measurement(0.0, 0.0)
    converged = False
    focused = not cfg.get("autofocus", False)

    for i in range(1, cfg["max_iterations"] + 1):
        camera.set_shutter(t)
        light.set_channels(scaled(channels, drive))
        time.sleep(cfg["settle_s"])
        m = measure(camera.capture(scratch / f"cal_{band}_{i}"), cfg["roi"], cfg["percentile"])
        if not focused and m.clipped <= 0.001 and MIN_LEVEL * 10 <= m.level < CLIP_LEVEL:
            camera.autofocus()
            focused = True
            m = measure(camera.capture(scratch / f"cal_{band}_{i}_focused"), cfg["roi"], cfg["percentile"])
        seen.add((t, round(drive, 4)))

        exposure = t * drive
        if m.clipped > 0.001 or m.level >= CLIP_LEVEL:
            ideal = exposure / 4          # saturated: the reading says nothing, back off
        elif m.level < MIN_LEVEL:
            ideal = exposure * 8
        else:
            if abs(m.level / target - 1) <= tol:
                converged = True
                break
            ideal = exposure * target / m.level

        new_t, new_drive, note = _choose(ideal, speeds, cfg["trim_with_led"], cfg["min_drive"], tol)
        raised = False
        while note.startswith("needs more") and iso * 2 <= cfg["max_iso"]:
            iso, ideal, raised = iso * 2, ideal / 2, True
            new_t, new_drive, note = _choose(ideal, speeds, cfg["trim_with_led"], cfg["min_drive"], tol)
        if raised:
            camera.set_iso(iso)
            seen.clear()
        stuck = (new_t, new_drive) == (t, drive)
        # Shutter only: two neighbouring speeds can straddle the target; keep the shorter one.
        straddling = not cfg["trim_with_led"] and new_t > t and (new_t, 1.0) in seen
        if stuck or straddling:
            converged = (not cfg["trim_with_led"] and not note and m.clipped <= 0.001
                         and MIN_LEVEL <= m.level <= target * (1 + tol))
            break
        t, drive = new_t, new_drive
    else:
        i = cfg["max_iterations"]
        note = note or "did not settle within max_iterations"

    light.off()
    return BandExposure(band, t, drive, m.level, m.clipped, i, converged, "" if converged else note, iso)

"""Simulated light and camera, so the capture logic can be tested without hardware."""
from __future__ import annotations

from pathlib import Path

import numpy as np

from .devices import Frame

# Canon full-stop shutter times expanded to 1/3 stops, 1/8000 s .. 30 s.
SHUTTER_SPEEDS = [float(f"{2.0 ** (k / 3):.4g}") for k in range(-39, 15)]


class SimLight:
    def __init__(self, bands: dict[str, dict[str, float]]):
        names = sorted({ch for chans in bands.values() for ch in chans}, key=lambda c: (len(c), c))
        # Channel radiant power spans ~40x, like real LED sets with weak UV/NIR ends.
        self.power = {ch: 40.0 ** (-abs(i - len(names) / 2) / (len(names) / 2))
                      for i, ch in enumerate(names)}
        self.best_focus = {ch: 0.15 * (i - len(names) / 2) for i, ch in enumerate(names)}
        self.channels: dict[str, float] = {}

    def set_channels(self, channels: dict[str, float]) -> None:
        for ch, v in channels.items():
            if ch not in self.power:
                raise KeyError(f"unknown channel {ch!r}")
            if not 0 <= v <= 1:
                raise ValueError(f"drive {v} out of range for {ch}")
        self.channels = dict(channels)

    def off(self) -> None:
        self.channels = {}

    def radiance(self) -> float:
        # Mildly nonlinear in drive, as real LED drivers are.
        return sum(self.power[ch] * v ** 1.1 for ch, v in self.channels.items())

    def focus_target(self) -> float:
        total = sum(self.channels.values())
        if not total:
            return 0.0
        return sum(self.best_focus[ch] * v for ch, v in self.channels.items()) / total


class SimCamera:
    BLACK, WHITE = 2048.0, 15283.0   # 14-bit, like a 5D Mark III raw
    GAIN = 4.0e5                     # counts per (radiance x second) on a perfect white

    def __init__(self, light: SimLight, shape: tuple[int, int] = (200, 300), seed: int = 0):
        self.light, self.shape = light, shape
        self.rng = np.random.default_rng(seed)
        self.shutter, self.focus = 1 / 60, 0.0
        self.patch_reflectance = 0.95
        self.iso = 100
        h, w = shape
        self.base = np.full(shape, 0.35)
        self.texture = 0.15 * np.sign(np.sin(np.arange(w) * 0.9))[None, :] * np.ones((h, 1))
        self.patch = (slice(int(h * 0.4), int(h * 0.6)), slice(int(w * 0.4), int(w * 0.6)))

    def shutter_speeds(self) -> list[float]:
        return list(SHUTTER_SPEEDS)

    def set_shutter(self, seconds: float) -> None:
        if seconds not in SHUTTER_SPEEDS:
            raise ValueError(f"{seconds} s is not a shutter speed this camera has")
        self.shutter = seconds

    def set_iso(self, iso: int) -> None:
        self.iso = iso

    def autofocus(self) -> None:
        self.focus = self.light.focus_target()

    def capture(self, stem: Path) -> Frame:
        defocus = self.focus - self.light.focus_target()
        scene = self.base + self.texture / (1 + 25 * defocus ** 2)
        scene[self.patch] = self.patch_reflectance   # card, centre of frame
        signal = self.GAIN * self.light.radiance() * self.shutter * scene * self.iso / 100
        raw = self.BLACK + self.rng.poisson(signal / 2) * 2 + self.rng.normal(0, 6, self.shape)
        raw = np.clip(raw, 0, self.WHITE).astype(np.uint16)
        path = Path(stem).with_suffix(".npy")
        path.parent.mkdir(parents=True, exist_ok=True)
        np.save(path, raw)
        return Frame(raw, self.BLACK, self.WHITE, path)

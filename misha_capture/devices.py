"""Device interfaces. Real backends and the simulator both implement these."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import numpy as np


@dataclass
class Frame:
    raw: np.ndarray      # 2-D sensor data, linear, before black subtraction
    black: float         # black level, same units as raw
    white: float         # saturation level, same units as raw
    path: Path | None = None  # where the camera's native file was saved


class Light(Protocol):
    def set_channels(self, channels: dict[str, float]) -> None:
        """Turn on exactly these channels at drive 0..1; all others off."""

    def off(self) -> None: ...


class Camera(Protocol):
    def shutter_speeds(self) -> list[float]:
        """Shutter times in seconds that the camera can be set to."""

    def set_shutter(self, seconds: float) -> None: ...

    def set_iso(self, iso: int) -> None: ...

    def capture(self, stem: Path) -> Frame:
        """Shoot one raw frame, save it as `stem` + native extension."""

    def autofocus(self) -> None: ...


def make_light(cfg: dict, sim: bool) -> Light:
    if sim:
        from .sim import SimLight
        return SimLight(cfg["bands"])
    from .iqled import IQLedLight
    return IQLedLight(cfg.get("light", {}).get("serial"))


def make_camera(cfg: dict, sim: bool, light: Light) -> Camera:
    if sim:
        from .sim import SimCamera
        return SimCamera(light)
    raise NotImplementedError("The Canon backend is not written yet. Run with --sim for now.")

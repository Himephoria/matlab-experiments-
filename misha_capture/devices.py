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

    def capture(self, stem: Path) -> Frame:
        """Shoot one raw frame, save it as `stem` + native extension."""

    def autofocus(self) -> None: ...


def make_devices(cfg: dict, sim: bool) -> tuple[Light, Camera]:
    if sim:
        from .sim import SimCamera, SimLight
        light = SimLight(cfg["bands"])
        return light, SimCamera(light)
    raise NotImplementedError(
        "Real iQ-LED / Canon backends are not written yet: they need the iQ-LED API "
        "header that ships with your licence and a choice of Canon control route "
        "(EDSDK, digiCamControl or gphoto2). Run with --sim for now."
    )

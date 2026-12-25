"""The project folder: every measurement gets its own timestamped folder holding the
raw Argyll files, the derived table and a meta.json. Nothing is overwritten; a name
resolves to its most recent folder."""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

import numpy as np

from . import __version__, spectrum

KINDS = ("charts", "whites", "lights", "filters", "signals", "cameras")
CONFIG = "i1kit.json"


class ProjectError(RuntimeError):
    pass


class Project:
    def __init__(self, root: Path):
        self.root = Path(root)

    def init(self, serial: str | None) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        cfg = self.config
        if serial:
            cfg["instrument_serial"] = serial
        (self.root / CONFIG).write_text(json.dumps(cfg, indent=2) + "\n")

    @property
    def config(self) -> dict:
        p = self.root / CONFIG
        return json.loads(p.read_text()) if p.exists() else {}

    def require(self) -> None:
        if not (self.root / CONFIG).exists():
            raise ProjectError(f"{self.root} is not an i1kit project (run `i1kit init` there, "
                               "or pass --project)")

    def new_dir(self, kind: str, name: str) -> Path:
        self.require()
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name):
            raise ProjectError(f"name '{name}': use letters, digits, '.', '_' and '-' only")
        d = self.root / kind / name / datetime.now().strftime("%Y%m%d-%H%M%S")
        d.mkdir(parents=True)  # fails rather than reuse an existing folder
        return d

    def names(self, kind: str) -> list[str]:
        d = self.root / kind
        return sorted(p.name for p in d.iterdir() if p.is_dir()) if d.exists() else []

    def latest(self, kind: str, name: str) -> Path:
        d = self.root / kind / name
        runs = sorted(p for p in d.iterdir() if p.is_dir()) if d.exists() else []
        if not runs:
            have = ", ".join(self.names(kind)) or "none yet"
            raise ProjectError(f"no {kind[:-1]} named '{name}' (have: {have})")
        return runs[-1]

    def save_meta(self, d: Path, **meta) -> None:
        meta = {"i1kit_version": __version__, "created": datetime.now().isoformat(timespec="seconds"),
                "instrument_serial": self.config.get("instrument_serial"), **meta}
        (d / "meta.json").write_text(json.dumps(meta, indent=2) + "\n")

    def meta(self, kind: str, name: str) -> dict:
        return json.loads((self.latest(kind, name) / "meta.json").read_text())

    def save_spectrum(self, d: Path, wl: np.ndarray, values: np.ndarray) -> None:
        spectrum.write_table(d / "spectrum.csv", wl, {"value": values})

    def spectrum(self, kind: str, name: str) -> tuple[np.ndarray, np.ndarray]:
        wl, cols = spectrum.read_table(self.latest(kind, name) / "spectrum.csv")
        return wl, cols["value"]

    def chart(self, name: str) -> tuple[np.ndarray, list[str], np.ndarray, dict]:
        """(wavelengths, labels in reading order, reflectance[n_patches, n_wl], meta)."""
        wl, cols = spectrum.read_table(self.latest("charts", name) / "reflectance.csv")
        return wl, list(cols), np.array(list(cols.values())), self.meta("charts", name)

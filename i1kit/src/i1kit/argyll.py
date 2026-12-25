"""Run ArgyllCMS spotread / chartread. Both are interactive console programs: they
talk to the operator (dial position, calibration, key presses) on the console they
inherit, so nothing here captures their output. Results are read back from the
files they write."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import numpy as np

from . import cgats

MODE_FLAGS = {"reflective": [], "tele": ["-p"], "ambient": ["-a"]}
DIAL = {
    "reflective": "dial to the white-tile position for calibration, then to the measuring position; "
                  "put the instrument flat on the patch",
    "tele": "dial to the projector position; point the instrument at the white card",
    "ambient": "dial to the ambient position (diffuser over the sensor); face it toward the light",
}


class ArgyllError(RuntimeError):
    pass


def tool(name: str, bin_dir: str | None = None) -> str:
    bin_dir = bin_dir or os.environ.get("I1KIT_ARGYLL_BIN")
    found = shutil.which(name, path=bin_dir) if bin_dir else shutil.which(name)
    if not found:
        raise ArgyllError(f"cannot find ArgyllCMS '{name}'. Put its bin folder on PATH, "
                          "or set I1KIT_ARGYLL_BIN, or pass --argyll-bin.")
    return found


def list_ports(bin_dir: str | None = None) -> list[str]:
    """Instruments spotread can see, as it lists them under -c in its usage text."""
    p = subprocess.run([tool("spotread", bin_dir), "-?"], capture_output=True, text=True)
    ports, inside = [], False
    for line in (p.stdout + p.stderr).splitlines():
        if line.lstrip().startswith("-c listno"):
            inside = True
        elif inside and line.startswith("    "):
            ports.append(line.strip())
        elif inside:
            break
    return [x for x in ports if "No ports found" not in x]


def spot(mode: str, out_sp: Path, hires: bool = False, bin_dir: str | None = None,
         ask=input) -> tuple[np.ndarray, np.ndarray]:
    """Take one reading with spotread and return (wavelengths, values).

    `spotread -O` does *either* a calibration *or* one measurement and then exits, so
    the first run may only calibrate. Runs after the first add -N (reuse the
    calibration just made) and repeat until the spectrum file appears."""
    out_sp = Path(out_sp)
    base = [tool("spotread", bin_dir), *MODE_FLAGS[mode], *(["-H"] if hires else [])]
    print(f"\n[i1kit] {mode} reading -> {out_sp.name}\n[i1kit] {DIAL[mode]}")
    first = True
    while True:
        cmd = [*base, *([] if first else ["-N"]), "-O", str(out_sp)]
        print("[i1kit] running:", " ".join(cmd))
        subprocess.run(cmd)
        if out_sp.exists():
            wl, values = cgats.read_sp(out_sp)
            if not np.all(np.isfinite(values)) or values.max() <= 0:
                raise ArgyllError(f"{out_sp} holds no usable signal")
            return wl, values
        first = False
        answer = ask("[i1kit] no reading was saved (spotread only calibrated, or the reading "
                     "failed, e.g. saturated). Enter = measure now, q = give up: ")
        if answer.strip().lower() == "q":
            raise ArgyllError("no reading taken")


def chart(ti2: Path, hires: bool = False, resume: bool = False,
          bin_dir: str | None = None) -> Path:
    """Read a chart patch by patch with chartread and return the .ti3 path."""
    ti2 = Path(ti2)
    cmd = [tool("chartread", bin_dir), "-v", "-p", "-S",
           *(["-H"] if hires else []), *(["-r"] if resume else []), ti2.stem]
    print("[i1kit] running:", " ".join(cmd), f"(in {ti2.parent})")
    print("[i1kit] chartread prompts patch by patch; 'd' saves and exits, 'q' quits.")
    subprocess.run(cmd, cwd=ti2.parent)
    ti3 = ti2.with_suffix(".ti3")
    if not ti3.exists():
        raise ArgyllError("chartread wrote no .ti3")
    return ti3

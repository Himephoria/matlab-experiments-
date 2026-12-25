from __future__ import annotations

import argparse
import tomllib
from pathlib import Path

from .devices import make_camera, make_light
from .session import calibrate_all, capture_set, focus_check


def main() -> None:
    p = argparse.ArgumentParser(prog="misha_capture")
    p.add_argument("step", choices=["channels", "calibrate", "calibrate-flat", "focus-check", "target", "flat", "dark"])
    p.add_argument("--config", type=Path, default=Path("capture_config.toml"))
    p.add_argument("--out", type=Path, help="session folder")
    p.add_argument("--sim", action="store_true", help="use simulated light and camera")
    args = p.parse_args()

    cfg = tomllib.loads(args.config.read_text())
    light = make_light(cfg, args.sim)
    if args.step == "channels":
        for ch, wl in light.channel_wavelengths().items():
            print(f"{ch:3d}  {wl:7.1f} nm")
        light.close()
        return
    if args.out is None:
        p.error("--out is required for this step")
    camera = make_camera(cfg, args.sim, light)
    if args.step in ("calibrate", "calibrate-flat"):
        results = calibrate_all(camera, light, cfg, args.out, flat=args.step == "calibrate-flat")
        if not all(r.converged for r in results):
            raise SystemExit(1)
    elif args.step == "focus-check":
        focus_check(camera, light, cfg, args.out)
    else:
        capture_set(camera, light, cfg, args.out, args.step)


if __name__ == "__main__":
    main()

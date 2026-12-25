import copy
import tomllib
from pathlib import Path

import pytest

from misha_capture.devices import make_devices
from misha_capture.exposure import calibrate_band
from misha_capture.session import calibrate_all, capture_set, focus_check

CFG = tomllib.loads((Path(__file__).parent.parent / "capture_config.toml").read_text())
CFG["exposure"]["settle_s"] = 0


@pytest.fixture
def cfg():
    return copy.deepcopy(CFG)


def test_every_band_lands_on_target(cfg, tmp_path):
    light, camera = make_devices(cfg, sim=True)
    results = calibrate_all(camera, light, cfg, tmp_path)
    e = cfg["exposure"]
    for r in results:
        assert r.converged, r
        assert abs(r.level / e["target"] - 1) <= e["tolerance"]
        assert r.clipped == 0 and 0 < r.drive <= 1


def test_shutter_only_never_exceeds_target(cfg, tmp_path):
    cfg["exposure"]["trim_with_led"] = False
    light, camera = make_devices(cfg, sim=True)
    e = cfg["exposure"]
    for r in calibrate_all(camera, light, cfg, tmp_path):
        assert r.converged and r.drive == 1.0, r
        # within one third-stop below target, never above
        assert e["target"] / 1.30 <= r.level <= e["target"] * (1 + e["tolerance"])


@pytest.mark.parametrize("start", [30.0, 1 / 8000])
def test_recovers_from_bad_first_guess(cfg, tmp_path, start):
    light, camera = make_devices(cfg, sim=True)
    r = calibrate_band(camera, light, "ch08", cfg["bands"]["ch08"], cfg["exposure"], start, tmp_path)
    assert r.converged, r


def test_band_too_dim_is_reported_not_hidden(cfg, tmp_path):
    light, camera = make_devices(cfg, sim=True)
    light.power["ch01"] = 1e-9
    r = calibrate_band(camera, light, "ch01", cfg["bands"]["ch01"], cfg["exposure"], 1.0, tmp_path)
    assert not r.converged and "longest shutter" in r.note


def test_capture_refuses_uncalibrated_bands(cfg, tmp_path):
    light, camera = make_devices(cfg, sim=True)
    light.power["ch01"] = 1e-9
    calibrate_all(camera, light, cfg, tmp_path)
    with pytest.raises(RuntimeError, match="ch01"):
        capture_set(camera, light, cfg, tmp_path, "target")


def test_flat_dark_and_focus(cfg, tmp_path):
    light, camera = make_devices(cfg, sim=True)
    calibrate_all(camera, light, cfg, tmp_path)

    once = {r["band"]: r["relative"] for r in focus_check(camera, light, cfg, tmp_path)}
    assert once["ch08"] > 0.9 and once["ch01"] < 0.6   # chromatic focus shift shows up

    cfg["focus"]["mode"] = "per_band"
    per_band = focus_check(camera, light, cfg, tmp_path)
    assert min(r["relative"] for r in per_band) > 0.8

    assert all(r["frame_clipped"] == 0 for r in capture_set(camera, light, cfg, tmp_path, "flat"))
    assert all(r["frame_p99.9"] < 0.01 for r in capture_set(camera, light, cfg, tmp_path, "dark"))

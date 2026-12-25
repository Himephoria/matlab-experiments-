import copy
import tomllib
from pathlib import Path

import pytest

from misha_capture.devices import make_camera, make_light
from misha_capture.exposure import calibrate_band
from misha_capture.session import select_pass, calibrate_all, capture_set, focus_check

CFG = tomllib.loads((Path(__file__).parent.parent / "capture_config.toml").read_text())
CFG["frames"] = {"target": 1, "flat": 2, "dark": 2, "max_per_band": 6}
CFG["exposure"] |= {"settle_s": 0, "mode": "card", "iso": 100, "roi": {"cx": 0.5, "cy": 0.5, "w": 0.08, "h": 0.08}}
TARGET = CFG["exposure"]["white_level"] * CFG["exposure"]["card_reflectance"]


def make_devices(cfg, sim):
    light = make_light(cfg, sim)
    return light, make_camera(cfg, sim, light)


@pytest.fixture
def cfg():
    return copy.deepcopy(CFG)


def test_every_band_lands_on_target(cfg, tmp_path):
    light, camera = make_devices(cfg, sim=True)
    results = calibrate_all(camera, light, cfg, tmp_path)
    e = cfg["exposure"]
    for r in results:
        assert r.converged, r
        assert abs(r.level / TARGET - 1) <= e["tolerance"]
        assert r.clipped == 0 and 0 < r.drive <= 1


def test_shutter_only_never_exceeds_target(cfg, tmp_path):
    cfg["exposure"]["trim_with_led"] = False
    light, camera = make_devices(cfg, sim=True)
    e = cfg["exposure"]
    for r in calibrate_all(camera, light, cfg, tmp_path):
        assert r.converged and r.drive == 1.0, r
        # within one third-stop below target, never above
        assert TARGET / 1.30 <= r.level <= TARGET * (1 + e["tolerance"])


@pytest.mark.parametrize("start", [30.0, 1 / 8000])
def test_recovers_from_bad_first_guess(cfg, tmp_path, start):
    light, camera = make_devices(cfg, sim=True)
    r = calibrate_band(camera, light, "ch08", cfg["bands"]["ch08"], cfg["exposure"] | {"target": TARGET}, start, tmp_path)
    assert r.converged, r


def test_band_too_dim_is_reported_not_hidden(cfg, tmp_path):
    light, camera = make_devices(cfg, sim=True)
    light.power["1"] = 1e-9
    r = calibrate_band(camera, light, "ch01", cfg["bands"]["ch01"], cfg["exposure"] | {"target": TARGET}, 1.0, tmp_path)
    assert not r.converged and "longest shutter" in r.note


def test_capture_refuses_uncalibrated_bands(cfg, tmp_path):
    light, camera = make_devices(cfg, sim=True)
    light.power["1"] = 1e-9
    calibrate_all(camera, light, cfg, tmp_path)
    with pytest.raises(RuntimeError, match="ch01"):
        capture_set(camera, light, cfg, tmp_path, "target")


def test_flat_dark_and_focus(cfg, tmp_path):
    light, camera = make_devices(cfg, sim=True)
    calibrate_all(camera, light, cfg, tmp_path)

    cfg["focus"]["mode"] = "once"
    once = {r["band"]: r["relative"] for r in focus_check(camera, light, cfg, tmp_path)}
    assert once["ch08"] > 0.9 and once["ch01"] < 0.6   # chromatic focus shift shows up

    cfg["focus"]["mode"] = "per_band"
    per_band = focus_check(camera, light, cfg, tmp_path)
    assert min(r["relative"] for r in per_band) > 0.8

    assert all(r["frame_clipped"] == 0 for r in capture_set(camera, light, cfg, tmp_path, "flat"))
    assert all(r["frame_p99.9"] < 0.01 for r in capture_set(camera, light, cfg, tmp_path, "dark"))


def test_dark_card_at_raised_white_level_needs_and_gets_flat_calibration(cfg, tmp_path):
    # 18 % card pushed up for a dark object: a white board at that exposure would clip.
    cfg["exposure"] |= {"card_reflectance": 0.18, "white_level": 3.0}
    light, camera = make_devices(cfg, sim=True)
    camera.patch_reflectance = 0.18
    obj = calibrate_all(camera, light, cfg, tmp_path)
    assert all(r.converged and abs(r.level / 0.54 - 1) <= 0.03 for r in obj)

    camera.patch_reflectance = 0.95          # white board in place
    assert any(r["frame_clipped"] > 0 for r in capture_set(camera, light, cfg, tmp_path, "flat"))
    flat = calibrate_all(camera, light, cfg, tmp_path, flat=True)
    assert all(r.converged for r in flat)
    assert all(r["frame_clipped"] == 0 for r in capture_set(camera, light, cfg, tmp_path, "flat"))

    shutters = {r.shutter for r in obj} | {r.shutter for r in flat}
    darks = capture_set(camera, light, cfg, tmp_path, "dark")
    assert {d["shutter"] for d in darks} == shutters and len(darks) == 2 * len(shutters)


def test_impossible_target_is_rejected(cfg, tmp_path):
    cfg["exposure"] |= {"card_reflectance": 0.90, "white_level": 1.5}
    light, camera = make_devices(cfg, sim=True)
    with pytest.raises(ValueError, match="card_reflectance"):
        calibrate_all(camera, light, cfg, tmp_path)


def test_object_mode_exposes_for_the_object_and_records_the_card(cfg, tmp_path):
    cfg["exposure"] |= {"mode": "object", "object_roi": {"cx": 0.5, "cy": 0.2, "w": 0.9, "h": 0.3}}
    light, camera = make_devices(cfg, sim=True)
    camera.patch_reflectance = 0.18                       # grey card darker than the object (max 0.50)
    for r in calibrate_all(camera, light, cfg, tmp_path):
        assert r.converged and abs(r.level / 0.90 - 1) <= 0.03, r
    for row in capture_set(camera, light, cfg, tmp_path, "target"):
        assert row["card_clipped"] == 0
        assert abs(row["card_level"] / (0.90 * 0.18 / 0.50) - 1) < 0.08   # p99.9 sits on noise peaks

    camera.patch_reflectance = 0.99                       # white standard: brighter than the object, clips
    assert all(row["card_clipped"] > 0 for row in capture_set(camera, light, cfg, tmp_path, "target"))


def test_passes_keep_their_own_bands_settings_and_files(cfg, tmp_path):
    cfg["passes"] = {"a": {"filter": "none", "bands": ["ch01", "ch02"]},
                     "b": {"filter": "IR pass", "bands": ["ch16"], "exposure": {"white_level": 0.5}}}
    light, camera = make_devices(cfg, sim=True)
    for name, n in (("a", 2), ("b", 1)):
        sub, out = select_pass(cfg, name, tmp_path)
        assert len(calibrate_all(camera, light, sub, out)) == n
        assert len(capture_set(camera, light, sub, out, "target")) == n
    assert (tmp_path / "a" / "target" / "ch02.npy").exists() and not (tmp_path / "b" / "target" / "ch02.npy").exists()
    assert sub["exposure"]["white_level"] == 0.5 and cfg["exposure"]["white_level"] == 0.88
    with pytest.raises(KeyError, match="nope"):
        select_pass(cfg | {"passes": {"c": {"filter": "x", "bands": ["nope"]}}}, "c", tmp_path)


def test_frames_per_band_and_iso(cfg, tmp_path):
    cfg["exposure"] |= {"iso": 800, "max_iso": 800}
    cfg["frames"]["target"] = 3
    light, camera = make_devices(cfg, sim=True)
    at_800 = calibrate_all(camera, light, cfg, tmp_path)
    rows = capture_set(camera, light, cfg, tmp_path, "target")
    assert len(rows) == 3 * len(cfg["bands"]) and len({r["file"] for r in rows}) == len(rows)
    assert all(r["iso"] == 800 and r["frame_clipped"] == 0 for r in rows)

    cfg["exposure"]["iso"] = 100
    at_100 = calibrate_all(camera, light, cfg, tmp_path)
    for a, b in zip(at_800, at_100):   # 3 stops more gain, 3 stops less exposure
        assert abs(b.shutter * b.drive / (a.shutter * a.drive) / 8 - 1) < 0.15


def test_dim_band_gets_higher_iso_instead_of_failing(cfg, tmp_path):
    light, camera = make_devices(cfg, sim=True)
    light.power["1"] = 2.5e-4            # needs about 2 minutes at ISO 100
    results = calibrate_all(camera, light, cfg, tmp_path)
    assert all(r.converged for r in results)
    assert results[0].iso in (400, 800) and all(r.iso == 100 for r in results[1:])
    rows = capture_set(camera, light, cfg, tmp_path, "target")
    assert rows[0]["iso"] == results[0].iso and rows[0]["frame_clipped"] == 0
    per_band = {b: sum(r["band"] == b for r in rows) for b in cfg["bands"]}
    assert per_band["ch01"] == min(6, results[0].iso // 100)      # dim band is stacked, capped
    assert all(n == 1 for b, n in per_band.items() if b != "ch01")
    darks = capture_set(camera, light, cfg, tmp_path, "dark")
    assert {(d["iso"], d["shutter"]) for d in darks} == {(r.iso, r.shutter) for r in results}

"""End-to-end on a simulated bench: six LED channels, a 5 x 6 chart, a white card, a
filter and a three-channel camera. Files are written in the layouts ArgyllCMS and
Beyond RGB use, then pushed through the command line with the --import options."""

import csv

import numpy as np
import pytest

from i1kit import btrgb, camera, cgats, spectrum
from i1kit.cli import main

WL = spectrum.GRID_10NM
ROWS, COLS = 5, 6
LEDS = {"violet": 425, "blue": 460, "cyan": 500, "lime": 550, "amber": 595, "red": 635}


def gauss(center, width):
    return np.exp(-0.5 * ((WL - center) / width) ** 2)


def write_sp(path, values, norm=1.0):
    lines = ["SPECT", "", 'ORIGINATOR "Argyll CMS"', 'KEYWORD "SPECTRAL_BANDS"',
             f'SPECTRAL_BANDS "{len(WL)}"', f'SPECTRAL_START_NM "{WL[0]:.6f}"',
             f'SPECTRAL_END_NM "{WL[-1]:.6f}"', f'SPECTRAL_NORM "{norm:.6f}"', "",
             *(f'KEYWORD "SPEC_{int(w)}"' for w in WL),
             f"NUMBER_OF_FIELDS {len(WL)}", "BEGIN_DATA_FORMAT",
             " ".join(f"SPEC_{int(w)}" for w in WL), "END_DATA_FORMAT", "",
             "NUMBER_OF_SETS 1", "BEGIN_DATA", " ".join(f"{v * norm:.6f}" for v in values), "END_DATA"]
    path.write_text("\n".join(lines) + "\n")
    return str(path)


def write_ti3(path, labels, refl):
    fields = ["SAMPLE_ID", "SAMPLE_LOC", "XYZ_X", "XYZ_Y", "XYZ_Z", *(f"SPEC_{int(w)}" for w in WL)]
    lines = ["CTI3   ", "", 'ORIGINATOR "Argyll chartread"', 'SPECTRAL_BANDS "36"',
             'SPECTRAL_START_NM "380.000000"', 'SPECTRAL_END_NM "730.000000"', "",
             f"NUMBER_OF_FIELDS {len(fields)}", "BEGIN_DATA_FORMAT", " ".join(fields),
             "END_DATA_FORMAT", "", f"NUMBER_OF_SETS {len(labels)}", "BEGIN_DATA"]
    for i, (label, r) in enumerate(zip(labels, refl), 1):
        lines.append(f'{i} "{label}" 1 1 1 ' + " ".join(f"{100 * v:.5f}" for v in r))
    path.write_text("\n".join(lines + ["END_DATA"]) + "\n")
    return str(path)


@pytest.fixture
def bench(tmp_path):
    rng = np.random.default_rng(7)
    n = ROWS * COLS
    refl = np.clip(0.45 + sum(rng.normal(0, 0.25, (n, 1)) * np.cos(np.pi * k * (WL - 380) / 350)
                              for k in range(5)) / 2, 0.02, 0.95)
    world = {
        "refl": refl,
        "card": 0.88 + 0.03 * (WL - 380) / 350,
        "leds": {k: 5 * gauss(c, 14) for k, c in LEDS.items()},
        "filter": 0.2 + 0.7 / (1 + np.exp(-(WL - 520) / 12)),
        "q": np.array([gauss(600, 35) + 0.1 * gauss(440, 20), gauss(540, 40), gauss(460, 30)]),
        "proj": str(tmp_path / "proj"),
        "tmp": tmp_path,
    }
    run = lambda *args: main(["--project", world["proj"], *args])
    world["run"] = run
    run("init", "--serial", "SIM-1")
    labels = [f"{'ABCDEF'[c]}{r + 1}" for r in range(ROWS) for c in range(COLS)]
    world["labels"] = labels
    run("chart", "cc", "--rows", str(ROWS), "--cols", str(COLS),
        "--import-ti3", write_ti3(tmp_path / "cc.ti3", labels, refl))
    run("white", "card", "--import-sp", write_sp(tmp_path / "card.sp", world["card"], norm=100))
    for name, spd in world["leds"].items():  # what a tele reading of the card would return
        run("light", name, "--white", "card", "--import-sp", write_sp(tmp_path / f"{name}.sp", spd * world["card"]))
    led = world["leds"]["lime"] * world["card"]
    run("filter", "gel", "--import-sp", write_sp(tmp_path / "open.sp", led + 0.05),
        write_sp(tmp_path / "filt.sp", (led + 0.05) * world["filter"]))
    return world


def signals_csv(world, gains=None, noise=0.002, seed=1):
    rng = np.random.default_rng(seed)
    path = world["tmp"] / "signals.csv"
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["light", "patch", "ch1", "ch2", "ch3"])
        for i, (name, spd) in enumerate(world["leds"].items()):
            s = (spd * world["refl"]) @ world["q"].T
            s = s * (1 + rng.normal(0, noise, s.shape)) * (gains[i] if gains is not None else 1)
            for label, row in zip(world["labels"], s):
                w.writerow([name, label, *row])
    return str(path)


def test_parsers_and_storage(bench):
    from i1kit.project import Project
    pr = Project(bench["proj"])
    wl, labels, refl, meta = pr.chart("cc")
    assert labels == bench["labels"] and np.allclose(refl, bench["refl"], atol=1e-6)
    assert meta["instrument_serial"] == "SIM-1" and meta["positions"][7] == [1, 1]
    assert np.allclose(pr.spectrum("whites", "card")[1], bench["card"], atol=1e-6)
    assert np.allclose(pr.spectrum("lights", "red")[1], bench["leds"]["red"], atol=1e-4)
    assert np.allclose(pr.spectrum("filters", "gel")[1], bench["filter"], atol=1e-3)


def test_remeasuring_keeps_the_old_reading(bench):
    import time
    from i1kit.project import Project
    time.sleep(1.1)
    bench["run"]("white", "card", "--import-sp", write_sp(bench["tmp"] / "card2.sp", bench["card"] * 0.5, norm=100))
    runs = sorted((Project(bench["proj"]).root / "whites" / "card").iterdir())
    assert len(runs) == 2
    assert np.allclose(Project(bench["proj"]).spectrum("whites", "card")[1], bench["card"] * 0.5, atol=1e-6)


def test_camera_fit_predicts_held_out_patches_and_new_lights(bench, capsys):
    from i1kit.project import Project
    bench["run"]("signals", "shots", signals_csv(bench))
    bench["run"]("camera-fit", "cam", "--signals", "shots", "--chart", "cc")
    meta = Project(bench["proj"]).meta("cameras", "cam")
    assert max(meta["holdout_rel_rms"]) < 0.02
    # a mix of two channels through the filter, never photographed
    out = bench["tmp"] / "pred.csv"
    bench["run"]("predict", "--camera", "cam", "--chart", "cc", "--light", "lime:0.5",
                 "--light", "red", "--filter", "gel", "--out", str(out))
    pred = np.array([[float(x) for x in r[1:]] for r in list(csv.reader(open(out)))[1:]])
    spd = (0.5 * bench["leds"]["lime"] + bench["leds"]["red"]) * bench["filter"]
    truth = (spd * bench["refl"]) @ bench["q"].T
    assert camera.rel_rms(pred, truth).max() < 0.03


def test_free_gain_fits_signals_scaled_per_light(bench):
    from i1kit.project import Project
    gains = np.array([1.0, 0.4, 2.5, 0.8, 1.7, 0.6])
    bench["run"]("signals", "ff", signals_csv(bench, gains=gains))
    bench["run"]("camera-fit", "free", "--signals", "ff", "--chart", "cc", "--free-gain")
    assert max(Project(bench["proj"]).meta("cameras", "free")["holdout_rel_rms"]) < 0.02


def test_beyond_rgb_reference_layout(bench):
    out = bench["tmp"] / "ref.csv"
    bench["run"]("export-btrgb", "cc", str(out))
    rows = list(csv.reader(open(out)))
    assert rows[0][:7] == ["Wavelength (nm)", "A:1", "A:2", "A:3", "A:4", "A:5", "B:1"]
    assert len(rows) == 37 and len(rows[0]) == 31
    # column B, row 1 of the chart is the second patch read (reading order is by rows)
    assert np.allclose([float(r[6]) for r in rows[1:]], bench["refl"][1], atol=1e-4)


def test_beyond_rgb_patch_averages(bench):
    sig = np.arange(2 * 30 * 3, dtype=float).reshape(2, 30, 3) / 100
    lines = ["M_color", "1,0,0,0,0,0", "0,1,0,0,0,0", "0,0,1,0,0,0", "", "M_color_offset",
             "0,0,0,0,0,0", "", "color_patch_avgs"]
    lines += [",".join(f"{v}" for v in sig[l, :, c]) for l in range(2) for c in range(3)] + [""]
    path = bench["tmp"] / "BeyondRGB_M_color_x.csv"
    path.write_text("\n".join(lines) + "\n")
    assert np.allclose(btrgb.read_patch_avgs(path), sig)
    bench["run"]("signals", "bt", str(path), "--btrgb", "--chart", "cc", "--lights", "blue", "red")


def test_cct_and_duv():
    for t in (2856.0, 5000.0, 6500.0):
        cct, duv = spectrum.cct_duv(WL, spectrum._planck(WL, t))
        assert abs(cct - t) < 2 and abs(duv) < 1e-5
    green = spectrum._planck(WL, 5000.0) * (1 + 0.2 * gauss(540, 30))
    assert spectrum.cct_duv(WL, green)[1] > 0.003


def test_ti2_roundtrip(tmp_path):
    cgats.write_ti2(tmp_path / "c.ti2", ["A1", "B1"], originator="x", instrument="X-Rite ColorMunki")
    c = cgats.parse((tmp_path / "c.ti2").read_text())
    assert c.keywords["TARGET_INSTRUMENT"] == "X-Rite ColorMunki" and c.column("SAMPLE_LOC") == ["A1", "B1"]

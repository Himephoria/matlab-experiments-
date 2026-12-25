"""Synthetic layouts only (no vendor data). Run: python -m pytest i1io_scan/tests"""
import json, math, sys
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gt2i1io as g

COLS = "ABCDEFGHIJKLM"

def make_ini(path, kind, broken=False, blocks=False):
    """13 x 10 grid, pitch 15 mm across and 13.5 mm down, in a 195 x 139.5 mm frame."""
    roi, lab, n = [], [], 0
    for r in range(10):
        for c in range(13):
            if blocks and 4 <= c <= 8 and 3 <= r <= 6:
                continue
            n += 1
            u, v = (c + 0.5) / 13, (r + 0.5) / 10 + (0.08 if blocks and r >= 5 else 0)
            if blocks: v /= 1.1
            if broken and r == 8 and c == 1: v = 2.1
            if broken == "row" and r == 8: v = 2.1 if c in (1, 2) else (v if c == 0 else v - 0.045)
            x, y = {"A": (u, v), "B": (u - .5, v - .5), "C": (100 * u - 50, 100 * v - 50)}[kind]
            roi.append(f'RGB_ROI_{n} = "{x:.4f},{y:.4f}"')
            lab.append(f'Patch_{COLS[c]}{r} = "{20 + 6 * r:.2f},{c - 6:.2f},0.00,999"')
    text = "[Limits]\nPatch_59 = \"246.0,246.0,246.0\"\n[ROI Parameters]\nHeight = \"1395.000\"\n" \
           "Width = \"1950.000\"\nCircle_Diameter = \"40.000\"\n" + "\n".join(roi) + \
           "\n[CIELab Values]\nLab Source = \"Profile\"\n" + "\n".join(lab) + "\n"
    path.write_bytes(text.replace("\n", "\r\n").encode("utf-8-sig"))
    return path

def convert(tmp_path, ini, *extra):
    g.main(["convert", str(ini), "-o", str(tmp_path), "--stem", "t",
            "--span", "A0", "M0", "180", "--span", "A0", "A9", "121.5", *extra])
    return json.loads((tmp_path / "t.i1io.json").read_text())

def table_mm(doc, page_mm):            # ChromIQ's rule, written out independently
    return (doc["paper_mm"][1] - page_mm[1], page_mm[0])

@pytest.mark.parametrize("kind,name", [("A", "fraction from top-left"), ("B", "centred fraction"), ("C", "centred percent")])
def test_conventions_and_geometry(tmp_path, kind, name):
    ini = make_ini(tmp_path / "x.ini", kind)
    patches, _ = g.read_ini(ini)
    assert g.detect_convention(patches) == name and len(patches) == 130
    doc = convert(tmp_path, ini)
    pos = {q["loc"]: table_mm(doc, q["centre_mm"]) for s in doc["pages"][0]["strips"] for q in s["patches"]}
    for c in range(13):
        for r in range(10):
            x, y = pos[f"{COLS[c]}{r}"]
            assert x == pytest.approx(10 + 15 * c, abs=0.02)     # left -> right
            assert y == pytest.approx(10 + 13.5 * r, abs=0.02)   # back -> front
    d, w = doc["paper_mm"]
    assert (w, d) == (pytest.approx(200), pytest.approx(141.5)) and d <= 230 and w <= 320
    strips = doc["pages"][0]["strips"]
    assert len(strips) == 10
    for s in strips:
        ys = [q["centre_mm"][1] for q in s["patches"]]
        assert ys == sorted(ys, reverse=True)                    # visited left to right
        assert all(q["centre_mm"][0] == pytest.approx(s["x_mm"], abs=0.02) for q in s["patches"])
        assert 0 <= s["run_mm"][0] < min(ys) and max(ys) < s["run_mm"][1] <= w
    a = [table_mm(doc, p["page_mm"]) for p in doc["pages"][0]["aim_points"]]
    assert a == [pos["A0"], pos["A9"], pos["M9"]]                # back-left, front-left, front-right
    assert [p["corner_on_table"] for p in doc["pages"][0]["aim_points"]] == ["top-left", "bottom-left", "bottom-right"]
    assert [(p["target"], p["patch"]) for p in doc["pages"][0]["aim_points"]] == [("patch", "A0"), ("patch", "A9"), ("patch", "M9")]
    ids = [q["sample_id"] for s in strips for q in s["patches"]]
    assert sorted(ids) == list(range(1, 131))

@pytest.mark.parametrize("broken", [True, "row"])
def test_broken_row_is_refused_then_regularised(tmp_path, broken, capsys):
    ini = make_ini(tmp_path / "x.ini", "B", broken=broken)
    with pytest.raises(SystemExit, match="look wrong"):
        convert(tmp_path, ini)
    with pytest.raises(SystemExit, match="outside the chart"):
        convert(tmp_path, ini, "--keep-positions")
    if broken == "row":                       # every patch of the row is named, not just one
        out = capsys.readouterr().out
        assert all(f"! {c}8:" in out for c in COLS)
    doc = convert(tmp_path, ini, "--regular-grid")
    pos = {q["loc"]: table_mm(doc, q["centre_mm"]) for s in doc["pages"][0]["strips"] for q in s["patches"]}
    for c in range(13):
        assert pos[f"{COLS[c]}8"] == (pytest.approx(10 + 15 * c, abs=0.05), pytest.approx(118, abs=0.05))
    assert len(doc["pages"][0]["strips"]) == 10

def test_number_names_with_broken_entry_refused(tmp_path):
    ini = make_ini(tmp_path / "x.ini", "B", broken=True)
    with pytest.raises(SystemExit, match="look wrong|outside"):
        g.main(["convert", str(ini), "-o", str(tmp_path), "--number-names", "--frame-mm", "195", "135"])

def test_letter_is_row_naming(tmp_path):
    ini = make_ini(tmp_path / "x.ini", "A")
    t = ini.read_bytes().decode("utf-8-sig")
    import re
    # rename so the letter counts rows and the number counts columns
    t = re.sub(r"Patch_([A-M])(\d)", lambda m: f"Patch_{'ABCDEFGHIJ'[int(m.group(2))]}{ord(m.group(1)) - 64}", t)
    ini.write_text(t)
    doc = g.main(["convert", str(ini), "-o", str(tmp_path), "--stem", "t", "--frame-mm", "195", "135"])
    doc = json.loads((tmp_path / "t.i1io.json").read_text())
    assert len(doc["pages"][0]["strips"]) == 10 and len(doc["pages"][0]["strips"][0]["patches"]) == 13

def test_jitter_and_half_mm_rows(tmp_path):
    ini = make_ini(tmp_path / "x.ini", "A")
    lines = ini.read_bytes().decode("utf-8-sig").splitlines()
    import random; rnd = random.Random(1)
    for i, l in enumerate(lines):
        if l.startswith("RGB_ROI"):
            k, v = l.split(" = "); x, y = v.strip('"').split(",")
            lines[i] = f'{k} = "{float(x) + rnd.uniform(-2e-4, 2e-4):.5f},{float(y) + rnd.uniform(-2e-4, 2e-4):.5f}"'
    ini.write_text("\n".join(lines))
    for extra in ([], ["--number-names"]):
        g.main(["convert", str(ini), "-o", str(tmp_path), "--stem", "t", "--frame-mm", "195", "135", *extra])
        doc = json.loads((tmp_path / "t.i1io.json").read_text())
        assert [len(s["patches"]) for s in doc["pages"][0]["strips"]] == [13] * 10

def test_span_checks(tmp_path):
    ini = make_ini(tmp_path / "x.ini", "A")
    base = ["convert", str(ini), "-o", str(tmp_path), "--span", "A0", "A9", "121.5"]
    with pytest.raises(SystemExit, match="above 0"):
        g.main(base + ["--span", "A0", "M0", "-180"])
    with pytest.raises(SystemExit, match="disagree"):
        g.main(base + ["--span", "A0", "M0", "180", "--span", "A1", "M1", "170"])
    g.main(base + ["--span", "A0", "M0", "180,0"])

def test_missing_roi_and_name_mismatch(tmp_path):
    ini = make_ini(tmp_path / "x.ini", "A")
    t = ini.read_bytes().decode("utf-8-sig")
    (tmp_path / "gap.ini").write_text(t.replace('RGB_ROI_7 =', 'XRGB_ROI_7 ='))
    with pytest.raises(SystemExit, match="missing"):
        g.main(["inspect", str(tmp_path / "gap.ini")])
    (tmp_path / "lab.ini").write_text(t.replace('Patch_C0 =', 'Other_C0 ='))
    with pytest.raises(SystemExit, match="number-names"):
        g.main(["inspect", str(tmp_path / "lab.ini")])
    (tmp_path / "u16.ini").write_text(t, encoding="utf-16")
    g.main(["inspect", str(tmp_path / "u16.ini")])

def test_aims_must_cover_blocks(tmp_path):
    ini = make_ini(tmp_path / "x.ini", "A", blocks=True)
    with pytest.raises(SystemExit, match="ChromIQ allows 20 mm"):
        convert(tmp_path, ini, "--aim", "D0", "D9", "H9")

def test_blocks_keep_uneven_gaps(tmp_path):
    ini = make_ini(tmp_path / "x.ini", "A", blocks=True)
    doc = convert(tmp_path, ini)
    pos = {q["loc"]: table_mm(doc, q["centre_mm"]) for s in doc["pages"][0]["strips"] for q in s["patches"]}
    assert len(pos) == 110 and "E4" not in pos
    assert pos["A5"][1] - pos["A4"][1] > 1.5 * (pos["A4"][1] - pos["A3"][1])

def test_needs_scale_and_fits_table(tmp_path):
    ini = make_ini(tmp_path / "x.ini", "A")
    with pytest.raises(SystemExit, match="need the size"):
        g.main(["convert", str(ini), "-o", str(tmp_path)])
    with pytest.raises(SystemExit, match="read in parts"):
        g.main(["convert", str(ini), "-o", str(tmp_path), "--frame-mm", "400", "200"])
    with pytest.raises(SystemExit, match="mm apart"):
        g.main(["convert", str(ini), "-o", str(tmp_path), "--frame-mm", "60", "45"])

def test_ti2(tmp_path):
    ini = make_ini(tmp_path / "x.ini", "C")
    convert(tmp_path, ini, "--expected-from-lab")
    lines = (tmp_path / "t.ti2").read_text().splitlines()
    assert lines[0].startswith("CTI2") and 'TARGET_INSTRUMENT "X-Rite i1iO"' in lines
    rows = lines[lines.index("BEGIN_DATA") + 1:lines.index("END_DATA")]
    assert len(rows) == 130 and rows[0].split()[:2] == ["1", '"A0"']
    Y = float(rows[0].split()[6]); assert Y == pytest.approx(2.99, abs=0.02)   # L* 20
    assert len({tuple(r.split()[2:5]) for r in rows}) > 50                      # RGB differs per patch
    with pytest.raises(SystemExit, match="no usable Lab"):
        g.main(["convert", str(ini), "-o", str(tmp_path), "--number-names", "--frame-mm", "195", "135", "--expected-from-lab"])

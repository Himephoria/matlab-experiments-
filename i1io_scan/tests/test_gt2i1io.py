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
    assert all(p["target"] == "bracket" for p in doc["pages"][0]["aim_points"])
    ids = [q["sample_id"] for s in strips for q in s["patches"]]
    assert sorted(ids) == list(range(1, 131))

def test_broken_entry_is_refused_then_snapped(tmp_path):
    ini = make_ini(tmp_path / "x.ini", "B", broken=True)
    with pytest.raises(SystemExit, match="look wrong"):
        convert(tmp_path, ini)
    doc = convert(tmp_path, ini, "--snap")
    pos = {q["loc"]: table_mm(doc, q["centre_mm"]) for s in doc["pages"][0]["strips"] for q in s["patches"]}
    assert pos["B8"] == (pytest.approx(25, abs=0.02), pytest.approx(118, abs=0.02))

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
    with pytest.raises(SystemExit, match="does not fit"):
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

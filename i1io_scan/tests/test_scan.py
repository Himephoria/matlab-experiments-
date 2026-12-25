import json, sys
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import scanplan, ti3tocsv

def test_grid_plan(tmp_path):
    scanplan.main(["--rect", "100", "60", "--step", "5", "-o", str(tmp_path), "--stem", "s"])
    doc = json.loads((tmp_path / "s.i1io.json").read_text())
    w = doc["paper_mm"][1]
    pos = {q["loc"]: (w - q["centre_mm"][1], q["centre_mm"][0]) for pg in doc["pages"] for s in pg["strips"] for q in s["patches"]}
    assert len(pos) == 21 * 13
    assert pos["r1c1"] == (pytest.approx(3), pytest.approx(3)) and pos["r13c21"] == (pytest.approx(103), pytest.approx(63))
    aims = [(w - a["page_mm"][1], a["page_mm"][0]) for a in doc["pages"][0]["aim_points"]]
    assert aims == [pos["r1c1"], pos["r13c1"], pos["r13c21"]]
    ids = sorted(q["sample_id"] for pg in doc["pages"] for s in pg["strips"] for q in s["patches"])
    assert ids == list(range(1, 274))
    assert ti3tocsv.positions(tmp_path / "s.i1io.json")["r13c21"] == (103.0, 63.0)

def test_long_rows_split_and_limits(tmp_path):
    scanplan.main(["--rect", "300", "20", "--step", "2", "10", "-o", str(tmp_path)])
    doc = json.loads((tmp_path / "scan.i1io.json").read_text())
    assert max(len(s["patches"]) for s in doc["pages"][0]["strips"]) <= 49
    with pytest.raises(SystemExit):
        scanplan.main(["--rect", "330", "20", "--step", "5", "-o", str(tmp_path)])

def test_ti3_highres(tmp_path):
    t = ('CTI3\n\nSPECTRAL_BANDS "4"\nSPECTRAL_START_NM "380.000000"\nSPECTRAL_END_NM "390.000000"\n\n'
         'NUMBER_OF_FIELDS 9\nBEGIN_DATA_FORMAT\nSAMPLE_ID SAMPLE_LOC XYZ_X XYZ_Y XYZ_Z SPEC_380 SPEC_383 SPEC_387 SPEC_390\nEND_DATA_FORMAT\n\n'
         'NUMBER_OF_SETS 2\nBEGIN_DATA\n1 "r1c1" 10 11 12 50.0 51.0 52.0 53.0\n2 "r1c2" 1 2 3 5.0 6.0 7.0 8.0\nEND_DATA\n')
    (tmp_path / "p1_row1.ti3").write_text(t)
    (tmp_path / "p1_row2.ti3").write_text(t.replace("50.0", "60.0"))
    ti3tocsv.main([str(tmp_path), "-o", str(tmp_path / "o.csv")])
    rows = (tmp_path / "o.csv").read_text().splitlines()
    assert rows[0].split(",")[8:] == ["R_380", "R_383.333", "R_386.667", "R_390"]
    assert rows[1].split(",")[3] == "2" and rows[1].split(",")[8] == "0.60000"

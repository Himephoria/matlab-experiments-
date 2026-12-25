# i1io_scan

Reading imaging test charts (ISO 19264 device target, Golden Thread NGTv2, ColorChecker SG / 24)
on a 2nd-generation X-Rite i1iO table, which the vendor software no longer drives on current
Windows. The table itself is driven by [ChromIQ](https://github.com/itsab1989/ChromIQ)
(AGPL-3.0); this folder only prepares ChromIQ's input files and contains none of its code.

**Status: nothing here has been tried on a real table yet.** Tests use synthetic layouts.

## gt2i1io.py

Turns the patch layout in a Golden Thread NXT profile `.ini` into ChromIQ's chart files.

    python gt2i1io.py inspect "<Golden Thread>/Profiles/NGTv2 Matrix Level/Oversize Items.ini"
    python gt2i1io.py convert "<...>.ini" -o out --stem ngtv2 --span A0 M0 <mm> --span A0 A9 <mm>

- `--span NAME1 NAME2 MM`: ruler distance between two patch centres, once along a row and once
  along a column. The `.ini` stores positions as fractions of an unspecified frame, so the
  millimetres must come from the chart.
- `inspect` reports positions that sit off their row or column. `convert` refuses such a file
  until told what to do: `--snap` (move them onto their row/column) or `--regular-grid` (the
  chart is an evenly spaced grid; all rows and columns are re-spaced evenly).
- `--expected-from-lab` writes the nominal colours from the `.ini` into the `.ti2`, which lets
  ChromIQ notice a row read in the wrong place. Without it every patch is declared mid grey.
- The chart lies on the table as you read it. The script prints which three patches to aim at.

Limits: flat reflective charts; patch area within 320 x 230 mm (larger charts are refused, not
split); patch centres at least 5.5 mm apart; ChromIQ rejects readings below 0.2 % Y, so a light
trap fails its row; an original i1Pro measures M0 only.

Tests: `python -m pytest i1io_scan/tests`

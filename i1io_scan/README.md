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
- `inspect` marks positions that cannot be trusted: outside the chart, off their row or column,
  or (on a full grid) a whole row or column that breaks the even spacing. `convert` then stops
  until told what to do: `--regular-grid` (the chart is an evenly spaced grid; rows and columns
  are re-spaced evenly) or `--keep-positions` (the chart really is laid out as written).
  On a chart in separate blocks uneven gaps are normal and cannot be checked.
- `--expected-from-lab` writes the nominal colours from the `.ini` into the `.ti2`, which lets
  ChromIQ notice a row read in the wrong place. Without it every patch is declared the same
  grey; read such a chart patch by patch only.
- `--number-names` names patches 1, 2, 3 ... in file order when the names in the file cannot
  be used.
- The chart lies on the table as you read it (top edge at the back). The script prints which
  three patch centres to aim at, and ChromIQ shows the same names. In ChromIQ keep "Aim at"
  on patch centres. That the `.ini` counts y downward is an assumption not yet checked on a
  chart; if it were wrong, the three named patches would not sit at the corners announced.

Limits: flat reflective charts; outer patch centres at most 314 x 224 mm apart (larger charts
are refused, not split); patch centres at least 5.5 mm apart; ChromIQ rejects readings below
0.2 % Y, so a light trap fails its row; an original i1Pro measures M0 only.

## scanplan.py

Scans a rectangle on an even grid, with no chart layout at all; patches are found in the data
afterwards. This is the way to read charts whose vendor files hold no patch positions (the
iQ-Analyzer UTT `.chart` files only describe regions) and to map a chart with the head lifted.

    python scanplan.py --rect 180 120 --step 5 -o out --stem utt_left

`--rect` is the width and depth in mm between three points you can aim at exactly (back-left,
front-left, front-right). ChromIQ will describe the aims as printed corner brackets; aim at your
three points instead. The script prints the point count, the time, and how many instrument
calibrations that takes (30 minutes each with an original i1Pro). Read such a plan patch by
patch only.

## ti3tocsv.py

    python ti3tocsv.py <file.ti3 or folder of row files> -o readings.csv --layout out/utt_left.i1io.json

One row per reading: name, position on the table in mm, XYZ, reflectance (0-1) per wavelength.

Not written yet: unattended running across calibrations, finding patches in a grid scan,
correcting for a lifted head.

Tests: `python -m pytest i1io_scan/tests`

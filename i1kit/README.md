# i1kit

Use one X-Rite i1Studio (ColorMunki), driven through ArgyllCMS, to measure the three
things a camera calibration rests on, and solve the fourth from photographs:

    camera signal = sum over wavelength of  light x filter x chart x camera

| term   | how it is measured                                                        | command      |
|--------|---------------------------------------------------------------------------|--------------|
| chart  | contact reading, patch by patch (`chartread -p`)                          | `chart`      |
| light  | tele reading of a white card, divided by the card's own reflectance       | `white`, `light` |
| filter | the same reading with and without the filter, divided                     | `filter`     |
| camera | solved from the signals the camera recorded for the measured chart        | `camera-fit` |

With all four, `predict` gives the signals the camera will record for any mix of the
measured lights and filters, before anything is photographed. `export-btrgb` writes
the measured chart as a Beyond RGB reference file.

## Status

Written without the instrument attached. The file parsing, storage, Beyond RGB
exchange and the camera solver are tested on simulated data (`pytest`). The calls to
`spotread` and `chartread` follow the ArgyllCMS 3.5.0 documentation and an existing
i1Pro3 workflow, but have **not yet been run against an i1Studio**. Things to confirm
on first use:

- `spotread -O file.sp` either calibrates or measures, then exits; `i1kit` reruns it
  with `-N` until the spectrum file appears.
- the instrument name written into the `.ti2` (`--target-instrument`, default
  `X-Rite ColorMunki`) is accepted by `chartread`.
- the tele mode does not saturate on a lit white card (the instrument's shortest
  integration time is long). Dim the light or read a grey card if it does.

## Requirements

- ArgyllCMS on `PATH` (or `--argyll-bin DIR`, or `I1KIT_ARGYLL_BIN`), with the
  instrument bound to Argyll's USB driver.
- Python 3.10+ and numpy. With uv: `uv run i1kit ...` from this folder.

`spotread` and `chartread` are interactive: they ask for the dial position and key
presses in the console `i1kit` runs in.

## A session

```
i1kit init --serial 1234567
i1kit check                                   # is the instrument visible?

i1kit chart cc24 --rows 4 --cols 6            # letters = columns, numbers = rows, read by rows
i1kit white card                              # contact reading of the white card
i1kit light red --white card --hires          # one LED channel on; point at the card
i1kit light lime --white card --hires         # ... one per channel
i1kit filter gel                              # reading without, then with the filter

i1kit export-btrgb cc24 cc24_reference.csv    # for Beyond RGB

i1kit signals shots signals.csv               # light,patch,ch1,ch2,ch3 - raw linear values
i1kit camera-fit cam --signals shots --chart cc24
i1kit predict --camera cam --chart cc24 --light lime:0.5 --light red --filter gel
```

Chart labels are the ones printed on the chart. `--letters`, `--first-number`,
`--order` and `--labels-file` cover other layouts. Existing Argyll files can be
brought in with `--import-ti3` / `--import-sp` instead of measuring.

Every measurement is stored in its own timestamped folder under the project, with
the raw Argyll files and a `meta.json`. Measuring a name again adds a folder; the
newest one is used and nothing is overwritten.

## The camera fit

`camera-fit` holds out every fourth patch, solves the camera term on the rest, and
reports how well the held-out patches are predicted, as a percentage of the signal
RMS per channel. That number is the test of the whole chain.

The solved curves are only meant to make the sum above come out right for these
lights and this kind of surface. Where the lights carry no energy the curves are
filled in by a smoothness penalty and should not be read as the camera's spectral
sensitivity.

Signals should be raw linear values at one exposure. Flat-fielded values (such as
the patch averages in a Beyond RGB report, `signals --btrgb`) are scaled separately
for each light and channel; fit those with `--free-gain`. The scale between lights
is then recovered only through the spectral overlap of neighbouring channels, and
predictions are given relative to one patch.

## Limits

- 380-730 nm; 10 nm steps, or 3.33 nm with `--hires` (same optics, finer sampling).
- The contact mode uses the instrument's white LED, so there is no UV excitation
  (comparable to M2, not M1).
- All terms come from one instrument. They are consistent with each other; they are
  not checked against another instrument.
- A filter is only measured where the light used has energy. Use a broad light.

# MATLAB Cloud Experiments

Cloud-based MATLAB execution via GitHub Actions. No local MATLAB required.

## Architecture

```
Claude Desktop (generate work orders)
       ↓
Push to this repo
       ↓
GitHub Actions auto-trigger
       ↓
matlab-actions/setup-matlab (install MATLAB + toolboxes)
       ↓
matlab-actions/run-command (execute .m scripts)
       ↓
Upload artifacts (results/figures/data)
```

## Usage

1. Add/modify `.m` scripts in repo root
2. Push to `main` branch
3. GitHub Actions automatically runs MATLAB
4. Download results from Actions → Artifacts

## Toolboxes Included

- Image Processing Toolbox
- Statistics and Machine Learning Toolbox
- Optimization Toolbox

## License

Using RIT Campus License (Academic).

## misha_capture (Python)

Per-band exposure-calibrated multispectral capture for an iQ-LED light and a
tethered Canon. Needs Python 3.11+ and numpy. The iQ-LED backend (through
`labkit.iqled`) is written but not yet run on the device; the Canon backend is not
written yet. `--sim` runs everything against a simulated light and camera.

```
python -m misha_capture channels                                # list the connected iQ-LED's channel wavelengths
python -m misha_capture calibrate   --out sessions/demo --sim   # per-band exposure on the card in the ROI
python -m misha_capture focus-check --out sessions/demo --sim   # focus, then sharpness of every band
python -m misha_capture target      --out sessions/demo --sim   # the object
python -m misha_capture flat        --out sessions/demo --sim   # white board in place of the object
python -m misha_capture dark        --out sessions/demo --sim   # LEDs off, one per shutter time used
```

Bands, card ROI and reflectance, exposure level and focus mode are set in
`capture_config.toml`. If `white_level` is raised above 1 for a dark object, run
`calibrate-flat` with the white board in place so the flats get their own exposure. `calibrate` writes `calibration.json`; the capture steps
refuse to run while any band is uncalibrated. Tests: `python -m pytest tests`.

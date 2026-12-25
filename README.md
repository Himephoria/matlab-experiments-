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
tethered Canon. Needs Python 3.11+ and numpy. The real device backends are not
written yet; `--sim` runs everything against a simulated light and camera.

```
python -m misha_capture calibrate   --out sessions/demo --sim   # per-band exposure on the white patch
python -m misha_capture focus-check --out sessions/demo --sim   # focus, then sharpness of every band
python -m misha_capture target      --out sessions/demo --sim   # the object
python -m misha_capture flat        --out sessions/demo --sim   # white board in place of the object
python -m misha_capture dark        --out sessions/demo --sim   # LEDs off, same shutter times
```

Bands, white-patch ROI, exposure target and focus mode are set in
`capture_config.toml`. `calibrate` writes `calibration.json`; the capture steps
refuse to run while any band is uncalibrated. Tests: `python -m pytest tests`.

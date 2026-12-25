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

## i1kit

`i1kit/` is a separate Python tool (not run by the MATLAB workflow): it measures
charts, lights and filters with an i1Studio through ArgyllCMS and fits a camera
term from them. See `i1kit/README.md`.

# Changelog

All notable changes to `legends-seedance` are recorded here.

## [0.1.0] - 2026-11-27

### Added

- First public release of the local prep and finishing kit for ByteDance Seedance 2.0 and 2.5.
- `doctor`: offline readiness report for Python, ffmpeg, ffprobe, RIFE, OpenCV and SAM 2.1 extras.
- `probe`: exact frame count, fps, audio and model bounds for Seedance 2.0 (4 to 15 seconds) and 2.5 (4 to 30 seconds), plus AAC priming and upload size warnings.
- `lint` and `compile`: verb first, timestamp scoped prompts with inline `@Video1`, `[Image1]` and `{{Image1}}` tag binding and token trap checks.
- `mask`: box, ellipse, color and optional SAM 2.1 masking with a paired preview sheet.
- `refcard`: crop, two panel reference cards and lossless audio strip.
- `composite`: feathered plate compositing inside a spatial and temporal window.
- `finish`: exact frame retiming with RIFE or an ffmpeg minterpolate fallback, untouched audio restore, decode verification and a QC sheet.
- Cross platform CI on Linux, macOS and Windows.
- Agent recipe at `docs/AGENT-RECIPE.md` and the vendored `cto-legends` router skill.

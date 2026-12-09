# Changelog

All notable changes to `legends-seedance` are recorded here.

## [Unreleased]

## [0.1.1] - 2026-12-09

### Added

- Peer legal and hygiene files: `NOTICE`, `PRIVACY.md`, `THIRD_PARTY_NOTICES.md`, `SECURITY.md`, `MANIFEST.in` (the sdist now carries `routes.json`, `scripts/`, `docs/`, `skills/` and the legal files) and `docs/router-provenance.json` (vendored router skill pinned to `.legends-router-pin` with its sha256).

- `doctor --offline`: compatibility flag matching peer modules; the JSON report now states `mode: offline` and `network: false`.
- `scripts/check_release.py`: stdlib only offline release gate (hygiene, fingerprints, secret files, offline runtime, version parity, CLI contract and routes drift, agent recipe readiness, links, brand assets).
- `docs/CLI-CONTRACT.json` and `routes.json` (`legends.routes/v1`): pinned command surface, $0 offline routes and Seedance model bounds.
- Hermetic test tier: ffmpeg, ffprobe and RIFE fully mocked, sockets blocked; real media tests carry `requires_ffmpeg` and skip cleanly when the binaries are absent (`LEGENDS_SEEDANCE_REQUIRE_FFMPEG=1` forbids skipping in CI).

### Fixed

- The `[sam2]` extra now requires `transformers>=4.56`, the first release with `Sam2VideoModel`.
- `PRIVACY.md` and README now state what the optional SAM 2.1 mode sends to Hugging Face and where intermediate frames are kept; `THIRD_PARTY_NOTICES.md` names each upstream license precisely.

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

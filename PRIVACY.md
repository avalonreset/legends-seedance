# Privacy Policy

`legends-seedance` is an open-source, local-first CLI and prompt kit for preparing and finishing ByteDance Seedance 2.0 and 2.5 clips.

## Data Collection & Telemetry

- **Zero Telemetry:** This package collects no analytics, usage telemetry, crash reports, or device identifiers.
- **No Third-Party Phone-Home:** The core commands (`doctor`, `probe`, `lint`, `compile`, `mask` box/ellipse/color modes, `refcard`, `composite`, `finish`, `check_release.py`) run strictly locally and make no network calls. They only start the local `ffmpeg`, `ffprobe` and optional `rife-ncnn-vulkan` executables.
- **Optional SAM 2.1 Masking:** `mask --mode sam2` (installed through the `[sam2]` extra) loads model weights with Hugging Face `transformers`. On first use, `transformers` downloads the selected `--sam2-model` from the Hugging Face Hub and caches it locally. Pre-download the weights and set `HF_HUB_OFFLINE=1` to keep this mode fully offline.
- **No Generation Uploads:** This package never uploads clips, prompts, or reference images to any Seedance host. You upload prepared files to your chosen provider yourself, under that provider's own terms and privacy policy.

## Credentials & Local State

- No credentials or API keys are read or required.
- Optional environment variables (`LEGENDS_SEEDANCE_RIFE_BIN`, `LEGENDS_SEEDANCE_RIFE_DIR`, `RIFE_NCNN_VULKAN`) only locate the local RIFE executable.
- Masks, reference cards, composites, finished clips and QC sheets are written only to the output and work paths you pass on the command line.

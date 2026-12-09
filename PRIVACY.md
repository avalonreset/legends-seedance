# Privacy Policy

`legends-seedance` is an open-source, local-first CLI and prompt kit for preparing and finishing ByteDance Seedance 2.0 and 2.5 clips.

## Data Collection & Telemetry

- **Zero Telemetry:** This package collects no analytics, usage telemetry, crash reports, or device identifiers.
- **No Third-Party Phone-Home:** The core commands (`doctor`, `probe`, `lint`, `compile`, `mask` box/ellipse/color modes, `refcard`, `composite`, `finish`, `check_release.py`) run strictly locally and make no network calls. They only start the local `ffmpeg`, `ffprobe` and optional `rife-ncnn-vulkan` executables.
- **Optional SAM 2.1 Masking:** `mask --mode sam2` (installed through the `[sam2]` extra) loads model weights with Hugging Face `transformers`, which contacts huggingface.co each time this mode runs (it downloads the selected `--sam2-model` on first use, then checks the cached copy is current), sends the Hugging Face library user-agent (library, Python and torch versions), and attaches a Hugging Face token if one is stored on the machine (`HF_TOKEN` or the Hugging Face token file). Pre-download the weights and set `HF_HUB_OFFLINE=1` and `HF_HUB_DISABLE_TELEMETRY=1` to keep this mode fully offline.
- **No Generation Uploads:** This package never uploads clips, prompts, or reference images to any Seedance host. You upload prepared files to your chosen provider yourself, under that provider's own terms and privacy policy.

## Credentials & Local State

- This package reads no credentials or API keys and requires none. In `mask --mode sam2`, the Hugging Face `huggingface_hub` library may use a Hugging Face token you have stored on the machine (see above).
- Optional environment variables (`LEGENDS_SEEDANCE_RIFE_BIN`, `LEGENDS_SEEDANCE_RIFE_DIR`, `RIFE_NCNN_VULKAN`) only locate the local RIFE executable.
- Masks, reference cards, composites, finished clips and QC sheets are written only to the output and work paths you pass on the command line. Outputs are written atomically through short-lived `.legends_seedance_tmp_*` files next to the output.
- When `--work-dir` is omitted, intermediate frames decoded from your footage are extracted to a private system temp directory (`legends_seedance_*`) and deleted when the command finishes; pass `--work-dir` to keep them on a volume you choose.
- SAM 2.1 weights are cached in the Hugging Face cache directory (by default `~/.cache/huggingface`).

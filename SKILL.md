---
name: legends-seedance
description: Generalist VFX and prompt skill for ByteDance Seedance 2.0 and 2.5 (Video Edit, Omni Reference, anti-pass-through masking, SAM 2.1 tracking, feathered plate compositing, RIFE temporal lock, prompt linting). Load before any Seedance generation or edit on any host.
---

# Legends Seedance

Standalone skill for Claude Code, Cursor, Codex, Gemini, and OpenCode.
Host-agnostic: BytePlus ModelArk, fal.ai, Replicate, WaveSpeedAI,
Dreamina, TopView. Read `docs/SEEDANCE-MASTER-PLAYBOOK.md` for depth.

## Pre-spend workflow

1. Check setup once: `legends-seedance doctor --json` (exit 0 = ready).
2. Probe input: `legends-seedance probe clip.mp4 --model 2.5 --json`.
   Seedance 2.0 accepts 4-15s and up to 12 refs; 2.5 accepts 4-30s
   and up to 50 refs. Trim AAC exports to 29.96s max. Strip audio on
   silent shots: `legends-seedance refcard strip-audio`.
3. Pick a strategy. Contrasting full swap: direct Video Edit.
   Same-color local fix: `mask` first (box, ellipse, color, or sam2),
   inspect the preview sheet, generate, then `composite` the repair
   back onto the approved plate.
4. Compile and lint: 50-115 words, verb-first, timestamp-scoped,
   inline tags (`@Video1`, `[Image1]`, `{{Image1}}` all bind),
   concise preservation tail. Require `lint` exit 0.
5. Finish: `legends-seedance finish` retimes to exact frames
   (RIFE when available, ffmpeg minterpolate fallback otherwise),
   restores untouched WAV, verifies decode, builds a QC sheet.
   Inspect the QC sheet visually before timeline placement.

## Hard rules

- Reference cards: 16:9, borderless, one subject focus per panel.
- Side profiles: use the side-profile preset plus a two-panel card
  (frontal continuity left, true 90 degree profile right).
- Silent clips: no speech tokens at all; use positive phrasing
  ("lips softly closed and completely still").
- Never lead with a preservation essay; it biases pass-through.
- Proof risky edits at 480p or 720p before 1080p spend.

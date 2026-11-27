# Seedance Master Playbook

A timeless, host-agnostic engineering guide for ByteDance Seedance
2.0 and 2.5 video editing and multi-reference generation. Every rule
here maps to a `legends-seedance` command so it can be checked
mechanically before spend.

## 1. Model bounds

| Dimension | Seedance 2.0 | Seedance 2.5 |
|---|---|---|
| Single-pass duration | 4-15s | 4-30s |
| Total references | up to 12 | up to 50 |
| Images | up to 9 | up to 30 |
| Videos | up to 3 | up to 10 |
| Audio | up to 3 | up to 10, 15 MB each, 2-30s |
| Resolution | 480p, 720p, 1080p (host varies) | 480p, 720p standard; higher on some hosts |
| Frame rate | 24 fps standard | 24 fps standard |
| Aspects | 16:9, 9:16, 1:1, 4:3, 3:4, 21:9, adaptive | same |

Check any clip with `legends-seedance probe clip.mp4 --model 2.5 --json`
(or `--model 2.0`). The probe reports decoded frame count, rational
fps, audio state, file size, and per-resolution cost hints.

### The 29.96s AAC priming cap

AAC encoders add priming samples that can push a nominal 30.00s file
just over the hard 30s ceiling, causing a silent reject or a trim.
Cap audio-bearing exports at 29.96s, which is 719 frames at 24 fps.
`probe` flags anything in the priming overflow zone automatically.

### Short clips

Clips under 4s need a pre-stretch to the 4s floor before upload
(`finish` retiming works both directions), then a retime back to the
intended frame count after download.

## 2. Modes: Video Edit vs Reference

- Video Edit takes a base clip (`@Video1`) and edits its timeline.
  Use `adaptive` aspect so the edit inherits source framing.
- Reference-to-Video generates new footage from references without a
  locked timeline. Never call the base clip "reference video" in a
  Video Edit prompt; that phrase switches the model into generation
  behavior. The linter blocks it.

## 3. Prompt engineering

- Budget: 35-115 words is the attention sweet spot. Past 160 words,
  mid and late instructions lose cross-attention weight.
- Structure: verb-first opener with inline tag and timestamp scope
  ("Edit @Video1 from 1.4s to 2.5s. Replace ... with ... from
  @Image1."), one physics and lighting sentence, then a short
  preservation tail and an optional `Constraints:` line.
- Tags: hosts accept `@Image1`, `[Image1]`, and `{{Image1}}` styles
  (same for Video and Audio). Bind each tag inline, inside the
  sentence that uses it. A trailing `References:` footer does not
  bind anything.
- Preservation-first openers ("Keep everything unchanged, then...")
  bias the model toward identity pass-through. Lead with the change.
- No `negative:` syntax; Seedance has no negative prompt field.
  Describe the wanted result positively.
- Token traps are real: some wardrobe and object words drag in
  unwanted decorations or garment cuts. Describe plain, smooth,
  undecorated surfaces positively instead of negating decorations.
- Silent shots: any speech token, even negated, can trigger
  hallucinated mouth movement. Strip the audio track (`-an`) and
  phrase stillness positively.

Run `legends-seedance lint -f prompt.txt --model 2.5 --json` and
require exit 0. Use `--max-chars` when an API host accepts longer
prompts than the 2000 character browser-safe default.

## 4. Anti-pass-through masking

When the replacement resembles the original (same color family, low
light, similar silhouette), Video Edit tends to pass the source
pixels through untouched. Break it deterministically:

1. Paint a dilated, high-contrast mask (default `#00FF44`) strictly
   over the defective region, only on the active frames.
2. Prompt the model to remove the masked region and replace it from
   the reference image, with timestamp scope.
3. Composite only the repaired window back onto the approved plate.

Mask modes, cheapest first:

- `box` and `ellipse`: fixed geometry, zero dependencies.
- `color`: nearest-color selection to an `--target-rgb` value with a
  tolerance; `color_red` is a tuned red-dominant preset.
- `sam2`: Meta SAM 2.1 video segmentation. Click positive points on
  one keyframe; the tracker propagates masklets forward and backward
  across the window. Needs the `[sam2]` extra (torch, transformers).
  Save masklets with `--mask-dir` to reuse them in `composite`.

Long clips (over 240 frames) encode at CRF 20 to stay upload-compact;
shorter masks use CRF 14. Masked exports strip audio by design.
Always inspect the generated preview sheet before spending.

## 5. Reference cards

- Keep cards 16:9 (default 1600x900). Ultra-wide, tiny, or heavily
  bordered cards get dropped, cropped, or misread as scene content.
- Two-panel cards pair a continuity view on the left with macro
  detail or a second angle on the right. Trim divider borders so the
  model never hallucinates grid lines.
- Anti-frontal-pull: models rotate side profiles toward a
  three-quarter or frontal view. Counter it with a two-panel card
  (frontal continuity left, true side profile right) plus the
  side-profile prompt preset that locks an exact 90 degree profile:
  one ear visible, nose to frame edge, held through the shot.
- Crop out competing faces and subjects for localized edits; stray
  faces steal identity weight from the intended replacement.

## 6. Feathered plate compositing

A local fix often returns a clip whose repair is good but whose
surroundings drifted. Never accept whole-frame drift:

1. Keep the last approved render as the master plate.
2. Composite the new patch strictly inside the repair ROI and frame
   window, with Gaussian spatial feathering (about 28px) and a short
   linear temporal fade at both ends.
3. With SAM 2.1 masklets saved from `mask --mask-dir`, compositing
   follows the tracked silhouette per frame instead of a rectangle.
4. Restore untouched source audio; the generated clip never owns
   the sound track on edit workflows.

Outside the window and ROI, output pixels are the plate, byte for
byte. That guarantee is what makes multi-round fixing converge.

## 7. Finishing and temporal lock

Generators return approximate durations. Timelines need exact ones.

- Retime with RIFE (`rife-ncnn-vulkan`, discovered via PATH or
  `LEGENDS_SEEDANCE_RIFE_BIN`) to the exact target frame count.
  Without RIFE, `finish` falls back to ffmpeg `minterpolate` and
  warns; motion will be softer but frame counts stay exact.
- Optionally scale to 1080p with Lanczos during the same pass.
- Restore the untouched source WAV as 320k AAC, bt709 tagged, with
  `+faststart`. Run a full null-decode verification.
- Build a side-by-side QC sheet (full frame or zoomed ROI) and look
  at it. Zoomed ROI sheets catch hand, face, and prop defects that
  full-frame thumbnails hide.

## 8. Host-agnostic workflow

The kit makes zero network calls, so the same prep feeds every host:

- BytePlus ModelArk: official API. Set duration, resolution,
  `adaptive` aspect for edits, and upload prepared references.
- fal.ai: reference-to-video and image-to-video endpoints; bracket
  tags such as `[Image1]` appear in many examples and lint clean.
- Replicate: JSON parameters (`prompt`, `duration`, `resolution`,
  `aspect_ratio`, `generate_audio`, `seed`). Use `duration` -1 for
  adaptive edit and extend modes where supported.
- WaveSpeedAI: many Seedance endpoints across speed tiers; the same
  bounds and tag rules apply.
- Dreamina and TopView (web UIs): keep prompts under the 2000
  character default, mind the 15 MB browser upload comfort zone,
  and verify the mode, aspect, and resolution readouts before
  clicking generate.

On every host: proof risky or expensive edits at 480p or 720p,
confirm motion and identity, then run final resolution once.

## 9. Worked patterns

### Prop or hand repair

`mask` (box or sam2) over the defect window, surgical prompt with
timestamp scope and masked-region wording, 720p proof, `composite`
the repair onto the plate, `finish` to exact frames.

### Jacket or wardrobe removal

Mask the garment region across its visibility window, describe the
underlying surface positively (plain, smooth, continuous), avoid
garment-category words that bias cuts, composite and finish.

### Side-profile rotation

Two-panel 16:9 card (frontal continuity, true profile), the
side-profile lock preset, silent prep if the shot has no dialogue.

### Silent reaction shot

Strip audio, no speech tokens anywhere, positive stillness phrasing,
short prompt. Lint with `--silent` to enforce it mechanically.

### 30 second beat-locked clip

Build to 719 frames at 24 fps (29.94s effective), keep under the
29.96s AAC priming cap, probe before upload, finish to the exact
frame count after return so edits land on the beat.

## 10. Environment check

`legends-seedance doctor --json` reports Python, ffmpeg, ffprobe,
numpy, Pillow, optional OpenCV (fast dilation), optional SAM 2.1
stack, and RIFE discovery status with install hints. Exit code 0
means every core command is usable.


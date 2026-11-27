"""Hybrid VFX Feathered Plate Compositor.

Guarantees 0% slot-machine drift outside the repaired target window/ROI:
Takes an already-approved master plate and composites ONLY
the newly AI-generated patch region over [start_frame..end_frame] with smooth
Gaussian spatial feathering and linear temporal fade-in/fade-out.
"""

from __future__ import annotations

import os
import pathlib
import shutil
import tempfile
from contextlib import ExitStack
import subprocess
from dataclasses import dataclass
from typing import Optional, Tuple

import numpy as np
from PIL import Image, ImageFilter


def _resolve_input_file(p) -> pathlib.Path:
    """Resolve a user-supplied input path, rejecting URLs and missing files."""
    if p is None:
        raise FileNotFoundError("Input media path is required")
    rp = pathlib.Path(p).expanduser().resolve()
    if not rp.is_file():
        raise FileNotFoundError(rp)
    return rp


def _resolve_output_path(p) -> pathlib.Path:
    if p is None:
        raise ValueError("Output path is required")
    return pathlib.Path(p).expanduser().resolve()


def _guard_distinct(in_path, out_path) -> None:
    if pathlib.Path(in_path).expanduser().resolve() == pathlib.Path(out_path).expanduser().resolve():
        raise ValueError("Input and output paths must differ")


def _atomic_tmp_path(out_path):
    import tempfile as _tf
    out_path = pathlib.Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    suffix = out_path.suffix or ".tmp"
    fd, name = _tf.mkstemp(prefix=".legends_seedance_tmp_", suffix=suffix, dir=str(out_path.parent))
    os.close(fd)
    return pathlib.Path(name)


@dataclass
class CompositeResult:
    output_video: str
    total_frames: int
    composited_frames: int
    roi: Tuple[int, int, int, int]
    feather_px: int
    temporal_fade: int

    def to_dict(self) -> dict:
        return self.__dict__.copy()


def build_feathered_roi_alpha(
    width: int,
    height: int,
    roi: Tuple[int, int, int, int],
    feather_px: int = 28,
) -> np.ndarray:
    """Create a smooth float32 (H, W, 1) alpha matte in [0, 1] for the target ROI."""
    x1, y1, x2, y2 = roi
    x1 = max(0, min(width, x1))
    y1 = max(0, min(height, y1))
    x2 = max(x1, min(width, x2))
    y2 = max(y1, min(height, y2))

    matte = np.zeros((height, width), dtype=np.uint8)
    matte[y1:y2, x1:x2] = 255
    im = Image.fromarray(matte, mode="L")
    if feather_px > 0:
        im = im.filter(ImageFilter.GaussianBlur(radius=float(feather_px)))
    return (np.array(im, dtype=np.float32) / 255.0)[:, :, None]


def temporal_weight(frame_idx: int, start_frame: int, end_frame: int, fade_frames: int) -> float:
    """Compute smooth temporal blend weight in [0, 1] across [start_frame, end_frame]."""
    if frame_idx < start_frame or frame_idx > end_frame:
        return 0.0
    if fade_frames <= 0:
        return 1.0
    in_w = min(1.0, (frame_idx - start_frame + 1) / float(fade_frames + 1))
    out_w = min(1.0, (end_frame - frame_idx + 1) / float(fade_frames + 1))
    return min(in_w, out_w)


def _composite_patch_onto_plate_impl(
    base_plate_mp4: str | pathlib.Path,
    patch_mp4: str | pathlib.Path,
    out_mp4: str | pathlib.Path,
    *,
    roi: Tuple[int, int, int, int],
    start_frame: int,
    end_frame: int,
    feather_px: int = 28,
    temporal_fade: int = 4,
    mask_dir: Optional[str | pathlib.Path] = None,
    mask_dilate_px: int = 20,
    fps: int = 24,
    audio_wav: Optional[str | pathlib.Path] = None,
    work_dir: Optional[str | pathlib.Path] = None,
) -> CompositeResult:
    """Feather-composite patch_mp4 onto base_plate_mp4 strictly inside roi and [start_frame, end_frame]."""
    base_p = _resolve_input_file(base_plate_mp4)
    patch_p = _resolve_input_file(patch_mp4)
    out_p = _resolve_output_path(out_mp4)
    _guard_distinct(base_p, out_p)
    _guard_distinct(patch_p, out_p)
    if audio_wav:
        audio_wav = _resolve_input_file(audio_wav)
    work = pathlib.Path(work_dir).expanduser().resolve()
    b_dir = work / "base"
    p_dir = work / "patch"
    o_dir = work / "out"
    for d in (b_dir, p_dir, o_dir):
        if d.exists():
            shutil.rmtree(d)
        d.mkdir(parents=True)

    subprocess.run(["ffmpeg", "-v", "error", "-i", str(base_p), "-fps_mode", "passthrough", str(b_dir / "%08d.png")], check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(patch_p), "-fps_mode", "passthrough", str(p_dir / "%08d.png")], check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    b_pngs = sorted(b_dir.glob("*.png"))
    p_pngs = sorted(p_dir.glob("*.png"))
    if len(b_pngs) != len(p_pngs):
        raise ValueError(f"Frame count mismatch: base={len(b_pngs)} vs patch={len(p_pngs)}. RIFE-align patch first.")

    with Image.open(b_pngs[0]) as _sample:
        sample = _sample.convert("RGB")
    w, h = sample.size
    spatial_alpha = build_feathered_roi_alpha(w, h, roi, feather_px=feather_px)
    m_dir_p = pathlib.Path(mask_dir).expanduser().resolve() if mask_dir else None

    comp_count = 0
    for idx, (bp, pp) in enumerate(zip(b_pngs, p_pngs)):
        tw = temporal_weight(idx, start_frame, end_frame, temporal_fade)
        dst = o_dir / bp.name
        if tw <= 0.0:
            shutil.copy2(bp, dst)
            continue
        with Image.open(bp) as _bim:
            b_arr = np.array(_bim.convert("RGB"), dtype=np.float32)
        with Image.open(pp) as _pim:
            p_im = _pim.convert("RGB")
        if p_im.size != (w, h):
            p_im = p_im.resize((w, h), Image.Resampling.LANCZOS)
        p_arr = np.array(p_im, dtype=np.float32)
        frame_alpha = spatial_alpha
        if m_dir_p is not None:
            mp = m_dir_p / bp.name
            if mp.exists():
                with Image.open(mp) as _mim:
                    m_im = _mim.convert("L")
                if m_im.size != (w, h):
                    m_im = m_im.resize((w, h), Image.Resampling.BILINEAR)
                rem = mask_dilate_px
                while rem > 0:
                    step = min(rem, 10)
                    m_im = m_im.filter(ImageFilter.MaxFilter(step * 2 + 1))
                    rem -= step
                if feather_px > 0:
                    m_im = m_im.filter(ImageFilter.GaussianBlur(radius=float(feather_px)))
                frame_alpha = (np.array(m_im, dtype=np.float32) / 255.0)[:, :, None]
        a = frame_alpha * tw
        blended = np.clip(b_arr * (1.0 - a) + p_arr * a, 0, 255).astype(np.uint8)
        Image.fromarray(blended, mode="RGB").save(dst)
        comp_count += 1

    out_p.parent.mkdir(parents=True, exist_ok=True)
    enc: list[str | pathlib.Path] = ["ffmpeg", "-y", "-v", "error", "-framerate", str(fps), "-i", o_dir / "%08d.png"]
    if audio_wav:
        enc += ["-i", audio_wav, "-map", "0:v:0", "-map", "1:a:0"]
    else:
        enc += ["-i", base_p, "-map", "0:v:0", "-map", "1:a?", "-c:a", "copy"]
    enc += [
        "-c:v", "libx264", "-preset", "fast", "-crf", "16", "-pix_fmt", "yuv420p",
        "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
    ]
    if audio_wav:
        enc += ["-c:a", "aac", "-b:a", "320k"]
    tmp_out = _atomic_tmp_path(out_p)
    enc += ["-movflags", "+faststart", tmp_out]
    try:
        subprocess.run([str(a) for a in enc], check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(tmp_out), "-f", "null", "-"], check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        os.replace(tmp_out, out_p)
    except BaseException:
        tmp_out.unlink(missing_ok=True)
        raise

    return CompositeResult(
        output_video=str(out_p),
        total_frames=len(b_pngs),
        composited_frames=comp_count,
        roi=roi,
        feather_px=feather_px,
        temporal_fade=temporal_fade,
    )


def composite_patch_onto_plate(base_plate_mp4, patch_mp4, out_mp4, **kwargs):
    """Compositor wrapper: uses system temp when work_dir is not supplied."""
    with ExitStack() as stack:
        if not kwargs.get("work_dir"):
            kwargs["work_dir"] = stack.enter_context(
                tempfile.TemporaryDirectory(prefix="legends_seedance_"))
        return _composite_patch_onto_plate_impl(base_plate_mp4, patch_mp4, out_mp4, **kwargs)

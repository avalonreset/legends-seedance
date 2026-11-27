"""Deterministic Reference Card Builders for Seedance 2.5 Omni Reference.

General practice for multi-reference video models:
- Crop out stray faces and competing subjects for localized edits.
- Pair a continuity panel on the left with borderless macro detail on the right.
- Trim sheet divider borders so the model never hallucinates grid lines.
- Keep cards 16:9 by default; ultra-wide or tiny cards get dropped or cropped.
"""

from __future__ import annotations

import os
import pathlib
from typing import Tuple

import numpy as np
from PIL import Image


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


def crop_borderless_macro(
    src_img: str | pathlib.Path,
    out_img: str | pathlib.Path,
    box_frac: Tuple[float, float, float, float],
    *,
    upscale: float = 2.0,
    trim_px: int = 4,
) -> pathlib.Path:
    """Crop a fractional (x1, y1, x2, y2) sub-panel cleanly with optional Lanczos upscale & edge trim."""
    src_r = _resolve_input_file(src_img)
    out_r = _resolve_output_path(out_img)
    _guard_distinct(src_r, out_r)
    with Image.open(src_r) as _im:
        im = _im.convert("RGB")
    w, h = im.size
    x1 = int(round(w * box_frac[0]))
    y1 = int(round(h * box_frac[1]))
    x2 = int(round(w * box_frac[2]))
    y2 = int(round(h * box_frac[3]))
    crop = im.crop((x1, y1, x2, y2))
    if trim_px > 0 and crop.width > trim_px * 3 and crop.height > trim_px * 3:
        crop = crop.crop((trim_px, trim_px, crop.width - trim_px, crop.height - trim_px))
    if upscale != 1.0:
        crop = crop.resize(
            (max(1, int(round(crop.width * upscale))), max(1, int(round(crop.height * upscale)))),
            Image.Resampling.LANCZOS,
        )
    out = out_r
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = _atomic_tmp_path(out)
    try:
        crop.save(tmp_out)
        os.replace(tmp_out, out)
    except BaseException:
        tmp_out.unlink(missing_ok=True)
        raise
    return out


def build_two_panel_card(
    left_img: str | pathlib.Path,
    right_img: str | pathlib.Path,
    out_img: str | pathlib.Path,
    *,
    size: Tuple[int, int] = (1600, 900),
    bg_rgb: Tuple[int, int, int] = (12, 12, 14),
    padding: int = 20,
) -> pathlib.Path:
    """Combine two clean references into a single 16:9 reference card (zero stray borders)."""
    left_r = _resolve_input_file(left_img)
    right_r = _resolve_input_file(right_img)
    out_r = _resolve_output_path(out_img)
    _guard_distinct(left_r, out_r)
    _guard_distinct(right_r, out_r)
    w, h = size
    card = Image.new("RGB", (w, h), bg_rgb)
    panel_w = (w - padding * 3) // 2
    panel_h = h - padding * 2

    for idx, src in enumerate((left_r, right_r)):
        with Image.open(src) as _im:
            im = _im.convert("RGB")
        im.thumbnail((panel_w, panel_h), Image.Resampling.LANCZOS)
        x0 = padding + idx * (panel_w + padding) + (panel_w - im.width) // 2
        y0 = padding + (panel_h - im.height) // 2
        card.paste(im, (x0, y0))

    out = out_r
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = _atomic_tmp_path(out)
    try:
        card.save(tmp_out)
        os.replace(tmp_out, out)
    except BaseException:
        tmp_out.unlink(missing_ok=True)
        raise
    return out


def sample_region_rgb(
    src_img: str | pathlib.Path,
    box_frac: Tuple[float, float, float, float],
    *,
    percentile: float = 70.0,
) -> Tuple[int, int, int]:
    """Sample lit target skin/material RGB from an approved continuity frame."""
    with Image.open(_resolve_input_file(src_img)) as _im:
        im = _im.convert("RGB")
    w, h = im.size
    crop = im.crop((int(w * box_frac[0]), int(h * box_frac[1]), int(w * box_frac[2]), int(h * box_frac[3])))
    arr = np.array(crop, dtype=np.float32).reshape(-1, 3)
    rgb = np.percentile(arr, percentile, axis=0)
    return (int(round(rgb[0])), int(round(rgb[1])), int(round(rgb[2])))

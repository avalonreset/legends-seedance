"""Surgical Anti-Pass-Through ROI Inpaint Masker for Seedance 2.5 Video Edit.

Why this exists:
When a local edit asks Seedance Video Edit to replace a dark or same-colored
silhouette (e.g. one hand shape for another, or one dark shoe style for
another), Seedance often passes the original pixels through unchanged.

Painting a clean, dilated, high-contrast inpaint zone ONLY over the defective
region on ONLY the active frames breaks pass-through deterministically, forcing
Seedance to redraw that silhouette from scratch using @Image1 while leaving
every other frame and region of @Video1 pixel-locked.
"""

from __future__ import annotations

import os
import pathlib
import re
import shutil
import tempfile
from contextlib import ExitStack
import subprocess
from collections import deque
from dataclasses import dataclass
from typing import Literal, Optional, Sequence, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageFilter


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

MaskMode = Literal["color_red", "color", "box", "ellipse", "sam2"]


@dataclass
class MaskResult:
    masked_video: str
    preview_sheet: str
    total_frames: int
    masked_frame_count: int
    start_frame: int
    end_frame: int
    roi: Tuple[int, int, int, int]
    mode: MaskMode
    mask_rgb: Tuple[int, int, int]

    def to_dict(self) -> dict:
        return self.__dict__.copy()


def parse_hex_color(hex_str: str) -> Tuple[int, int, int]:
    s = hex_str.strip().lstrip("#")
    if len(s) != 6:
        raise ValueError(f"Expected 6-digit hex color, got: {hex_str}")
    return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))


def _filter_largest_component(binary: np.ndarray, *, min_fraction: float = 0.04, min_pixels: int = 180) -> np.ndarray:
    """Keep the primary connected component(s) via fast 4x-downsampled BFS to drop stray specular specks."""
    h, w = binary.shape
    step = 4 if min(h, w) >= 64 else 1
    small = binary[::step, ::step]
    sh, sw = small.shape
    labels = np.zeros((sh, sw), dtype=np.int32)
    cur = 0
    counts: dict[int, int] = {}
    for y in range(sh):
        row = small[y]
        lrow = labels[y]
        for x in range(sw):
            if row[x] and lrow[x] == 0:
                cur += 1
                q = deque([(y, x)])
                labels[y, x] = cur
                c = 0
                while q:
                    cy, cx = q.popleft()
                    c += 1
                    for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
                        if 0 <= ny < sh and 0 <= nx < sw and small[ny, nx] and labels[ny, nx] == 0:
                            labels[ny, nx] = cur
                            q.append((ny, nx))
                counts[cur] = c
    if not counts:
        return np.zeros_like(binary, dtype=bool)
    max_c = max(counts.values())
    min_small = max(1, min_pixels // (step * step))
    if max_c < min_small:
        return np.zeros_like(binary, dtype=bool)
    keep_ids = {k for k, v in counts.items() if v >= max(min_small, int(max_c * min_fraction))}
    keep_small = np.isin(labels, list(keep_ids))
    if step == 1:
        return keep_small
    up = Image.fromarray((keep_small.astype(np.uint8) * 255), mode="L").resize((w, h), Image.Resampling.NEAREST)
    return (np.array(up) > 127) & binary


def compute_frame_mask(
    frame_rgb: np.ndarray,
    roi: Tuple[int, int, int, int],
    *,
    mode: MaskMode = "color_red",
    dilate_px: int = 12,
    red_min: int = 26,
    red_ratio: float = 1.22,
    red_delta: float = 8.0,
    keep_largest: bool = True,
    target_rgb: Tuple[int, int, int] = (180, 35, 35),
    color_tolerance: float = 60.0,
) -> np.ndarray:
    """Return a boolean (H, W) mask inside roi for a single RGB uint8 frame."""
    h, w, _ = frame_rgb.shape
    x1, y1, x2, y2 = roi
    x1 = max(0, min(w, x1))
    y1 = max(0, min(h, y1))
    x2 = max(x1, min(w, x2))
    y2 = max(y1, min(h, y2))

    mask = np.zeros((h, w), dtype=bool)
    if x2 <= x1 or y2 <= y1:
        return mask

    if mode == "box":
        mask[y1:y2, x1:x2] = True
        return mask

    if mode == "ellipse":
        yy, xx = np.mgrid[y1:y2, x1:x2].astype(np.float32)
        cx = (x1 + x2) / 2.0
        cy = (y1 + y2) / 2.0
        rx = max(1.0, (x2 - x1) / 2.0)
        ry = max(1.0, (y2 - y1) / 2.0)
        inside = ((xx - cx) / rx) ** 2 + ((yy - cy) / ry) ** 2 <= 1.0
        mask[y1:y2, x1:x2] = inside
        return mask

    if mode == "color":
        sub = frame_rgb[y1:y2, x1:x2].astype(np.float32)
        tgt = np.array(target_rgb, dtype=np.float32)
        dist = np.sqrt(np.sum((sub - tgt) ** 2, axis=2))
        hit = dist <= float(color_tolerance)
        if keep_largest and np.any(hit):
            hit = _filter_largest_component(hit)
        if np.any(hit):
            hit = _dilate_bool_mask(hit, dilate_px)
            mask[y1:y2, x1:x2] = hit
        return mask

    if mode == "color_red":
        sub = frame_rgb[y1:y2, x1:x2].astype(np.float32)
        r, g, b = sub[:, :, 0], sub[:, :, 1], sub[:, :, 2]
        # Red preset: detect red-dominant pixels even in dim shadow
        is_red = (r >= float(red_min)) & (r >= g * red_ratio) & (r >= b * red_ratio) & ((r - np.maximum(g, b)) >= float(red_delta))
        if not np.any(is_red):
            return mask
        # Morphological close to bridge dark knuckle/shadow creases inside the silhouette
        m_img = Image.fromarray((is_red.astype(np.uint8) * 255), mode="L")
        m_img = m_img.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.MaxFilter(15)).filter(ImageFilter.MinFilter(9))
        closed = np.array(m_img) > 127
        if keep_largest:
            closed = _filter_largest_component(closed)
        if not np.any(closed):
            return mask
        m_img = Image.fromarray((closed.astype(np.uint8) * 255), mode="L")
        if dilate_px > 0:
            rem = dilate_px
            while rem > 0:
                step = min(rem, 10)
                m_img = m_img.filter(ImageFilter.MaxFilter(step * 2 + 1))
                rem -= step
        mask[y1:y2, x1:x2] = np.array(m_img) > 127
        return mask

    raise ValueError(f"Unsupported mask mode: {mode}")


def _dilate_bool_mask(binary: np.ndarray, dilate_px: int) -> np.ndarray:
    if dilate_px <= 0 or not np.any(binary):
        return binary
    try:
        import cv2
        k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (dilate_px * 2 + 1, dilate_px * 2 + 1))
        return cv2.dilate(binary.astype(np.uint8), k, iterations=1) > 0
    except Exception:
        m_img = Image.fromarray((binary.astype(np.uint8) * 255), mode="L")
        rem = dilate_px
        while rem > 0:
            step = min(rem, 10)
            m_img = m_img.filter(ImageFilter.MaxFilter(step * 2 + 1))
            rem -= step
        return np.array(m_img) > 127


def run_sam2_video_masks(
    frame_paths: Sequence[pathlib.Path],
    *,
    keyframe_rel: int,
    pos_points: Sequence[Tuple[float, float]],
    neg_points: Sequence[Tuple[float, float]] = (),
    roi: Optional[Tuple[int, int, int, int]] = None,
    dilate_px: int = 8,
    model_id: str = "facebook/sam2.1-hiera-large",
) -> list[np.ndarray]:
    """Run Meta SAM 2.1 Video bidirectional masklet tracking (zero manual drawing)."""
    try:
        import torch
        from transformers import Sam2VideoModel, Sam2VideoProcessor
    except ImportError as exc:
        raise RuntimeError(
            "SAM 2.1 tracking needs optional dependencies. "
            "Install with: pip install legends-seedance[sam2]"
        ) from exc

    if not pos_points:
        raise ValueError("SAM 2.1 mode requires at least one positive point (--pos-points).")

    device = "cuda" if torch.cuda.is_available() else "cpu"
    dtype = torch.bfloat16 if device == "cuda" else torch.float32

    frames = []
    for _p in frame_paths:
        with Image.open(_p) as _im:
            frames.append(_im.convert("RGB"))
    w, h = frames[0].size

    processor = Sam2VideoProcessor.from_pretrained(model_id)
    model = Sam2VideoModel.from_pretrained(model_id).to(device=device, dtype=dtype)
    model.eval()

    session = processor.init_video_session(
        video=frames,
        inference_device=device,
        processing_device="cpu",
        video_storage_device="cpu",
        dtype=dtype,
    )

    pts = [[float(x), float(y)] for x, y in pos_points] + [[float(x), float(y)] for x, y in neg_points]
    lbls = [1] * len(pos_points) + [0] * len(neg_points)

    processor.add_inputs_to_inference_session(
        inference_session=session,
        frame_idx=int(keyframe_rel),
        obj_ids=1,
        input_points=[[pts]],
        input_labels=[[lbls]],
    )

    masks_by_rel: dict[int, np.ndarray] = {}
    with torch.inference_mode():
        # Forward pass from keyframe -> end
        for out in model.propagate_in_video_iterator(
            inference_session=session,
            start_frame_idx=int(keyframe_rel),
            reverse=False,
        ):
            pp = processor.post_process_masks(
                [out.pred_masks],
                original_sizes=[[h, w]],
                binarize=True,
            )[0]
            masks_by_rel[int(out.frame_idx)] = (pp[0, 0].detach().cpu().numpy() > 0)

        # Backward pass from keyframe -> start (when keyframe > 0)
        if keyframe_rel > 0:
            for out in model.propagate_in_video_iterator(
                inference_session=session,
                start_frame_idx=int(keyframe_rel),
                reverse=True,
            ):
                if int(out.frame_idx) in masks_by_rel:
                    continue
                pp = processor.post_process_masks(
                    [out.pred_masks],
                    original_sizes=[[h, w]],
                    binarize=True,
                )[0]
                masks_by_rel[int(out.frame_idx)] = (pp[0, 0].detach().cpu().numpy() > 0)

    out_masks: list[np.ndarray] = []
    for rel_i in range(len(frames)):
        m = masks_by_rel.get(rel_i, np.zeros((h, w), dtype=bool))
        if dilate_px > 0:
            m = _dilate_bool_mask(m, dilate_px)
        if roi is not None:
            x1, y1, x2, y2 = roi
            clamped = np.zeros_like(m, dtype=bool)
            clamped[max(0, y1):min(h, y2), max(0, x1):min(w, x2)] = m[max(0, y1):min(h, y2), max(0, x1):min(w, x2)]
            m = clamped
        out_masks.append(m)

    del model, session
    if torch.cuda.is_available():
        torch.cuda.empty_cache()
    return out_masks


def _create_masked_video_impl(
    src_mp4: str | pathlib.Path,
    out_mp4: str | pathlib.Path,
    preview_jpg: str | pathlib.Path,
    *,
    start_frame: int,
    end_frame: int,
    roi: Tuple[int, int, int, int],
    mode: MaskMode = "color_red",
    mask_hex: str = "#00FF44",
    dilate_px: int = 12,
    red_min: int = 26,
    red_ratio: float = 1.22,
    red_delta: float = 8.0,
    keep_largest: bool = True,
    target_rgb: Tuple[int, int, int] = (180, 35, 35),
    color_tolerance: float = 60.0,
    keyframe: Optional[int] = None,
    pos_points: Sequence[Tuple[float, float]] = (),
    neg_points: Sequence[Tuple[float, float]] = (),
    sam2_model: str = "facebook/sam2.1-hiera-large",
    mask_dir: Optional[str | pathlib.Path] = None,
    fps: int = 24,
    work_dir: Optional[str | pathlib.Path] = None,
    preview_frames: Optional[Sequence[int]] = None,
) -> MaskResult:
    """Generate a silent masked MP4 with high-contrast inpaint mask on [start_frame, end_frame] + visual preview sheet."""
    src = _resolve_input_file(src_mp4)
    out = _resolve_output_path(out_mp4)
    prev = _resolve_output_path(preview_jpg)
    _guard_distinct(src, out)
    _guard_distinct(src, prev)
    work = pathlib.Path(work_dir).expanduser().resolve()
    in_dir = work / "in"
    out_dir = work / "out"
    for d in (in_dir, out_dir):
        if d.exists():
            shutil.rmtree(d)
        d.mkdir(parents=True)

    subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(src), "-fps_mode", "passthrough", str(in_dir / "%08d.png")],
        check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    pngs = sorted(in_dir.glob("*.png"))
    total = len(pngs)
    if total == 0:
        raise RuntimeError(f"No frames extracted from {src}")

    mask_rgb = parse_hex_color(mask_hex)
    mask_arr_val = np.array(mask_rgb, dtype=np.uint8)
    masked_count = 0

    m_dir_path = pathlib.Path(mask_dir).expanduser().resolve() if mask_dir else None
    if m_dir_path is not None:
        m_dir_path.mkdir(parents=True, exist_ok=True)
        for _old in m_dir_path.glob("*.png"):
            if re.fullmatch(r"[0-9]{8}\.png", _old.name):
                _old.unlink()

    sam2_masks: dict[int, np.ndarray] = {}
    if mode == "sam2":
        sf = max(0, start_frame)
        ef = min(total - 1, end_frame)
        slice_paths = pngs[sf : ef + 1]
        kf_abs = keyframe if keyframe is not None else (sf + ef) // 2
        kf_rel = max(0, min(len(slice_paths) - 1, kf_abs - sf))
        tracked = run_sam2_video_masks(
            slice_paths,
            keyframe_rel=kf_rel,
            pos_points=pos_points,
            neg_points=neg_points,
            roi=roi,
            dilate_px=dilate_px,
            model_id=sam2_model,
        )
        for rel_i, m in enumerate(tracked):
            sam2_masks[sf + rel_i] = m

    for idx, p in enumerate(pngs):
        dst_p = out_dir / p.name
        if start_frame <= idx <= end_frame:
            with Image.open(p) as _im:
                im = _im.convert("RGB")
            arr = np.array(im, dtype=np.uint8)
            if mode == "sam2":
                m = sam2_masks.get(idx, np.zeros(arr.shape[:2], dtype=bool))
            else:
                m = compute_frame_mask(
                    arr,
                    roi,
                    mode=mode,
                    dilate_px=dilate_px,
                    red_min=red_min,
                    red_ratio=red_ratio,
                    red_delta=red_delta,
                    keep_largest=keep_largest,
                    target_rgb=target_rgb,
                    color_tolerance=color_tolerance,
                )
            if m_dir_path is not None:
                Image.fromarray((m.astype(np.uint8) * 255), mode="L").save(m_dir_path / p.name)
            if np.any(m):
                arr[m] = mask_arr_val
                masked_count += 1
            Image.fromarray(arr, mode="RGB").save(dst_p)
        else:
            shutil.copy2(p, dst_p)

    out.parent.mkdir(parents=True, exist_ok=True)
    crf = "20" if total > 240 else "14"
    tmp_out = _atomic_tmp_path(out)
    try:
        subprocess.run(
            [
                "ffmpeg", "-y", "-v", "error",
                "-framerate", str(fps), "-i", str(out_dir / "%08d.png"),
                "-an",
                "-c:v", "libx264", "-preset", "fast", "-crf", crf, "-pix_fmt", "yuv420p",
                "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
                "-movflags", "+faststart",
                str(tmp_out),
            ],
            check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(tmp_out), "-f", "null", "-"],
                       check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        os.replace(tmp_out, out)
    except BaseException:
        tmp_out.unlink(missing_ok=True)
        raise

    # Build 4-row paired preview sheet (BASE left vs MASKED right) inside the active window
    if preview_frames is None:
        span = max(1, end_frame - start_frame)
        picks = sorted(
            {
                max(0, min(total - 1, start_frame + int(span * q)))
                for q in (0.15, 0.38, 0.62, 0.85)
            }
        )
    else:
        picks = [max(0, min(total - 1, f)) for f in preview_frames]

    tile_w, tile_h = 640, 360
    sheet = Image.new("RGB", (tile_w * 2, tile_h * len(picks)), (10, 10, 10))
    draw = ImageDraw.Draw(sheet)
    for ridx, fnum in enumerate(picks):
        with Image.open(pngs[fnum]) as _io:
            im_orig = _io.convert("RGB").resize((tile_w, tile_h), Image.Resampling.LANCZOS)
        with Image.open(out_dir / pngs[fnum].name) as _im2:
            im_mask = _im2.convert("RGB").resize((tile_w, tile_h), Image.Resampling.LANCZOS)
        y0 = ridx * tile_h
        sheet.paste(im_orig, (0, y0))
        sheet.paste(im_mask, (tile_w, y0))
        draw.rectangle([4, y0 + 4, 210, y0 + 26], fill=(0, 0, 0))
        draw.text((8, y0 + 8), f"BASE f={fnum} ({fnum / fps:.2f}s)", fill=(255, 255, 0))
        draw.rectangle([tile_w + 4, y0 + 4, tile_w + 230, y0 + 26], fill=(0, 0, 0))
        draw.text((tile_w + 8, y0 + 8), f"MASKED f={fnum} ({fnum / fps:.2f}s)", fill=(0, 255, 100))

    prev.parent.mkdir(parents=True, exist_ok=True)
    tmp_prev = _atomic_tmp_path(prev)
    try:
        sheet.save(tmp_prev, quality=92)
        os.replace(tmp_prev, prev)
    except BaseException:
        tmp_prev.unlink(missing_ok=True)
        raise

    return MaskResult(
        masked_video=str(out),
        preview_sheet=str(prev),
        total_frames=total,
        masked_frame_count=masked_count,
        start_frame=start_frame,
        end_frame=end_frame,
        roi=roi,
        mode=mode,
        mask_rgb=mask_rgb,
    )


def create_masked_video(src_mp4, out_mp4, preview_jpg, **kwargs):
    """Masker wrapper: uses system temp when work_dir is not supplied."""
    with ExitStack() as stack:
        if not kwargs.get("work_dir"):
            kwargs["work_dir"] = stack.enter_context(
                tempfile.TemporaryDirectory(prefix="legends_seedance_"))
        return _create_masked_video_impl(src_mp4, out_mp4, preview_jpg, **kwargs)

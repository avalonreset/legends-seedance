"""Media probing, cost estimation, portable RIFE retiming, and QC sheets."""

from __future__ import annotations

import json
import math
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
from contextlib import ExitStack
from dataclasses import dataclass, field
from typing import Literal, Optional, Sequence, Tuple

from PIL import Image, ImageDraw

ModelVersion = Literal["2.0", "2.5"]

MIN_VIDEO_EDIT_SECONDS = 4.0
MODEL_BOUNDS = {
    "2.0": {"max_seconds": 15.0, "max_refs": 12, "max_images": 9, "max_videos": 3, "max_audio": 3},
    "2.5": {"max_seconds": 30.0, "max_refs": 50, "max_images": 30, "max_videos": 10, "max_audio": 10},
}
MAX_VIDEO_EDIT_SECONDS = 30.0
AAC_PRIMING_CAP_S = 29.96
MAX_AUDIO_REF_MB = 15.0
MAX_VIDEO_UPLOAD_MB = 200.0

RATE_PER_SEC_1080P = 3.60
RES_MULTIPLIERS = {"480p": 0.35, "720p": 0.55, "1080p": 1.0}

RIFE_ENV_BIN = "LEGENDS_SEEDANCE_RIFE_BIN"
RIFE_ENV_DIRS = ("LEGENDS_SEEDANCE_RIFE_DIR", "RIFE_NCNN_VULKAN")
RIFE_BINARY_NAMES = ("rife-ncnn-vulkan", "rife-ncnn-vulkan.exe")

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
    os.close(fd) if "os" in globals() else __import__("os").close(fd)
    return pathlib.Path(name)



def model_bounds(model: str = "2.5") -> dict:
    return MODEL_BOUNDS.get(str(model), MODEL_BOUNDS["2.5"])


def aac_priming_risk(duration_s: float) -> bool:
    """True when duration sits in the AAC priming overflow zone above 29.96s."""
    return AAC_PRIMING_CAP_S < duration_s <= 30.05 + 1e-9


def check_duration_bounds(duration_s: float, model: str = "2.5") -> dict:
    b = model_bounds(model)
    max_s = float(b["max_seconds"])
    warnings = []
    if aac_priming_risk(duration_s):
        warnings.append(
            f"AAC priming overflow risk: {duration_s:.3f}s exceeds the {AAC_PRIMING_CAP_S}s "
            "priming cap. Trim to 719 frames at 24 fps (29.96s) before upload."
        )
    return {
        "model": str(model),
        "min_seconds": MIN_VIDEO_EDIT_SECONDS,
        "max_seconds": max_s,
        "max_refs": int(b["max_refs"]),
        "duration_s": round(duration_s, 6),
        "fits": MIN_VIDEO_EDIT_SECONDS - 1e-4 <= duration_s <= max_s + 1e-4,
        "needs_pre_stretch": duration_s < MIN_VIDEO_EDIT_SECONDS - 1e-4,
        "exceeds_max": duration_s > max_s + 1e-4,
        "aac_priming_risk": aac_priming_risk(duration_s),
        "aac_priming_cap_s": AAC_PRIMING_CAP_S,
        "warnings": warnings,
    }


def find_rife_binary(explicit: str | pathlib.Path | None = None) -> Optional[pathlib.Path]:
    """Portable RIFE discovery: explicit path, env vars, then PATH lookup."""
    candidates: list[pathlib.Path] = []
    if explicit:
        p = pathlib.Path(explicit)
        candidates.append(p)
        if p.is_dir():
            candidates += [p / n for n in RIFE_BINARY_NAMES]
    env_bin = os.environ.get(RIFE_ENV_BIN)
    if env_bin:
        candidates.append(pathlib.Path(env_bin).expanduser())
    for var in RIFE_ENV_DIRS:
        val = os.environ.get(var)
        if val:
            d = pathlib.Path(val).expanduser()
            candidates.append(d)
            candidates += [d / n for n in RIFE_BINARY_NAMES]
    for c in candidates:
        if c.is_file():
            return c
    for name in RIFE_BINARY_NAMES:
        found = shutil.which(name)
        if found:
            return pathlib.Path(found)
    return None


def rife_status(explicit: str | pathlib.Path | None = None) -> dict:
    binary = find_rife_binary(explicit)
    ffmpeg = shutil.which("ffmpeg")
    return {
        "binary": str(binary) if binary else None,
        "available": binary is not None,
        "ffmpeg_minterpolate_fallback": ffmpeg is not None,
        "env_bin": RIFE_ENV_BIN,
        "install_hint": (
            "Install rife-ncnn-vulkan and put it on PATH, or set "
            f"{RIFE_ENV_BIN} to its full path. Without it, finish falls back "
            "to ffmpeg minterpolate (slower, softer motion interpolation)."
        ),
    }


@dataclass
class MediaProbe:
    path: str
    width: int
    height: int
    fps_str: str
    fps: float
    frames: int
    duration_s: float
    video_codec: str
    has_audio: bool
    audio_sample_rate: Optional[int]
    audio_duration_s: Optional[float]
    needs_pre_stretch: bool
    exceeds_max_duration: bool
    recommended_prep: str
    est_credits_480p: float
    est_credits_720p: float
    est_credits_1080p: float
    model: str = "2.5"
    max_seconds: float = 30.0
    max_refs: int = 50
    file_size_mb: float = 0.0
    aac_priming_risk: bool = False
    warnings: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return dict(self.__dict__)


def _parse_rate(rate_str: str) -> float:
    if "/" in rate_str:
        num, den = rate_str.split("/", 1)
        d = float(den)
        return float(num) / d if d else 0.0
    return float(rate_str)


def estimate_cost(duration_s: float, resolution: str = "1080p", platform: str = "generic") -> float:
    """Rough credit estimate. Rates vary by host; treat as a planning hint."""
    billed_sec = max(4.0, math.ceil(duration_s))
    mult = RES_MULTIPLIERS.get(resolution.lower(), 1.0)
    return round(billed_sec * RATE_PER_SEC_1080P * mult, 2)


def estimate_topview_cost(duration_s: float, resolution: str = "1080p") -> float:
    return estimate_cost(duration_s, resolution, platform="topview")


def probe_media(path: str | pathlib.Path, model: str = "2.5") -> MediaProbe:
    """Measure decoded frames, fps, audio, file size, and model bounds."""
    p = _resolve_input_file(path)
    if not shutil.which("ffprobe"):
        raise RuntimeError("ffprobe not found on PATH. Install ffmpeg first.")
    raw = subprocess.check_output(
        ["ffprobe", "-v", "error", "-count_frames", "-show_streams", "-show_format", "-of", "json", "--", str(p)],
        text=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    info = json.loads(raw)
    v = next(s for s in info["streams"] if s["codec_type"] == "video")
    a = next((s for s in info["streams"] if s["codec_type"] == "audio"), None)
    fps_str = v.get("r_frame_rate") or "24/1"
    fps = _parse_rate(fps_str)
    frames = int(v.get("nb_read_frames") or v.get("nb_frames") or 0)
    duration_s = frames / fps if fps > 0 and frames > 0 else float(v.get("duration") or info["format"].get("duration") or 0.0)
    bounds = check_duration_bounds(duration_s, model)
    size_mb = round(p.stat().st_size / (1024 * 1024), 4)
    warnings = list(bounds["warnings"])
    if size_mb > MAX_VIDEO_UPLOAD_MB:
        warnings.append(f"File is {size_mb:.1f} MB, above the {MAX_VIDEO_UPLOAD_MB:.0f} MB API upload cap.")
    if a is not None and size_mb > MAX_AUDIO_REF_MB:
        warnings.append(
            f"File is {size_mb:.1f} MB. Standalone audio references cap at {MAX_AUDIO_REF_MB:.0f} MB on Seedance 2.5."
        )
    if bounds["needs_pre_stretch"]:
        target_f = int(math.ceil(MIN_VIDEO_EDIT_SECONDS * fps)) if fps else 96
        rec = f"Pre-stretch {frames}f to {target_f}f ({MIN_VIDEO_EDIT_SECONDS:.2f}s) via RIFE before upload, then retime back to {frames}f after download."
    elif bounds["exceeds_max"]:
        rec = f"Exceeds Seedance {model} max {bounds['max_seconds']:.0f}s ({duration_s:.2f}s). Split into shorter chunks or retime."
    else:
        rec = f"Within Seedance {model} {MIN_VIDEO_EDIT_SECONDS:.0f}-{bounds['max_seconds']:.0f}s window ({duration_s:.3f}s, {frames}f). Upload directly (strip audio if silent)."
    eff_dur = max(MIN_VIDEO_EDIT_SECONDS, duration_s)
    return MediaProbe(
        path=str(p), width=int(v["width"]), height=int(v["height"]), fps_str=fps_str,
        fps=round(fps, 4), frames=frames, duration_s=round(duration_s, 6),
        video_codec=str(v.get("codec_name") or ""), has_audio=a is not None,
        audio_sample_rate=int(a["sample_rate"]) if a and a.get("sample_rate") else None,
        audio_duration_s=float(a["duration"]) if a and a.get("duration") else None,
        needs_pre_stretch=bool(bounds["needs_pre_stretch"]),
        exceeds_max_duration=bool(bounds["exceeds_max"]),
        recommended_prep=rec,
        est_credits_480p=estimate_cost(eff_dur, "480p"),
        est_credits_720p=estimate_cost(eff_dur, "720p"),
        est_credits_1080p=estimate_cost(eff_dur, "1080p"),
        model=str(model), max_seconds=float(bounds["max_seconds"]), max_refs=int(bounds["max_refs"]),
        file_size_mb=size_mb, aac_priming_risk=bool(bounds["aac_priming_risk"]), warnings=warnings,
    )


def _run_logged(args: Sequence[str | pathlib.Path], log_path: pathlib.Path) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with open(log_path, "w", encoding="utf-8") as f:
        subprocess.run([str(a) for a in args], stdout=f, stderr=subprocess.STDOUT, check=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def strip_audio_copy(src_mp4: str | pathlib.Path, dst_mp4: str | pathlib.Path) -> pathlib.Path:
    src_r = _resolve_input_file(src_mp4)
    dst = _resolve_output_path(dst_mp4)
    _guard_distinct(src_r, dst)
    tmp_out = _atomic_tmp_path(dst)
    try:
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(src_r), "-c:v", "copy", "-an", str(tmp_out)],
                       check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        os.replace(tmp_out, dst)
    except BaseException:
        tmp_out.unlink(missing_ok=True)
        raise
    return dst


def _ffmpeg_minterpolate_frames(inp_dir: pathlib.Path, out_dir: pathlib.Path, n_in: int,
                                target_frames: int, fps: int, work: pathlib.Path) -> None:
    """Retiming fallback using ffmpeg minterpolate, mapped to an exact frame count."""
    print("WARNING: rife-ncnn-vulkan not found; falling back to ffmpeg minterpolate.", file=sys.stderr)
    tmp_dir = work / "minterpolate-out"
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)
    tmp_dir.mkdir(parents=True)
    rate = max(1.0, fps * target_frames / max(1, n_in))
    _run_logged(["ffmpeg", "-y", "-v", "error", "-framerate", str(fps), "-i", inp_dir / "%08d.png",
                 "-vf", f"minterpolate=fps={rate:.4f}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir",
                 "-fps_mode", "passthrough", tmp_dir / "%08d.png"], work / "minterpolate.log")
    produced = sorted(tmp_dir.glob("*.png"))
    if not produced:
        produced = sorted(inp_dir.glob("*.png"))
    for i in range(target_frames):
        src_idx = min(len(produced) - 1, int(round(i * (len(produced) - 1) / max(1, target_frames - 1)))) if target_frames > 1 else 0
        shutil.copy2(produced[src_idx], out_dir / f"{i + 1:08d}.png")


def _rife_retime_video_impl(
    src_mp4: str | pathlib.Path,
    out_mp4: str | pathlib.Path,
    target_frames: int,
    *,
    work_dir: str | pathlib.Path,
    fps: int = 24,
    audio_wav: Optional[str | pathlib.Path] = None,
    scale_1080p: bool = False,
    crf: int = 16,
    rife_dir: Optional[pathlib.Path] = None,
    rife_bin: Optional[str | pathlib.Path] = None,
    retime_backend: str = "auto",
) -> MediaProbe:
    """Retime a clip to exact target_frames via portable RIFE, with ffmpeg fallback."""
    src_mp4 = _resolve_input_file(src_mp4)
    if audio_wav:
        audio_wav = _resolve_input_file(audio_wav)
    out_mp4 = _resolve_output_path(out_mp4)
    _guard_distinct(src_mp4, out_mp4)
    work = pathlib.Path(work_dir).expanduser().resolve()
    inp_dir = work / "rife-in"
    out_dir = work / f"rife-out-{target_frames}"
    for d in (inp_dir, out_dir):
        if d.exists():
            shutil.rmtree(d)
        d.mkdir(parents=True)
    extract_cmd: list[str | pathlib.Path] = ["ffmpeg", "-v", "error", "-i", src_mp4]
    if scale_1080p:
        extract_cmd += ["-vf", "scale=1920:1080:flags=lanczos"]
    extract_cmd += ["-fps_mode", "passthrough", inp_dir / "%08d.png"]
    _run_logged(extract_cmd, work / "extract.log")
    extracted = sorted(inp_dir.glob("*.png"))
    n_in = len(extracted)
    if n_in == 0:
        raise RuntimeError(f"No frames extracted from {src_mp4}")
    if n_in == target_frames:
        for f in extracted:
            shutil.copy2(f, out_dir / f.name)
    else:
        explicit = rife_bin or rife_dir
        binary = find_rife_binary(explicit) if retime_backend in ("auto", "rife") else None
        if binary is not None:
            cmd: list[str | pathlib.Path] = [binary, "-i", inp_dir, "-o", out_dir, "-n", str(target_frames)]
            model_dir = binary.parent / "rife-v4.26-large"
            if model_dir.exists():
                cmd += ["-m", model_dir]
            cmd += ["-j", "1:2:2", "-f", "%08d.png"]
            try:
                _run_logged(cmd, work / "rife.log")
            except subprocess.CalledProcessError:
                if retime_backend == "rife":
                    raise
                _ffmpeg_minterpolate_frames(inp_dir, out_dir, n_in, target_frames, fps, work)
        elif retime_backend == "rife":
            raise FileNotFoundError(
                "rife-ncnn-vulkan not found. Set " + RIFE_ENV_BIN +
                ", put rife-ncnn-vulkan on PATH, or use --retime-backend ffmpeg.")
        else:
            _ffmpeg_minterpolate_frames(inp_dir, out_dir, n_in, target_frames, fps, work)
    final_pngs = sorted(out_dir.glob("*.png"))
    if len(final_pngs) != target_frames:
        raise RuntimeError(f"Retiming produced {len(final_pngs)} frames, expected {target_frames}")
    out_path = pathlib.Path(out_mp4)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    enc: list[str | pathlib.Path] = ["ffmpeg", "-y", "-v", "error", "-framerate", str(fps), "-i", out_dir / "%08d.png"]
    if audio_wav:
        enc += ["-i", audio_wav, "-map", "0:v:0", "-map", "1:a:0"]
    else:
        enc += ["-an"]
    enc += ["-c:v", "libx264", "-preset", "fast", "-crf", str(crf), "-pix_fmt", "yuv420p",
            "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709"]
    if audio_wav:
        enc += ["-c:a", "aac", "-b:a", "320k"]
    tmp_out = _atomic_tmp_path(out_path)
    enc += ["-movflags", "+faststart", tmp_out]
    try:
        _run_logged(enc, work / "encode.log")
        _run_logged(["ffmpeg", "-v", "error", "-i", tmp_out, "-f", "null", "-"], work / "decode.log")
        os.replace(tmp_out, out_path)
    except BaseException:
        tmp_out.unlink(missing_ok=True)
        raise
    return probe_media(out_path)


def _build_comparison_sheet_impl(
    left_video: str | pathlib.Path,
    right_video: str | pathlib.Path,
    out_jpg: str | pathlib.Path,
    frame_indices: Sequence[int],
    *,
    left_label: str = "SRC",
    right_label: str = "OUT",
    fps: float = 24.0,
    roi: Optional[Tuple[int, int, int, int]] = None,
    work_dir: Optional[str | pathlib.Path] = None,
) -> pathlib.Path:
    left_video = _resolve_input_file(left_video)
    right_video = _resolve_input_file(right_video)
    out_jpg = _resolve_output_path(out_jpg)
    _guard_distinct(left_video, out_jpg)
    _guard_distinct(right_video, out_jpg)
    try:
        _frames = min(probe_media(left_video).frames, probe_media(right_video).frames)
    except Exception:
        _frames = 0
    frame_indices = [max(0, min(int(f), _frames - 1)) if _frames > 0 else max(0, int(f)) for f in frame_indices]
    tmp = pathlib.Path(work_dir).expanduser().resolve()
    tmp.mkdir(parents=True, exist_ok=True)
    tile_w, tile_h = 640, 360
    sheet = Image.new("RGB", (tile_w * 2, tile_h * len(frame_indices)), (10, 10, 10))
    draw = ImageDraw.Draw(sheet)
    for idx, fnum in enumerate(frame_indices):
        lp = tmp / f"l_{fnum:04d}.jpg"
        rp = tmp / f"r_{fnum:04d}.jpg"
        for src, dst in ((left_video, lp), (right_video, rp)):
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(src), "-vf", f"select=eq(n\\,{fnum})",
                            "-vframes", "1", "-q:v", "2", str(dst)], check=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        with Image.open(lp) as _iml:
            im_l = _iml.convert("RGB")
        with Image.open(rp) as _imr:
            im_r = _imr.convert("RGB")
        if roi is not None:
            im_l = im_l.crop(roi)
            im_r = im_r.crop(roi)
        im_l = im_l.resize((tile_w, tile_h), Image.Resampling.LANCZOS)
        im_r = im_r.resize((tile_w, tile_h), Image.Resampling.LANCZOS)
        y0 = idx * tile_h
        sheet.paste(im_l, (0, y0))
        sheet.paste(im_r, (tile_w, y0))
        draw.rectangle([4, y0 + 4, 210, y0 + 26], fill=(0, 0, 0))
        draw.text((8, y0 + 8), f"{left_label} f={fnum} ({fnum / fps:.2f}s)", fill=(255, 255, 0))
        draw.rectangle([tile_w + 4, y0 + 4, tile_w + 210, y0 + 26], fill=(0, 0, 0))
        draw.text((tile_w + 8, y0 + 8), f"{right_label} f={fnum} ({fnum / fps:.2f}s)", fill=(0, 255, 255))
    out_path = pathlib.Path(out_jpg)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = _atomic_tmp_path(out_path)
    try:
        sheet.save(tmp_out, quality=92)
        os.replace(tmp_out, out_path)
    except BaseException:
        tmp_out.unlink(missing_ok=True)
        raise
    return out_path


def rife_retime_video(src_mp4, out_mp4, target_frames, **kwargs):
    """Retime wrapper: uses system temp when work_dir is not supplied."""
    with ExitStack() as stack:
        if not kwargs.get("work_dir"):
            kwargs["work_dir"] = stack.enter_context(
                tempfile.TemporaryDirectory(prefix="legends_seedance_"))
        return _rife_retime_video_impl(src_mp4, out_mp4, target_frames, **kwargs)


def build_comparison_sheet(left_video, right_video, out_jpg, frame_indices, **kwargs):
    """QC sheet wrapper: uses system temp when work_dir is not supplied."""
    with ExitStack() as stack:
        if not kwargs.get("work_dir"):
            kwargs["work_dir"] = stack.enter_context(
                tempfile.TemporaryDirectory(prefix="legends_seedance_"))
        return _build_comparison_sheet_impl(left_video, right_video, out_jpg, frame_indices, **kwargs)

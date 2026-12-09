"""Offline environment readiness check. No network access."""

from __future__ import annotations

import importlib.util
import platform
import shutil
import sys

from .media import rife_status


def run_doctor() -> dict:
    py_ok = sys.version_info >= (3, 10)
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    numpy_ok = importlib.util.find_spec("numpy") is not None
    pillow_ok = importlib.util.find_spec("PIL") is not None
    cv2_ok = importlib.util.find_spec("cv2") is not None
    torch_ok = importlib.util.find_spec("torch") is not None
    sam2_ok = torch_ok and importlib.util.find_spec("transformers") is not None
    rife = rife_status()
    core_ready = bool(py_ok and ffmpeg and ffprobe and numpy_ok and pillow_ok)
    hints = []
    if not py_ok:
        hints.append("Upgrade to Python 3.10 or newer.")
    if not ffmpeg or not ffprobe:
        hints.append("Install ffmpeg (includes ffprobe) and put it on PATH.")
    if not numpy_ok or not pillow_ok:
        hints.append("Install core deps: pip install legends-seedance")
    if not cv2_ok:
        hints.append("Optional fast mask dilation: pip install legends-seedance[opencv]")
    if not sam2_ok:
        hints.append("Optional SAM 2.1 video tracking: pip install legends-seedance[sam2]")
    if not rife["available"]:
        hints.append(rife["install_hint"])
    return {
        "ok": core_ready,
        "core_ready": core_ready,
        "mode": "offline",
        "network": False,
        "platform": platform.system(),
        "python": {"version": platform.python_version(), "ok": py_ok},
        "ffmpeg": {"path": ffmpeg, "ok": ffmpeg is not None},
        "ffprobe": {"path": ffprobe, "ok": ffprobe is not None},
        "numpy": {"ok": numpy_ok},
        "pillow": {"ok": pillow_ok},
        "opencv": {"ok": cv2_ok, "optional": True},
        "sam2": {"ok": sam2_ok, "optional": True, "torch": torch_ok},
        "rife": rife,
        "ready_commands": {
            "probe": core_ready, "lint": True, "compile": True, "refcard": pillow_ok,
            "mask_box_ellipse_color": core_ready, "mask_sam2": bool(core_ready and sam2_ok),
            "composite": core_ready,
            "finish": bool(core_ready and (rife["available"] or rife["ffmpeg_minterpolate_fallback"])),
        },
        "hints": hints,
    }

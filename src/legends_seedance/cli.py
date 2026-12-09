"""Unified CLI for legends-seedance."""

from __future__ import annotations

import argparse
import json
import pathlib
import subprocess
import sys
from typing import Sequence

from .compiler import (CharacterSwapSpec, CreativeEditSpec, SurgicalEditSpec, compile_character_swap,
                       compile_creative_edit, compile_side_profile_lock, compile_surgical_edit)
from .compositor import composite_patch_onto_plate
from .doctor import run_doctor
from .linter import lint_prompt
from .masker import create_masked_video
from .media import build_comparison_sheet, probe_media, rife_retime_video, strip_audio_copy
from .refcard import build_two_panel_card, crop_borderless_macro


def _parse_roi(val: str) -> tuple[int, int, int, int]:
    parts = [int(x.strip()) for x in val.split(",")]
    if len(parts) != 4:
        raise argparse.ArgumentTypeError("ROI must be x1,y1,x2,y2")
    return (parts[0], parts[1], parts[2], parts[3])


def _parse_frac_box(val: str) -> tuple[float, float, float, float]:
    parts = [float(x.strip()) for x in val.split(",")]
    if len(parts) != 4:
        raise argparse.ArgumentTypeError("Box must be x1,y1,x2,y2 in [0..1]")
    return (parts[0], parts[1], parts[2], parts[3])


def _cmd_doctor(args: argparse.Namespace) -> int:
    report = run_doctor()
    if getattr(args, "json", False):
        print(json.dumps(report, indent=2))
    else:
        print(f"core_ready: {report['core_ready']}")
        print(f"python: {report['python']['version']} ffmpeg: {report['ffmpeg']['path']}")
        for hint in report["hints"]:
            print(f"hint: {hint}")
    return 0 if report["core_ready"] else 1


def _cmd_probe(args: argparse.Namespace) -> int:
    res = probe_media(args.video, model=getattr(args, "model", "2.5"))
    data = res.to_dict()
    print(json.dumps(data, indent=2))
    for w in data["warnings"]:
        print(f"WARNING: {w}", file=sys.stderr)
    return 0


def _cmd_lint(args: argparse.Namespace) -> int:
    text = pathlib.Path(args.prompt_file).read_text(encoding="utf-8") if args.prompt_file else args.text
    banned = [b.strip() for b in (args.ban or "").split(",") if b.strip()]
    rep = lint_prompt(
        text,
        mode=args.mode,
        silent_clip=args.silent,
        expect_masked_region=args.masked,
        banned_words=banned,
        max_chars=getattr(args, "max_chars", 2000),
        model=getattr(args, "model", "2.5"),
    )
    print(json.dumps(rep.to_dict(), indent=2))
    return 0 if rep.ok else 2


def _parse_points(val: str | None) -> list[tuple[float, float]]:
    if not val:
        return []
    out: list[tuple[float, float]] = []
    for item in val.split(";"):
        item = item.strip()
        if not item:
            continue
        parts = [float(p.strip()) for p in item.split(",")]
        if len(parts) != 2:
            raise argparse.ArgumentTypeError(f"Point must be x,y, got: {item}")
        out.append((parts[0], parts[1]))
    return out


def _cmd_mask(args: argparse.Namespace) -> int:
    res = create_masked_video(
        args.video,
        args.out,
        args.preview,
        start_frame=args.start_frame,
        end_frame=args.end_frame,
        roi=args.roi,
        mode=args.mode,
        mask_hex=args.color,
        dilate_px=args.dilate,
        red_min=args.red_min,
        red_ratio=args.red_ratio,
        red_delta=args.red_delta,
        keep_largest=not args.all_blobs,
        target_rgb=tuple(int(x) for x in (getattr(args, "target_rgb", "180,35,35") or "180,35,35").split(",")),
        color_tolerance=getattr(args, "color_tolerance", 60.0),
        keyframe=args.keyframe,
        pos_points=_parse_points(args.pos_points),
        neg_points=_parse_points(args.neg_points),
        sam2_model=args.sam2_model,
        mask_dir=args.mask_dir,
        fps=args.fps,
        work_dir=args.work_dir,
    )
    print(json.dumps(res.to_dict(), indent=2))
    return 0


def _cmd_composite(args: argparse.Namespace) -> int:
    res = composite_patch_onto_plate(
        args.base,
        args.patch,
        args.out,
        roi=args.roi,
        start_frame=args.start_frame,
        end_frame=args.end_frame,
        feather_px=args.feather,
        temporal_fade=args.temporal_fade,
        mask_dir=args.mask_dir,
        mask_dilate_px=args.mask_dilate,
        fps=args.fps,
        audio_wav=args.audio_wav,
        work_dir=args.work_dir,
    )
    print(json.dumps(res.to_dict(), indent=2))
    return 0


def _cmd_finish(args: argparse.Namespace) -> int:
    res = rife_retime_video(
        args.raw,
        args.out,
        args.target_frames,
        work_dir=args.work_dir,
        fps=args.fps,
        audio_wav=args.audio_wav,
        scale_1080p=args.scale_1080p,
        crf=args.crf,
        rife_dir=pathlib.Path(args.rife_dir) if getattr(args, "rife_dir", None) else None,
        rife_bin=getattr(args, "rife_bin", None),
        retime_backend=getattr(args, "retime_backend", "auto"),
    )
    out = {"probe": res.to_dict()}
    if args.compare_with and args.qc_sheet:
        frames = [int(x.strip()) for x in args.qc_frames.split(",") if x.strip()]
        roi = _parse_roi(args.qc_roi) if args.qc_roi else None
        sheet = build_comparison_sheet(
            args.compare_with,
            args.out,
            args.qc_sheet,
            frames,
            left_label=args.left_label,
            right_label=args.right_label,
            fps=float(args.fps),
            roi=roi,
            work_dir=pathlib.Path(args.work_dir) / "qc",
        )
        out["qc_sheet"] = str(sheet)
    print(json.dumps(out, indent=2))
    return 0


def _cmd_refcard(args: argparse.Namespace) -> int:
    if args.action == "crop" and (not getattr(args, "input", None) or getattr(args, "box", None) is None or not getattr(args, "out", None)):
        print("error: refcard crop requires --input, --box and --out", file=sys.stderr)
        return 2
    if args.action == "two-panel" and (not getattr(args, "left", None) or not getattr(args, "right", None) or not getattr(args, "out", None)):
        print("error: refcard two-panel requires --left, --right and --out", file=sys.stderr)
        return 2
    if args.action == "strip-audio" and (not getattr(args, "input", None) or not getattr(args, "out", None)):
        print("error: refcard strip-audio requires --input and --out", file=sys.stderr)
        return 2
    if args.action == "crop":
        p = crop_borderless_macro(args.input, args.out, args.box, upscale=args.upscale, trim_px=args.trim)
        print(json.dumps({"ok": True, "out": str(p)}))
        return 0
    if args.action == "two-panel":
        p = build_two_panel_card(args.left, args.right, args.out)
        print(json.dumps({"ok": True, "out": str(p)}))
        return 0
    if args.action == "strip-audio":
        p = strip_audio_copy(args.input, args.out)
        print(json.dumps({"ok": True, "out": str(p)}))
        return 0
    return 2


def _cmd_compile(args: argparse.Namespace) -> int:
    _required = {
        "surgical": ("old", "new"),
        "character": ("old", "new"),
        "creative": ("new",),
        "side-profile": ("new",),
    }.get(args.template, ("new",))
    _missing = [n for n in _required if not str(getattr(args, n, "") or "").strip()]
    if _missing:
        print("error: compile --template " + str(args.template) + " requires "
              + ", ".join("--" + n for n in _missing), file=sys.stderr)
        return 2
    if args.template == "surgical":
        text = compile_surgical_edit(
            SurgicalEditSpec(
                target_window=args.window,
                old_element=args.old,
                new_element=args.new,
                contact_physics=args.physics,
                lighting_match=args.lighting,
                preserve_tail=args.preserve,
                constraints=args.constraints,
            )
        )
    elif args.template == "creative":
        text = compile_creative_edit(
            CreativeEditSpec(action="Replace", subject=args.new, environment=args.preserve or "the original scene",
                             lighting=args.lighting, constraints=args.constraints)
        )
    elif args.template == "side-profile":
        text = compile_side_profile_lock(args.new, args.physics or "", lighting=args.lighting or "")
    else:
        text = compile_character_swap(
            CharacterSwapSpec(
                old_subject=args.old,
                new_subject=args.new,
                wardrobe_details=args.wardrobe,
                framing_motion_lock=args.framing,
                lighting_and_env=args.lighting,
                silent_lips_lock=args.silent,
                preserve_letterbox=getattr(args, "preserve_letterbox", False),
                constraints=args.constraints,
            )
        )
    if args.out:
        out_p = pathlib.Path(args.out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(text, encoding="utf-8")
    rep = lint_prompt(
        text,
        mode="surgical_edit" if args.template == "surgical" else "video_edit",
        silent_clip=args.silent,
        expect_masked_region=args.masked,
        max_chars=getattr(args, "max_chars", 2000),
        model=getattr(args, "model", "2.5"),
    )
    print(json.dumps({"prompt": text, "lint": rep.to_dict()}, indent=2))
    return 0 if rep.ok else 2


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="legends-seedance", description="Seedance 2.0/2.5 Pro VFX & Production Kit")
    sub = p.add_subparsers(dest="cmd", required=True)

    sd = sub.add_parser("doctor", help="Offline environment readiness check")
    sd.add_argument("--json", action="store_true", help="Print structured JSON")
    sd.add_argument("--offline", action="store_true",
                    help="No-op compatibility flag; doctor is always offline")
    sd.set_defaults(func=_cmd_doctor)

    sp = sub.add_parser("probe", help="Inspect video frames, fps, audio, model bounds, and credit estimate")
    sp.add_argument("video")
    sp.add_argument("--model", choices=["2.0", "2.5"], default="2.5")
    sp.add_argument("--json", action="store_true", help="Print structured JSON (default output is JSON)")
    sp.set_defaults(func=_cmd_probe)

    sl = sub.add_parser("lint", help="Audit a Seedance 2.5 prompt for pass-through risks, token traps, and inline tags")
    g = sl.add_mutually_exclusive_group(required=True)
    g.add_argument("--prompt-file", "-f")
    g.add_argument("--text", "-t")
    sl.add_argument("--mode", choices=["video_edit", "surgical_edit", "reference", "extend"], default="video_edit")
    sl.add_argument("--silent", action="store_true")
    sl.add_argument("--masked", action="store_true")
    sl.add_argument("--ban", help="Comma-separated custom banned words")
    sl.add_argument("--max-chars", type=int, default=2000)
    sl.add_argument("--model", choices=["2.0", "2.5"], default="2.5")
    sl.add_argument("--json", action="store_true", help="Print structured JSON (default output is JSON)")
    sl.set_defaults(func=_cmd_lint)

    sm = sub.add_parser("mask", help="Create a surgical high-contrast inpaint masked MP4 to break Seedance pass-through")
    sm.add_argument("--video", required=True)
    sm.add_argument("--out", required=True)
    sm.add_argument("--preview", required=True)
    sm.add_argument("--start-frame", type=int, required=True)
    sm.add_argument("--end-frame", type=int, required=True)
    sm.add_argument("--roi", type=_parse_roi, required=True, help="x1,y1,x2,y2 in pixels")
    sm.add_argument("--mode", choices=["color_red", "color", "box", "ellipse", "sam2"], default="box")
    sm.add_argument("--target-rgb", default="180,35,35", help="Target R,G,B for --mode color")
    sm.add_argument("--color-tolerance", type=float, default=60.0)
    sm.add_argument("--json", action="store_true", help="Print structured JSON (default output is JSON)")
    sm.add_argument("--color", default="#00FF44")
    sm.add_argument("--dilate", type=int, default=10)
    sm.add_argument("--red-min", type=int, default=26)
    sm.add_argument("--red-ratio", type=float, default=1.22)
    sm.add_argument("--red-delta", type=float, default=8.0)
    sm.add_argument("--all-blobs", action="store_true", help="Keep all color blobs instead of filtering to primary silhouette")
    sm.add_argument("--keyframe", type=int, help="SAM 2.1 anchor frame index (defaults to window midpoint)")
    sm.add_argument("--pos-points", help="SAM 2.1 positive points 'x1,y1;x2,y2'")
    sm.add_argument("--neg-points", help="SAM 2.1 negative exclusion points 'x1,y1;x2,y2'")
    sm.add_argument("--sam2-model", default="facebook/sam2.1-hiera-large")
    sm.add_argument("--mask-dir", help="Optional directory to save per-frame binary masklets for compositor reuse")
    sm.add_argument("--fps", type=int, default=24)
    sm.add_argument("--work-dir")
    sm.set_defaults(func=_cmd_mask)

    sc = sub.add_parser("composite", help="Feather-composite an AI-repaired ROI patch back onto an approved master plate")
    sc.add_argument("--base", required=True)
    sc.add_argument("--patch", required=True)
    sc.add_argument("--out", required=True)
    sc.add_argument("--roi", type=_parse_roi, required=True)
    sc.add_argument("--start-frame", type=int, required=True)
    sc.add_argument("--end-frame", type=int, required=True)
    sc.add_argument("--feather", type=int, default=28)
    sc.add_argument("--temporal-fade", type=int, default=4)
    sc.add_argument("--mask-dir", help="Optional SAM 2.1 masklet directory for per-frame silhouette compositing")
    sc.add_argument("--mask-dilate", type=int, default=24)
    sc.add_argument("--fps", type=int, default=24)
    sc.add_argument("--audio-wav")
    sc.add_argument("--work-dir")
    sc.add_argument("--json", action="store_true", help="Print structured JSON (default output is JSON)")
    sc.set_defaults(func=_cmd_composite)

    sf = sub.add_parser("finish", help="RIFE-retime raw output to exact target frames, restore untouched WAV, and build QC sheet")
    sf.add_argument("--raw", required=True)
    sf.add_argument("--out", required=True)
    sf.add_argument("--target-frames", type=int, required=True)
    sf.add_argument("--work-dir", required=True)
    sf.add_argument("--fps", type=int, default=24)
    sf.add_argument("--audio-wav")
    sf.add_argument("--scale-1080p", action="store_true")
    sf.add_argument("--crf", type=int, default=16)
    sf.add_argument("--compare-with")
    sf.add_argument("--qc-sheet")
    sf.add_argument("--qc-frames", default="0,24,48,72")
    sf.add_argument("--qc-roi")
    sf.add_argument("--left-label", default="SRC")
    sf.add_argument("--right-label", default="OUT")
    sf.add_argument("--rife-dir", help="Directory containing rife-ncnn-vulkan")
    sf.add_argument("--rife-bin", help="Full path to rife-ncnn-vulkan binary")
    sf.add_argument("--retime-backend", choices=["auto", "rife", "ffmpeg"], default="auto")
    sf.add_argument("--json", action="store_true", help="Print structured JSON (default output is JSON)")
    sf.set_defaults(func=_cmd_finish)

    sr = sub.add_parser("refcard", help="Build deterministic reference cards or strip audio cleanly")
    sr.add_argument("action", choices=["crop", "two-panel", "strip-audio"])
    sr.add_argument("--input")
    sr.add_argument("--left")
    sr.add_argument("--right")
    sr.add_argument("--out", required=True)
    sr.add_argument("--box", type=_parse_frac_box)
    sr.add_argument("--upscale", type=float, default=2.0)
    sr.add_argument("--trim", type=int, default=4)
    sr.add_argument("--json", action="store_true", help="Print structured JSON (default output is JSON)")
    sr.set_defaults(func=_cmd_refcard)

    sk = sub.add_parser("compile", help="Compile a tight, verb-first Seedance 2.5 prompt and lint it")
    sk.add_argument("--template", choices=["surgical", "character", "creative", "side-profile"], default="surgical")
    sk.add_argument("--preserve-letterbox", action="store_true", help="Opt in: preserve existing letterbox bars")
    sk.add_argument("--model", choices=["2.0", "2.5"], default="2.5")
    sk.add_argument("--max-chars", type=int, default=2000)
    sk.add_argument("--json", action="store_true", help="Print structured JSON (default output is JSON)")
    sk.add_argument("--window", default="1.4s to 2.5s")
    sk.add_argument("--old", default="")
    sk.add_argument("--new", default="")
    sk.add_argument("--physics", default="")
    sk.add_argument("--wardrobe", default="")
    sk.add_argument("--framing", default="")
    sk.add_argument("--lighting", default="")
    sk.add_argument("--preserve", default="")
    sk.add_argument("--constraints")
    sk.add_argument("--silent", action="store_true")
    sk.add_argument("--masked", action="store_true")
    sk.add_argument("--out")
    sk.set_defaults(func=_cmd_compile)

    return p


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except subprocess.CalledProcessError as exc:
        print(f"error: command failed with exit code {exc.returncode}", file=sys.stderr)
        return 1
    except (FileNotFoundError, RuntimeError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

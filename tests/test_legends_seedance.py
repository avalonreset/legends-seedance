"""Hermetic test suite for legends-seedance."""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys

import numpy as np
import pytest
from PIL import Image

from legends_seedance.cli import build_parser, main
from legends_seedance.compiler import (
    CharacterSwapSpec, CreativeEditSpec, SurgicalEditSpec,
    compile_character_swap, compile_creative_edit,
    compile_side_profile_lock, compile_surgical_edit,
)
from legends_seedance.compositor import build_feathered_roi_alpha, composite_patch_onto_plate, temporal_weight
from legends_seedance.doctor import run_doctor
from legends_seedance.linter import MAX_RECOMMENDED_PROMPT_CHARS, lint_prompt
from legends_seedance.masker import _dilate_bool_mask, compute_frame_mask, create_masked_video, parse_hex_color
from legends_seedance.media import (
    _resolve_input_file as _media_resolve_input_file,
    aac_priming_risk, build_comparison_sheet, check_duration_bounds, estimate_cost,
    estimate_topview_cost, find_rife_binary, probe_media, rife_retime_video,
    rife_status, strip_audio_copy,
)
from legends_seedance.refcard import build_two_panel_card, crop_borderless_macro, sample_region_rgb

ROOT = pathlib.Path(__file__).resolve().parents[1]
GOOD = ("Edit @Video1 from 1.4s to 2.5s. Replace the green masked region with "
        "a natural hand from @Image1. Fingers curl around the prop rim with "
        "soft window light matching @Video1. Keep the table, background, and "
        "camera motion from @Video1 unchanged.")


def _make_synthetic_mp4(path, frames=12, size=(160, 90), color=(20, 30, 40), red_box=False):
    fdir = path.parent / f"_syn_{path.stem}"
    fdir.mkdir(parents=True, exist_ok=True)
    for i in range(frames):
        arr = np.full((size[1], size[0], 3), color, dtype=np.uint8)
        if red_box and 3 <= i <= 8:
            arr[20:60, 50:110] = (180, 35, 35)
        Image.fromarray(arr, mode="RGB").save(fdir / f"{i + 1:08d}.png")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-framerate", "24", "-i", str(fdir / "%08d.png"),
                    "-an", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "12",
                    "-pix_fmt", "yuv420p", str(path)], check=True)
    return path


def _codes(rep):
    return {i.code for i in rep.issues}


# --- doctor ---

@pytest.mark.requires_ffmpeg
def test_doctor_core_ready():
    d = run_doctor()
    assert d["core_ready"] is True
    assert d["ffmpeg"]["ok"] and d["ffprobe"]["ok"]
    assert d["numpy"]["ok"] and d["pillow"]["ok"]


@pytest.mark.requires_ffmpeg
def test_doctor_has_hints_and_ready_commands():
    d = run_doctor()
    assert d["ready_commands"]["probe"] is True
    assert d["ready_commands"]["lint"] is True
    assert isinstance(d["hints"], list)


@pytest.mark.requires_ffmpeg
def test_doctor_cli_json_exit_zero(capsys):
    assert main(["doctor", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["ok"] is True


# --- probe bounds and cost ---

def test_bounds_20_vs_25():
    assert check_duration_bounds(10.0, "2.0")["fits"]
    assert not check_duration_bounds(20.0, "2.0")["fits"]
    assert check_duration_bounds(20.0, "2.5")["fits"]
    assert check_duration_bounds(20.0, "2.0")["max_seconds"] == 15.0
    assert check_duration_bounds(20.0, "2.5")["max_refs"] == 50
    assert check_duration_bounds(20.0, "2.0")["max_refs"] == 12


def test_bounds_under_min_needs_stretch():
    b = check_duration_bounds(2.0, "2.5")
    assert b["needs_pre_stretch"] and not b["fits"]


def test_aac_priming_risk_zone():
    assert aac_priming_risk(29.99)
    assert aac_priming_risk(30.0)
    assert not aac_priming_risk(29.94)
    assert not aac_priming_risk(29.96)
    assert check_duration_bounds(29.99, "2.5")["warnings"]


def test_cost_estimator():
    assert estimate_topview_cost(4.0, "1080p") == 14.4
    assert estimate_cost(4.0, "720p") < estimate_cost(4.0, "1080p")
    assert estimate_cost(4.0, "480p") < estimate_cost(4.0, "720p")


@pytest.mark.requires_ffmpeg
def test_probe_synthetic(tmp_path):
    src = _make_synthetic_mp4(tmp_path / "a.mp4", frames=24)
    pr = probe_media(src, model="2.5")
    assert pr.frames == 24 and pr.width == 160 and pr.height == 90
    assert pr.model == "2.5" and pr.max_seconds == 30.0 and pr.max_refs == 50
    assert pr.needs_pre_stretch and pr.file_size_mb > 0


@pytest.mark.requires_ffmpeg
def test_probe_model_20(tmp_path):
    src = _make_synthetic_mp4(tmp_path / "b.mp4", frames=24)
    pr = probe_media(src, model="2.0")
    assert pr.max_seconds == 15.0 and pr.max_refs == 12


@pytest.mark.requires_ffmpeg
def test_probe_cli_json(tmp_path, capsys):
    src = _make_synthetic_mp4(tmp_path / "c.mp4", frames=12)
    assert main(["probe", str(src), "--model", "2.0", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["model"] == "2.0" and "aac_priming_risk" in data


def test_probe_missing_file():
    with pytest.raises(FileNotFoundError):
        probe_media("definitely-missing.mp4")
    assert main(["probe", "definitely-missing.mp4"]) == 1


# --- linter ---

def test_linter_good_prompt():
    rep = lint_prompt(GOOD, mode="surgical_edit", expect_masked_region=True)
    assert rep.ok, rep.to_dict()
    assert rep.has_inline_video_ref and rep.has_inline_image_ref and rep.has_timestamp_scope


def test_linter_bracket_tags():
    text = GOOD.replace("@Video1", "[Video1]").replace("@Image1", "[Image1]")
    rep = lint_prompt(text, mode="surgical_edit", expect_masked_region=True)
    assert rep.ok, rep.to_dict()
    assert rep.has_inline_video_ref and rep.has_inline_image_ref


def test_linter_template_tags():
    text = GOOD.replace("@Video1", "{{Video1}}").replace("@Image1", "{{Image1}}")
    rep = lint_prompt(text, mode="surgical_edit", expect_masked_region=True)
    assert rep.ok, rep.to_dict()


def test_linter_audio_tag():
    text = GOOD + " Sync footsteps to @Audio1."
    rep = lint_prompt(text, mode="surgical_edit", expect_masked_region=True)
    assert rep.ok, rep.to_dict()


def test_linter_pass_through_and_traps():
    bad = ("Preserve EVERY other element of Video1 completely unchanged. "
           "Make sure she wears black leggings and ballet shoes with no bow. "
           "She does not speak words. negative: extra fingers.\n\nReferences: ")
    rep = lint_prompt(bad, mode="surgical_edit", silent_clip=True, expect_masked_region=True)
    codes = _codes(rep)
    assert not rep.ok
    for code in ("MISSING_INLINE_VIDEO_TAG", "MISSING_TIMESTAMP_SCOPE", "MASK_NOT_REFERENCED",
                 "SILENT_CLIP_SPEECH_TOKEN", "TRAP_BALLET_BOW", "TRAP_NEGATED_BOW",
                 "TRAP_LEGGINGS_ANKLE_CUT", "TRAP_SD_NEGATIVE_SYNTAX",
                 "PRESERVE_FIRST_PASS_THROUGH_RISK"):
        assert code in codes, code


def test_linter_reference_video_phrase_blocked():
    rep = lint_prompt("Edit @Video1. Match the reference video closely using @Image1 for the jacket.", mode="video_edit")
    assert "REFERENCE_VIDEO_PHRASE_IN_EDIT" in _codes(rep)


def test_linter_char_cap_configurable():
    long_text = GOOD + " " + ("detail " * 400)
    assert "OVER_CHAR_CAP" in _codes(lint_prompt(long_text, mode="surgical_edit"))
    rep = lint_prompt(long_text, mode="surgical_edit", max_chars=10000)
    assert "OVER_CHAR_CAP" not in _codes(rep) and rep.max_chars == 10000
    assert MAX_RECOMMENDED_PROMPT_CHARS == 2000


def test_linter_ref_cap_by_model():
    many = "Edit @Video1 from 1.0s to 2.0s. Replace the prop using @Image20 for detail."
    assert "REF_CAP_EXCEEDED" in _codes(lint_prompt(many, mode="surgical_edit", model="2.0"))
    assert "REF_CAP_EXCEEDED" not in _codes(lint_prompt(many, mode="surgical_edit", model="2.5"))


def test_linter_empty_and_custom_ban():
    assert not lint_prompt("   ").ok
    rep = lint_prompt(GOOD, mode="surgical_edit", banned_words=["table"])
    assert "CUSTOM_BANNED_TOKEN" in _codes(rep)


def test_linter_cli_json_exit_codes(tmp_path, capsys):
    pf = tmp_path / "p.txt"
    pf.write_text(GOOD, encoding="utf-8")
    assert main(["lint", "-f", str(pf), "--mode", "surgical_edit", "--masked", "--json"]) == 0
    json.loads(capsys.readouterr().out)
    assert main(["lint", "-t", "hello world", "--mode", "video_edit", "--json"]) == 2
    capsys.readouterr()


# --- compiler ---

def test_compiler_surgical_lints_clean():
    prompt = compile_surgical_edit(SurgicalEditSpec(
        target_window="1.4s to 2.5s",
        old_element="the bright neon-green masked region on the prop",
        new_element="a natural hand with slim fingers in a matching skin tone",
        contact_physics="Fingers curl naturally around the prop rim as it lifts.",
        lighting_match="Match the soft window lighting and reflections of @Video1.",
        preserve_tail="Keep the table, background, and camera motion unchanged."))
    rep = lint_prompt(prompt, mode="surgical_edit", expect_masked_region=True)
    assert rep.ok, rep.to_dict()


def test_compiler_character_swap_no_letterbox_by_default():
    prompt = compile_character_swap(CharacterSwapSpec(
        old_subject="the standing figure", new_subject="the subject in the reference",
        wardrobe_details="a plain dark jacket",
        framing_motion_lock="Match the exact head scale, screen position, and gaze.",
        lighting_and_env="Match the cool rim lighting and hazy background.",
        silent_lips_lock=True))
    assert "letterbox" not in prompt.lower()
    assert "lips softly closed" in prompt
    assert lint_prompt(prompt, mode="video_edit", silent_clip=True).ok


def test_compiler_character_swap_letterbox_opt_in():
    prompt = compile_character_swap(CharacterSwapSpec(
        old_subject="a", new_subject="b", wardrobe_details="c",
        framing_motion_lock="Lock framing.", lighting_and_env="Match light.",
        preserve_letterbox=True))
    assert "letterbox" in prompt.lower()


def test_compiler_creative_template():
    prompt = compile_creative_edit(CreativeEditSpec(
        action="Replace", subject="the coat with a rain shell",
        environment="the rainy street", lighting="Match overcast daylight."))
    assert "@Video1" in prompt and "16:9" in prompt


def test_compiler_side_profile_preset():
    prompt = compile_side_profile_lock("the referenced subject", "The subject gazes forward calmly.")
    assert "90 degree side profile" in prompt
    assert lint_prompt(prompt, mode="video_edit").ok


def test_compiler_cli(capsys):
    rc = main(["compile", "--template", "surgical", "--window", "1.4s to 2.5s",
               "--old", "the green masked region", "--new", "a natural hand",
               "--physics", "Fingers grip the rim firmly.",
               "--lighting", "Match the window light of @Video1.",
               "--preserve", "Keep the table and background unchanged.",
               "--masked", "--json"])
    data = json.loads(capsys.readouterr().out)
    assert rc == 0 and data["lint"]["ok"]


# --- masker ---

def test_parse_hex_color():
    assert parse_hex_color("#00FF44") == (0, 255, 68)
    with pytest.raises(ValueError):
        parse_hex_color("#123")


def test_mask_box_and_ellipse():
    arr = np.zeros((90, 160, 3), dtype=np.uint8)
    assert compute_frame_mask(arr, (40, 20, 120, 70), mode="box")[45, 80]
    assert not compute_frame_mask(arr, (40, 20, 120, 70), mode="box")[5, 5]
    ell = compute_frame_mask(arr, (40, 20, 120, 70), mode="ellipse")
    assert ell[45, 80] and not ell[22, 42]


def test_mask_color_red_preset():
    arr = np.full((100, 160, 3), (20, 25, 35), dtype=np.uint8)
    arr[20:60, 50:110] = (170, 35, 40)
    m = compute_frame_mask(arr, (40, 10, 120, 70), mode="color_red", dilate_px=4)
    assert m[40, 80] and not m[5, 5]


def test_mask_generic_color_and_target_rgb():
    arr = np.full((100, 160, 3), (20, 25, 35), dtype=np.uint8)
    arr[20:60, 50:110] = (40, 180, 90)
    m = compute_frame_mask(arr, (40, 10, 120, 70), mode="color", dilate_px=2, target_rgb=(40, 180, 90))
    assert m[40, 80] and not m[5, 5]


def test_dilate_fallback_or_opencv():
    m = np.zeros((50, 50), dtype=bool)
    m[25, 25] = True
    d = _dilate_bool_mask(m, 3)
    assert d[25, 28] and d.sum() > 1


@pytest.mark.requires_ffmpeg
def test_masked_video_color_red(tmp_path):
    src = _make_synthetic_mp4(tmp_path / "src.mp4", frames=12, red_box=True)
    res = create_masked_video(src, tmp_path / "masked.mp4", tmp_path / "preview.jpg",
                              start_frame=2, end_frame=9, roi=(40, 10, 120, 70),
                              mode="color_red", dilate_px=4, work_dir=tmp_path / "work")
    assert res.total_frames == 12 and res.masked_frame_count == 6
    assert pathlib.Path(res.masked_video).exists() and pathlib.Path(res.preview_sheet).exists()


@pytest.mark.requires_ffmpeg
def test_masked_video_box_with_masklets(tmp_path):
    src = _make_synthetic_mp4(tmp_path / "src2.mp4", frames=8)
    res = create_masked_video(src, tmp_path / "m.mp4", tmp_path / "p.jpg",
                              start_frame=1, end_frame=4, roi=(40, 20, 120, 70),
                              mode="box", mask_dir=tmp_path / "masklets", work_dir=tmp_path / "w")
    assert res.masked_frame_count == 4
    assert len(list((tmp_path / "masklets").glob("*.png"))) == 4


# --- compositor ---

def test_compositor_alpha_and_temporal():
    alpha = build_feathered_roi_alpha(160, 90, (40, 20, 120, 70), feather_px=6)
    assert alpha.shape == (90, 160, 1) and alpha[45, 80, 0] > 0.95 and alpha[2, 2, 0] < 0.05
    assert temporal_weight(1, 3, 8, 2) == 0.0
    assert 0.0 < temporal_weight(3, 3, 8, 2) < 1.0
    assert temporal_weight(5, 3, 8, 2) == 1.0
    assert temporal_weight(9, 3, 8, 2) == 0.0


@pytest.mark.requires_ffmpeg
def test_compositor_video(tmp_path):
    base = _make_synthetic_mp4(tmp_path / "base.mp4", frames=12, color=(15, 25, 35))
    patch = _make_synthetic_mp4(tmp_path / "patch.mp4", frames=12, color=(200, 180, 40))
    res = composite_patch_onto_plate(base, patch, tmp_path / "comp.mp4", roi=(40, 20, 120, 70),
                                     start_frame=3, end_frame=8, feather_px=6, temporal_fade=2,
                                     work_dir=tmp_path / "cw")
    assert res.total_frames == 12 and res.composited_frames == 6
    assert probe_media(tmp_path / "comp.mp4").frames == 12


@pytest.mark.requires_ffmpeg
def test_compositor_frame_mismatch(tmp_path):
    base = _make_synthetic_mp4(tmp_path / "b2.mp4", frames=8)
    patch = _make_synthetic_mp4(tmp_path / "p2.mp4", frames=6)
    with pytest.raises(ValueError):
        composite_patch_onto_plate(base, patch, tmp_path / "x.mp4", roi=(0, 0, 80, 45),
                                   start_frame=0, end_frame=2, work_dir=tmp_path / "cw2")


# --- refcard ---

def test_refcard_crop_and_sample(tmp_path):
    p = tmp_path / "sheet.png"
    Image.new("RGB", (200, 100), (190, 34, 38)).save(p)
    crop = crop_borderless_macro(p, tmp_path / "crop.png", (0.1, 0.1, 0.6, 0.9), upscale=2.0, trim_px=2)
    with Image.open(crop) as _crop_im:
        assert _crop_im.size[0] == 192
    assert sample_region_rgb(p, (0.2, 0.2, 0.8, 0.8)) == (190, 34, 38)


def test_refcard_two_panel_is_169(tmp_path):
    p = tmp_path / "x.png"
    Image.new("RGB", (100, 100), (10, 20, 30)).save(p)
    card = build_two_panel_card(p, p, tmp_path / "two.png")
    with Image.open(card) as _card_im:
        assert _card_im.size == (1600, 900)


@pytest.mark.requires_ffmpeg
def test_refcard_strip_audio_and_cli(tmp_path, capsys):
    src = _make_synthetic_mp4(tmp_path / "s.mp4", frames=8)
    assert main(["refcard", "strip-audio", "--input", str(src), "--out", str(tmp_path / "sil.mp4"), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["ok"] and not probe_media(data["out"]).has_audio


# --- finish / RIFE discovery ---

@pytest.mark.requires_ffmpeg
def test_rife_status_shape():
    s = rife_status()
    assert "binary" in s and s["ffmpeg_minterpolate_fallback"] is True
    assert s["env_bin"] == "LEGENDS_SEEDANCE_RIFE_BIN"


def test_rife_env_discovery(tmp_path, monkeypatch):
    fake = tmp_path / "rife-ncnn-vulkan"
    fake.write_text("x", encoding="utf-8")
    monkeypatch.setenv("LEGENDS_SEEDANCE_RIFE_BIN", str(fake))
    assert find_rife_binary() == fake


def test_rife_missing_returns_none_or_path():
    result = find_rife_binary(pathlib.Path("no-such-rife-binary-xyz"))
    assert result is None or pathlib.Path(result).is_file()


@pytest.mark.requires_ffmpeg
def test_finish_ffmpeg_fallback_exact_frames(tmp_path, capsys):
    src = _make_synthetic_mp4(tmp_path / "raw.mp4", frames=12)
    out = tmp_path / "final.mp4"
    res = rife_retime_video(src, out, 18, work_dir=tmp_path / "fw", retime_backend="ffmpeg")
    assert res.frames == 18


@pytest.mark.requires_ffmpeg
def test_finish_same_frame_count(tmp_path):
    src = _make_synthetic_mp4(tmp_path / "raw2.mp4", frames=10)
    res = rife_retime_video(src, tmp_path / "f2.mp4", 10, work_dir=tmp_path / "fw2")
    assert res.frames == 10


def test_no_hidden_window_flags():
    # EDR hygiene: plain subprocess calls only, no hidden console window flags.
    banned = ("CREATE_NO" + "_WINDOW", "0x0800" + "0000", "creation" + "flags")
    for p in (ROOT / "src" / "legends_seedance").rglob("*.py"):
        text = p.read_text(encoding="utf-8")
        assert not any(b in text for b in banned), p.name


# --- CLI surface ---

def test_parser_has_all_commands():
    parser = build_parser()
    subs = next(a for a in parser._actions if a.dest == "cmd").choices
    for cmd in ("doctor", "probe", "lint", "compile", "mask", "refcard", "composite", "finish"):
        assert cmd in subs


@pytest.mark.requires_ffmpeg
def test_module_entry_doctor():
    proc = subprocess.run([sys.executable, "-m", "legends_seedance.cli", "doctor", "--json"],
                          capture_output=True, text=True)
    assert proc.returncode == 0
    assert json.loads(proc.stdout)["core_ready"] is True


# --- repo hygiene ---

def test_repo_hygiene_no_private_leaks_or_dashes():
    bs = chr(92)
    forbidden = ["Blue" + " Dot", "blue" + "-dot", "topview" + "-stage", "Legends" + " Chrome",
                 "legends" + "-chrome", "E:" + bs, "C:" + bs + "Users", chr(0x2014), chr(0x2013),
                 "M00" + "3", "EMPIRICAL" + "-RUN-LEDGER", "product" + "ions"]
    paths = list((ROOT / "src").rglob("*.py")) + list((ROOT / "docs").rglob("*.md")) + \
        [ROOT / "README.md", ROOT / "CHANGELOG.md", ROOT / "pyproject.toml"]
    offenders = []
    for p in paths:
        text = p.read_text(encoding="utf-8")
        for bad in forbidden:
            if bad in text:
                offenders.append(f"{p.name}:{bad}")
    assert offenders == []


def test_license_and_version():
    assert "Copyright (c) 2026 AVALON RESET LLC" in (ROOT / "LICENSE").read_text(encoding="utf-8")
    import legends_seedance
    assert legends_seedance.__version__ == "0.1.1"


# --- Carbon Pass 1 regression tests ---

@pytest.mark.requires_ffmpeg
def test_leading_dash_filename_probe_and_strip(tmp_path):
    src = _make_synthetic_mp4(tmp_path / "-dash.mp4", frames=12)
    assert probe_media(src).frames == 12
    out = strip_audio_copy(src, tmp_path / "dash-out.mp4")
    assert probe_media(out).frames == 12
    assert main(["probe", str(src)]) == 0


def test_url_and_concat_inputs_rejected(tmp_path):
    for bad in ("http://example.invalid/clip.mp4", "concat:clip.mp4|clip2.mp4", "https://example.invalid/x.png"):
        with pytest.raises(FileNotFoundError):
            _media_resolve_input_file(bad)
        with pytest.raises(FileNotFoundError):
            probe_media(bad)
    with pytest.raises(FileNotFoundError):
        strip_audio_copy("http://example.invalid/clip.mp4", tmp_path / "o.mp4")
    with pytest.raises(FileNotFoundError):
        crop_borderless_macro("http://example.invalid/x.png", tmp_path / "o.png", (0.0, 0.0, 0.5, 0.5))
    with pytest.raises(FileNotFoundError):
        create_masked_video("http://example.invalid/clip.mp4", tmp_path / "m.mp4", tmp_path / "p.jpg",
                            start_frame=0, end_frame=1, roi=(0, 0, 10, 10), mode="box")
    with pytest.raises(FileNotFoundError):
        composite_patch_onto_plate("http://example.invalid/a.mp4", "http://example.invalid/b.mp4",
                                   tmp_path / "c.mp4", roi=(0, 0, 10, 10), start_frame=0, end_frame=1)


@pytest.mark.requires_ffmpeg
def test_mask_dir_preserves_unrelated_user_files(tmp_path):
    src = _make_synthetic_mp4(tmp_path / "src.mp4", frames=8)
    mask_dir = tmp_path / "user-masks"
    mask_dir.mkdir()
    (mask_dir / "keep.txt").write_text("keep me", encoding="utf-8")
    Image.new("RGB", (8, 8), (1, 2, 3)).save(mask_dir / "notes.png")
    Image.new("L", (8, 8), 0).save(mask_dir / "00000099.png")
    create_masked_video(src, tmp_path / "m.mp4", tmp_path / "p.jpg",
                        start_frame=1, end_frame=3, roi=(40, 20, 120, 70),
                        mode="box", mask_dir=mask_dir, work_dir=tmp_path / "w")
    assert (mask_dir / "keep.txt").read_text(encoding="utf-8") == "keep me"
    assert (mask_dir / "notes.png").exists()
    assert not (mask_dir / "00000099.png").exists()
    assert (mask_dir / "00000002.png").exists()


@pytest.mark.requires_ffmpeg
def test_no_leaked_work_dirs_without_work_dir(tmp_path):
    src = _make_synthetic_mp4(tmp_path / "a.mp4", frames=8)
    other = _make_synthetic_mp4(tmp_path / "b.mp4", frames=8)
    create_masked_video(src, tmp_path / "m.mp4", tmp_path / "p.jpg",
                        start_frame=1, end_frame=3, roi=(40, 20, 120, 70), mode="box")
    assert not (tmp_path / "_mask_work").exists()
    composite_patch_onto_plate(src, other, tmp_path / "c.mp4", roi=(40, 20, 120, 70),
                               start_frame=1, end_frame=3, feather_px=4, temporal_fade=1)
    assert not (tmp_path / "_comp_work").exists()
    build_comparison_sheet(src, other, tmp_path / "qc.jpg", [0, 4])
    assert not (tmp_path / "_qc_tmp").exists()
    assert not list(tmp_path.glob(".legends_seedance_tmp_*"))


def test_compile_side_profile_readme_example(capsys):
    rc = main(["compile", "--template", "side-profile", "--new", "the subject",
               "--lighting", "Match the soft window light."])
    data = json.loads(capsys.readouterr().out)
    assert rc == 0 and data["lint"]["ok"]
    assert "Match the soft window light." in data["prompt"]
    assert "90 degree side profile" in data["prompt"]


def test_compile_forwards_model_and_max_chars(capsys):
    rc = main(["compile", "--template", "surgical", "--old", "the green masked region",
               "--new", "a natural hand", "--lighting", "Match the window light of @Video1.",
               "--physics", "Fingers grip the rim.", "--preserve", "Keep the table unchanged.",
               "--masked", "--model", "2.0", "--max-chars", "50"])
    data = json.loads(capsys.readouterr().out)
    assert data["lint"]["model"] == "2.0" and data["lint"]["max_chars"] == 50
    assert rc == 2


def test_compile_surgical_missing_old_clean_exit(capsys):
    assert main(["compile", "--template", "surgical", "--new", "a natural hand"]) == 2
    assert "--old" in capsys.readouterr().err


@pytest.mark.requires_ffmpeg
def test_input_output_same_path_rejected(tmp_path):
    src = _make_synthetic_mp4(tmp_path / "same.mp4", frames=8)
    before = src.stat().st_size
    with pytest.raises(ValueError, match="Input and output paths must differ"):
        strip_audio_copy(src, src)
    with pytest.raises(ValueError, match="Input and output paths must differ"):
        create_masked_video(src, src, tmp_path / "p.jpg", start_frame=0, end_frame=1,
                            roi=(0, 0, 10, 10), mode="box")
    with pytest.raises(ValueError, match="Input and output paths must differ"):
        composite_patch_onto_plate(src, src, src, roi=(0, 0, 10, 10), start_frame=0, end_frame=1)
    img = tmp_path / "img.png"
    Image.new("RGB", (40, 40), (9, 9, 9)).save(img)
    with pytest.raises(ValueError, match="Input and output paths must differ"):
        crop_borderless_macro(img, img, (0.0, 0.0, 0.5, 0.5))
    assert src.stat().st_size == before


def test_refcard_missing_args_clean_exit(tmp_path, capsys):
    assert main(["refcard", "crop", "--out", str(tmp_path / "x.png")]) == 2
    assert "error" in capsys.readouterr().err
    assert main(["refcard", "two-panel", "--left", "a.png", "--out", str(tmp_path / "x.png")]) == 2
    capsys.readouterr()
    assert main(["refcard", "strip-audio", "--out", str(tmp_path / "x.mp4")]) == 2
    capsys.readouterr()


def test_cli_called_process_error_clean_exit(tmp_path, capsys):
    bad = tmp_path / "not-video.mp4"
    bad.write_text("not a video", encoding="utf-8")
    assert main(["probe", str(bad)]) == 1
    err = capsys.readouterr().err
    assert "error" in err and "Traceback" not in err


@pytest.mark.requires_ffmpeg
def test_qc_frames_clamped_on_short_clip(tmp_path):
    left = _make_synthetic_mp4(tmp_path / "l.mp4", frames=12)
    right = _make_synthetic_mp4(tmp_path / "r.mp4", frames=12)
    sheet = build_comparison_sheet(left, right, tmp_path / "sheet.jpg", [0, 24, 48, 72])
    assert sheet.exists()
    with Image.open(sheet) as _sheet_im:
        assert _sheet_im.size == (1280, 1440)


def test_module_contract_shape():
    assert (ROOT / ".legends-module").read_text(encoding="utf-8").strip() == "legends-seedance"
    assert not (ROOT / "SKILL.md").exists()
    assert sorted(p.name for p in (ROOT / "skills").iterdir()) == ["cto-legends"]
    assert sorted(p.name for p in (ROOT / "skills" / "cto-legends").iterdir()) == ["SKILL.md"]
    pin = (ROOT / ".legends-router-pin").read_text(encoding="utf-8").strip()
    assert len(pin) == 40 and all(c in "0123456789abcdef" for c in pin)
    assert "Agent setup (via `cto-legends`)" in (ROOT / "README.md").read_text(encoding="utf-8")
    assert "## [0.1.1]" in (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")

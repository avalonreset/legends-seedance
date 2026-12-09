"""Hermetic release-readiness tests.

No ffmpeg, no ffprobe, no RIFE, no network, no keys: every external
binary is mocked and every socket entry point raises. Covers offline
doctor, mocked probe/strip-audio, CLI contract and routes pins, agent
recipe readiness, and the scripts/check_release.py gate itself.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import pathlib
import re
import shlex
import shutil
import socket
import subprocess
import sys

import pytest

import legends_seedance
from legends_seedance import media
from legends_seedance.cli import build_parser, main
from legends_seedance.doctor import run_doctor

ROOT = pathlib.Path(__file__).resolve().parents[1]
CONTRACT = ROOT / "docs" / "CLI-CONTRACT.json"
ROUTES = ROOT / "routes.json"
RECIPE = ROOT / "docs" / "AGENT-RECIPE.md"
CATALOG_INSTRUCTIONS = ("README.md", "docs/AGENT-RECIPE.md", "docs/SEEDANCE-MASTER-PLAYBOOK.md")
FAKE_BIN = "/opt/fake/bin"


# --------------------------------------------------------------- fixtures

@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def guard(*_a, **_k):
        raise AssertionError("network access attempted in hermetic suite")
    monkeypatch.setattr(socket, "socket", guard)
    monkeypatch.setattr(socket, "create_connection", guard)
    monkeypatch.setattr(socket, "getaddrinfo", guard)


@pytest.fixture
def binaries(monkeypatch):
    """Control which external binaries appear on PATH; RIFE env cleared."""
    for var in (media.RIFE_ENV_BIN, *media.RIFE_ENV_DIRS):
        monkeypatch.delenv(var, raising=False)
    present: set[str] = set()

    def fake_which(name, *_a, **_k):
        return f"{FAKE_BIN}/{name}" if name in present else None

    monkeypatch.setattr(shutil, "which", fake_which)
    return present


def _ffprobe_payload(frames=24, fps="24/1", width=160, height=90, audio=True):
    streams = [{"codec_type": "video", "codec_name": "h264", "width": width, "height": height,
                "r_frame_rate": fps, "nb_read_frames": str(frames)}]
    if audio:
        streams.append({"codec_type": "audio", "sample_rate": "48000", "duration": "1.0"})
    return json.dumps({"streams": streams, "format": {"duration": "1.0"}})


@pytest.fixture
def fake_ffprobe(monkeypatch, binaries):
    binaries.update({"ffmpeg", "ffprobe"})
    calls: list[list[str]] = []
    state = {"payload": _ffprobe_payload()}

    def fake_check_output(argv, *_a, **kwargs):
        assert kwargs.get("shell") in (None, False)
        calls.append([str(a) for a in argv])
        return state["payload"]

    monkeypatch.setattr(media.subprocess, "check_output", fake_check_output)
    return calls, state


def _clip(tmp_path, name="clip.mp4"):
    p = tmp_path / name
    p.write_bytes(b"not decoded: ffprobe is mocked")
    return p


# --------------------------------------------------------------- doctor

def test_doctor_offline_reports_missing_ffmpeg(binaries):
    d = run_doctor()
    assert d["mode"] == "offline" and d["network"] is False
    assert d["core_ready"] is False and d["ok"] is False
    assert d["ffmpeg"] == {"path": None, "ok": False}
    assert any("Install ffmpeg" in h for h in d["hints"])
    rc = d["ready_commands"]
    assert rc["lint"] is True and rc["compile"] is True
    assert rc["probe"] is False and rc["composite"] is False and rc["finish"] is False


def test_doctor_offline_ready_with_mocked_binaries(binaries):
    binaries.update({"ffmpeg", "ffprobe"})
    d = run_doctor()
    assert d["core_ready"] is True
    assert d["ffprobe"]["path"] == f"{FAKE_BIN}/ffprobe"
    assert d["rife"]["available"] is False and d["rife"]["ffmpeg_minterpolate_fallback"] is True
    assert d["ready_commands"]["finish"] is True


def test_doctor_rife_discovered_on_path(binaries):
    binaries.update({"ffmpeg", "ffprobe", "rife-ncnn-vulkan"})
    d = run_doctor()
    assert d["rife"]["available"] is True
    assert d["rife"]["binary"].replace("\\", "/").endswith("rife-ncnn-vulkan")


@pytest.mark.parametrize("ready", [False, True])
def test_doctor_cli_offline_flag_exit_codes(binaries, capsys, ready):
    if ready:
        binaries.update({"ffmpeg", "ffprobe"})
    rc = main(["doctor", "--offline", "--json"])
    data = json.loads(capsys.readouterr().out)
    assert rc == (0 if ready else 1)
    assert data["mode"] == "offline" and data["core_ready"] is ready


def test_doctor_text_mode_prints_hints(binaries, capsys):
    assert main(["doctor"]) == 1
    out = capsys.readouterr().out
    assert "core_ready: False" in out and "hint: Install ffmpeg" in out


# --------------------------------------------------------------- probe (ffprobe mocked)

def test_probe_mocked_short_clip_needs_stretch(tmp_path, fake_ffprobe):
    calls, _ = fake_ffprobe
    clip = _clip(tmp_path)
    pr = media.probe_media(clip, model="2.5")
    assert (pr.frames, pr.width, pr.height, pr.fps) == (24, 160, 90, 24.0)
    assert pr.has_audio and pr.audio_sample_rate == 48000
    assert pr.needs_pre_stretch and not pr.exceeds_max_duration
    assert "Pre-stretch 24f to 96f" in pr.recommended_prep
    assert pr.est_credits_480p < pr.est_credits_720p < pr.est_credits_1080p
    argv = calls[0]
    assert argv[0] == "ffprobe" and argv[-2] == "--" and argv[-1] == str(clip.resolve())


def test_probe_mocked_within_window(tmp_path, fake_ffprobe):
    _, state = fake_ffprobe
    state["payload"] = _ffprobe_payload(frames=120, audio=False)
    pr = media.probe_media(_clip(tmp_path), model="2.0")
    assert pr.duration_s == 5.0 and not pr.has_audio
    assert pr.max_seconds == 15.0 and pr.max_refs == 12
    assert pr.recommended_prep.startswith("Within Seedance 2.0")


def test_probe_mocked_exceeds_model_20(tmp_path, fake_ffprobe):
    _, state = fake_ffprobe
    state["payload"] = _ffprobe_payload(frames=480, fps="24000/1001")
    pr = media.probe_media(_clip(tmp_path), model="2.0")
    assert pr.exceeds_max_duration and "Exceeds Seedance 2.0" in pr.recommended_prep
    assert pr.max_seconds == 15.0 and pr.duration_s > 15.0


def test_probe_upload_cap_warning(tmp_path, fake_ffprobe, monkeypatch):
    monkeypatch.setattr(media, "MAX_VIDEO_UPLOAD_MB", -1.0)
    pr = media.probe_media(_clip(tmp_path))
    assert any("API upload cap" in w for w in pr.warnings)


def test_probe_cli_json_mocked(tmp_path, fake_ffprobe, capsys):
    assert main(["probe", str(_clip(tmp_path)), "--model", "2.5", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["model"] == "2.5" and data["frames"] == 24 and "aac_priming_risk" in data


def test_probe_without_ffprobe_is_clean_error(tmp_path, binaries, capsys):
    clip = _clip(tmp_path)
    with pytest.raises(RuntimeError, match="ffprobe not found"):
        media.probe_media(clip)
    assert main(["probe", str(clip)]) == 1
    err = capsys.readouterr().err
    assert "ffprobe not found" in err and "Traceback" not in err


# --------------------------------------------------------------- strip-audio (ffmpeg mocked)

def test_strip_audio_mocked_atomic_write(tmp_path, monkeypatch, binaries):
    calls: list[list[str]] = []

    def fake_run(argv, *_a, **kwargs):
        assert kwargs.get("shell") in (None, False)
        argv = [str(a) for a in argv]
        calls.append(argv)
        pathlib.Path(argv[-1]).write_bytes(b"silent copy")
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(media.subprocess, "run", fake_run)
    src = _clip(tmp_path, "-leading-dash.mp4")
    out = media.strip_audio_copy(src, tmp_path / "out" / "silent.mp4")
    assert out.read_bytes() == b"silent copy"
    argv = calls[0]
    assert argv[0] == "ffmpeg" and "-an" in argv and argv[argv.index("-c:v") + 1] == "copy"
    assert argv[argv.index("-i") + 1] == str(src.resolve())
    assert not list((tmp_path / "out").glob(".legends_seedance_tmp_*"))


def test_strip_audio_mocked_failure_leaves_no_partial(tmp_path, monkeypatch, binaries, capsys):
    def failing_run(argv, *_a, **_k):
        pathlib.Path(str(argv[-1])).write_bytes(b"partial")
        raise subprocess.CalledProcessError(1, argv)

    monkeypatch.setattr(media.subprocess, "run", failing_run)
    src = _clip(tmp_path)
    dst = tmp_path / "silent.mp4"
    with pytest.raises(subprocess.CalledProcessError):
        media.strip_audio_copy(src, dst)
    assert not dst.exists() and not list(tmp_path.glob(".legends_seedance_tmp_*"))
    assert main(["refcard", "strip-audio", "--input", str(src), "--out", str(dst)]) == 1
    assert "command failed" in capsys.readouterr().err


def test_rife_status_hermetic(binaries):
    s = media.rife_status()
    assert s["available"] is False and s["ffmpeg_minterpolate_fallback"] is False
    assert s["env_bin"] == "LEGENDS_SEEDANCE_RIFE_BIN" and "rife-ncnn-vulkan" in s["install_hint"]


# --------------------------------------------------------------- offline CLI surface

def test_lint_and_compile_run_fully_offline(binaries, capsys):
    good = ("Edit @Video1 from 1.4s to 2.5s. Replace the green masked region with a natural hand "
            "from @Image1. Fingers curl around the prop rim with soft window light matching "
            "@Video1. Keep the table, background, and camera motion from @Video1 unchanged.")
    assert main(["lint", "--text", good, "--mode", "surgical_edit", "--masked", "--json"]) == 0
    capsys.readouterr()
    rc = main(["compile", "--template", "surgical", "--old", "the green masked region",
               "--new", "a natural hand", "--lighting", "Match the window light of @Video1.",
               "--physics", "Fingers grip the rim.", "--preserve", "Keep the table unchanged.", "--masked"])
    data = json.loads(capsys.readouterr().out)
    assert rc == 0 and data["lint"]["ok"]


# --------------------------------------------------------------- contract and routes pins

def _parser_surface() -> dict[str, dict]:
    parser = build_parser()
    subs = next(a for a in parser._actions if a.dest == "cmd")
    out = {}
    for name, sp in subs.choices.items():
        flags, pos = [], []
        for a in sp._actions:
            if isinstance(a, argparse._HelpAction):
                continue
            if a.option_strings:
                flags.append(sorted(a.option_strings, key=len)[-1])
            else:
                pos.append(a.dest)
        out[name] = {"flags": sorted(flags), "positionals": pos}
    return out


def _json(path: pathlib.Path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_contract_pins_parser_surface():
    contract = _json(CONTRACT)
    surface = _parser_surface()
    assert contract["tool"] == "legends-seedance"
    assert set(contract["commands"]) == set(surface)
    for name, spec in contract["commands"].items():
        assert spec["flags"] == surface[name]["flags"], name
        assert spec["positionals"] == surface[name]["positionals"], name
        assert spec["network"] is False, name
    assert "--offline" in contract["commands"]["doctor"]["flags"]


def test_contract_entries_resolve():
    contract = _json(CONTRACT)
    assert "python -m legends_seedance" in contract["entries"]
    assert (ROOT / "src" / "legends_seedance" / "__main__.py").is_file()
    assert "legends-seedance -> legends_seedance.cli:main" in contract["entries"]
    assert 'legends-seedance = "legends_seedance.cli:main"' in (ROOT / "pyproject.toml").read_text(encoding="utf-8")


def test_routes_cover_every_command_offline_and_free():
    routes = _json(ROUTES)
    contract = _json(CONTRACT)
    assert routes["schema"] == "legends.routes/v1" and routes["module"] == "legends-seedance"
    assert routes["default_read_only"] is True and routes["network"] is False
    heads = {r["command"].split()[0] for r in routes["routes"]}
    assert heads == set(_parser_surface())
    assert any(r["command"] == "doctor --offline" for r in routes["routes"])
    for r in routes["routes"]:
        assert r["cost_usd"] == 0 and r["cost_tag"] == "$0", r["command"]
        assert r["network"] is False and r["auth"] == "none" and r["mode"] == "offline", r["command"]
        writes = contract["commands"][r["command"].split()[0]]["writes_local_files"]
        assert r["read_only"] is (not writes), r["command"]


def test_model_bounds_pinned_in_contract_and_routes():
    expected = {m: media.model_bounds(m) for m in ("2.0", "2.5")}
    assert _json(CONTRACT)["model_bounds"] == expected
    assert _json(ROUTES)["upstream_pins"]["seedance_model_bounds"] == expected
    assert expected["2.0"]["max_seconds"] == 15.0 and expected["2.5"]["max_seconds"] == 30.0


def test_version_parity_everywhere():
    v = legends_seedance.__version__
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert re.search(rf'(?m)^version = "{re.escape(v)}"$', pyproject)
    assert _json(CONTRACT)["version"] == v and _json(ROUTES)["version"] == v
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert re.findall(r"(?m)^## \[(\d+\.\d+\.\d+)\]", changelog)[0] == v
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert f"__version__ == '{v}'" in ci


# --------------------------------------------------------------- agent recipe readiness

def test_catalog_instruction_files_exist():
    for rel in CATALOG_INSTRUCTIONS:
        assert (ROOT / rel).is_file(), rel


def test_recipe_starts_with_offline_doctor_and_handoff():
    text = RECIPE.read_text(encoding="utf-8")
    assert "cto-legends handoff legends-seedance" in text
    first_step = text.split("## Pre-spend workflow", 1)[1].strip().splitlines()[0]
    assert "legends-seedance doctor" in first_step and "exit 0" in first_step


def test_recipe_command_spans_parse_against_cli():
    parser = build_parser()
    surface = _parser_surface()
    spans = re.findall(r"`(legends-seedance [^`]+)`", RECIPE.read_text(encoding="utf-8"))
    assert spans, "recipe should show runnable commands"
    for span in spans:
        argv = shlex.split(span)[1:]
        assert argv[0] in surface, span
        if argv[0] in ("doctor", "probe"):
            parser.parse_args(argv)


def test_docs_only_mention_real_subcommands():
    surface = set(_parser_surface())
    skip = {"is", "and", "for", "on", "via", "the", "kit", "skill", "module", "a", "to", "in"}
    for rel in CATALOG_INSTRUCTIONS:
        text = (ROOT / rel).read_text(encoding="utf-8")
        for lineno, line in enumerate(text.splitlines(), 1):
            for word in re.findall(r"legends-seedance\s+([a-z][\w-]*)", line):
                assert word in surface or word in skip, f"{rel}:{lineno}: {word}"


# --------------------------------------------------------------- release gate

def _load_gate():
    spec = importlib.util.spec_from_file_location("seedance_check_release", ROOT / "scripts" / "check_release.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # dataclasses resolve annotations via sys.modules
    spec.loader.exec_module(mod)
    return mod


def test_check_release_clean_tree_has_zero_fail():
    proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "check_release.py"), "--root", str(ROOT),
                           "--format", "json"], capture_output=True, text=True, encoding="utf-8")
    report = json.loads(proc.stdout)
    fails = [f for f in report["findings"] if f["level"] == "FAIL"]
    assert proc.returncode == 0 and report["fail"] == 0, fails
    assert report["module"] == "legends-seedance"


def test_check_release_gate_is_stdlib_only():
    tree = (ROOT / "scripts" / "check_release.py").read_text(encoding="utf-8")
    stdlib = set(getattr(sys, "stdlib_module_names", ())) | {"__future__"}
    if not stdlib - {"__future__"}:
        pytest.skip("stdlib_module_names needs Python 3.10+")
    imports = re.findall(r"(?m)^(?:import|from) ([\w]+)", tree)
    assert imports and all(name in stdlib for name in imports), imports


def _copy_tree(dst: pathlib.Path) -> pathlib.Path:
    ignore = shutil.ignore_patterns(".git", "__pycache__", ".pytest_cache", "*.egg-info", "build", "dist")
    shutil.copytree(ROOT, dst, ignore=ignore)
    return dst


def test_check_release_catches_planted_faults(tmp_path):
    gate_mod = _load_gate()
    root = _copy_tree(tmp_path / "candidate")
    (root / ".env").write_text("PLACEHOLDER=1\n", encoding="utf-8")
    (root / "docs" / "CRLF.md").write_bytes(b"line one\r\nline two\r\n")
    pkg = root / "src" / "legends_seedance"
    (pkg / "leaky.py").write_text(
        "import os\nimport urllib.request\n\nKEY = os.environ.get('SEEDANCE_API_KEY')\n",
        encoding="utf-8")
    routes = json.loads((root / "routes.json").read_text(encoding="utf-8"))
    routes["version"] = "9.9.9"
    routes["routes"] = [r for r in routes["routes"] if r["command"] != "finish"]
    (root / "routes.json").write_text(json.dumps(routes), encoding="utf-8")
    contract = json.loads((root / "docs" / "CLI-CONTRACT.json").read_text(encoding="utf-8"))
    contract["commands"].pop("mask")
    (root / "docs" / "CLI-CONTRACT.json").write_text(json.dumps(contract), encoding="utf-8")
    recipe = root / "docs" / "AGENT-RECIPE.md"
    recipe.write_text(recipe.read_text(encoding="utf-8") + "\nRun `legends-seedance generate` then see [x](missing.md).\n",
                      encoding="utf-8")
    gate = gate_mod.run_all(root)
    codes = gate.codes()
    for expected in ("SECRET_ENV_FILE", "CRLF_LINE_ENDING", "NETWORK_IMPORT", "KEY_ENV_READ",
                     "VERSION_SKEW", "ROUTES_DRIFT", "CONTRACT_DRIFT", "RECIPE_UNKNOWN_COMMAND",
                     "LINK_BROKEN"):
        assert expected in codes, (expected, sorted(codes))
    assert gate_mod.main(["--root", str(root), "--format", "json"]) == 1


def test_check_release_catches_house_fingerprints_and_shell(tmp_path):
    gate_mod = _load_gate()
    root = _copy_tree(tmp_path / "candidate")
    house = "topview" + "-stage"
    (root / "docs" / "NOTES.md").write_text(f"Run the {house} helper.\n", encoding="utf-8")
    (root / "src" / "legends_seedance" / "shelly.py").write_text(
        "import subprocess\n\nsubprocess.run('ls', shell=True)\n", encoding="utf-8")
    codes = gate_mod.run_all(root).codes()
    assert "FP_HOUSE_WORKFLOW" in codes and "SHELL_TRUE" in codes


def test_check_release_strict_turns_warnings_into_failure(tmp_path):
    gate_mod = _load_gate()
    root = _copy_tree(tmp_path / "candidate")
    gate = gate_mod.run_all(root)
    assert gate.fail_count() == 0
    if gate.warn_count():
        assert gate_mod.main(["--root", str(root), "--strict"]) == 1
    assert gate_mod.main(["--root", str(root)]) == 0


def test_every_ffmpeg_dependent_test_is_marked():
    """Tests that build clips via ffmpeg must carry requires_ffmpeg so an ffmpeg-less box skips them."""
    import ast
    from pathlib import Path

    suite = Path(__file__).with_name("test_legends_seedance.py")
    tree = ast.parse(suite.read_text(encoding="utf-8"))
    unmarked = []
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or not node.name.startswith("test"):
            continue
        marked = any("requires_ffmpeg" in ast.unparse(d) for d in node.decorator_list)
        if "_make_synthetic_mp4" in ast.unparse(node) and not marked:
            unmarked.append(node.name)
    assert unmarked == [], f"add @pytest.mark.requires_ffmpeg to: {unmarked}"

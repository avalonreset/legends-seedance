#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Independent offline release gate for the legends-seedance candidate.

Stdlib only, Python 3.10+, never touches the network. Scans the working
tree for private fingerprints, secret files, network or key usage in the
runtime package, manifest and version skew, CLI contract drift, agent
recipe readiness, broken relative links and release artwork. Site-specific
literals can live in a private fingerprints file (never published); this
script embeds only generic structural patterns.

Exit 0: no FAIL findings. Exit 1: at least one FAIL (or WARN with
--strict). Exit 2: usage error.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import ipaddress
import json
import re
import struct
import sys
from dataclasses import dataclass
from pathlib import Path

TOOL_VERSION = "0.1.0"
MODULE = "legends-seedance"
PACKAGE = "legends_seedance"
FAIL = "FAIL"
WARN = "WARN"
MAX_PER_CODE_PATH = 10

SKIP_DIRS = {
    ".git", "__pycache__", ".venv", "venv", "node_modules", "build", "dist",
    ".tox", ".pytest_cache", ".mypy_cache", "egg-info",
}
SKIP_SUFFIXES = {
    ".pyc", ".pyo", ".png", ".webp", ".jpg", ".jpeg", ".gif", ".ico", ".mp4",
    ".mov", ".wav", ".zip", ".tar", ".gz", ".whl", ".exe", ".dll", ".so",
    ".dylib", ".woff", ".woff2", ".ttf", ".otf",
}
# Vendored byte-for-byte from the central router; content scans skip it.
VENDOR_PREFIX = "skills/cto-legends/"
# Files the cto-legends catalog lists as discovery instructions.
CATALOG_INSTRUCTIONS = ("README.md", "docs/AGENT-RECIPE.md", "docs/SEEDANCE-MASTER-PLAYBOOK.md")


@dataclass
class Finding:
    level: str
    group: str
    code: str
    message: str
    path: str = ""

    def as_dict(self) -> dict:
        return {"level": self.level, "group": self.group, "code": self.code,
                "message": self.message, "path": self.path}


class Gate:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.findings: list[Finding] = []
        self._counts: dict[tuple[str, str], int] = {}

    def add(self, level: str, group: str, code: str, message: str,
            path: Path | None = None) -> None:
        rel = ""
        if path is not None:
            try:
                rel = path.relative_to(self.root).as_posix()
            except ValueError:
                rel = path.as_posix()
        key = (code, rel)
        seen = self._counts.get(key, 0)
        if seen >= MAX_PER_CODE_PATH:
            return
        self._counts[key] = seen + 1
        if seen == MAX_PER_CODE_PATH - 1:
            message += " [further matches in this file suppressed]"
        self.findings.append(Finding(level, group, code, message, rel))

    def fail_count(self) -> int:
        return sum(1 for f in self.findings if f.level == FAIL)

    def warn_count(self) -> int:
        return sum(1 for f in self.findings if f.level == WARN)

    def codes(self) -> set[str]:
        return {f.code for f in self.findings}


def _is_skipped(path: Path, root: Path) -> bool:
    try:
        rel = path.relative_to(root)
    except ValueError:
        return True
    return any(part in SKIP_DIRS or part.endswith(".egg-info") for part in rel.parts)


def iter_tree_files(root: Path):
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        if _is_skipped(path, root):
            continue
        yield path


def iter_text_files(root: Path):
    for path in iter_tree_files(root):
        if path.suffix.lower() in SKIP_SUFFIXES:
            continue
        try:
            with open(path, "rb") as handle:
                if b"\x00" in handle.read(8192):
                    continue
        except OSError:
            continue
        yield path


def read_text_quiet(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="strict")
    except (OSError, UnicodeError):
        return None


def _load_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None


def _rel(gate: Gate, path: Path) -> str:
    return path.relative_to(gate.root).as_posix()


# ---------------------------------------------------------------- hygiene

def check_line_endings(gate: Gate) -> None:
    for path in iter_text_files(gate.root):
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        if b"\r" in raw:
            gate.add(FAIL, "hygiene", "CRLF_LINE_ENDING",
                     "text file contains CR/CRLF bytes; normalize to pure LF", path)


DRIVE_RE = re.compile(r"(?:^|[^A-Za-z0-9_/:])([A-Za-z]:[\\/])")
_HOME_USER = r"[^/\s]+"
USERS_RE = re.compile(
    r"C:[\\/]Users[\\/]" r"|/Users/" + _HOME_USER + r"/" r"|/home/" + _HOME_USER + r"/"
)
EMAIL_RE = re.compile(r"[\w.%+-]+@(?:gmail|googlemail)\.com\b")
IP_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
TSNET_RE = re.compile(r"\.ts\.net\b")
PRIVATE_ENV_RE = re.compile(r"\.empire[/\\]secrets|empire\.env\b|fleet\.env\b")
PRIVKEY_RE = re.compile(r"BEGIN (?:[A-Z0-9 ]* )?PRIVATE KEY")
KEY_ASSIGN_RE = re.compile(
    r"(?i)\b(?:api[_-]?key|secret|token|password)\b\s*[:=]\s*[\"']([^\"'\s]{12,})[\"']")
SECRET_PATTERNS = (
    re.compile(r"(?i)sk_live_[a-z0-9]{12,}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bxox[abpr]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{32,}"),
)
EDR_PATTERNS = (
    re.compile("CREATE_NO" + "_WINDOW"),
    re.compile("0x0800" + "0000"),
    re.compile(r"(?i)-WindowStyle\s+Hidden"),
    re.compile(r"(?i)-ExecutionPolicy\s+Bypass"),
    re.compile(r"(?i)ctypes\.windll"),
    re.compile(r"(?i)CryptUnprotectData"),
    re.compile(r"(?i)GetAsyncKeyState"),
)
# Private house-workflow fingerprints that must never reach the public kit.
# Built from fragments so this file itself does not match.
HOUSE_PATTERNS = (
    re.compile("Blue" + r"\s?" + "Dot", re.IGNORECASE),
    re.compile("blue" + "-dot"),
    re.compile("topview" + "-stage"),
    re.compile("Legends" + " Chrome"),
    re.compile("legends" + "-chrome"),
    re.compile("EMPIRICAL" + "-RUN-LEDGER"),
)
IP_ALLOW = [
    ipaddress.ip_network("192.0.2.0/24"),
    ipaddress.ip_network("198.51.100.0/24"),
    ipaddress.ip_network("203.0.113.0/24"),
    ipaddress.ip_network("0.0.0.0/32"),
    ipaddress.ip_network("127.0.0.1/32"),
]
PLACEHOLDER_PREFIXES = ("<", "...", "***", "xxx", "your", "paste", "change", "example", "$")


def _ip_flagged(token: str) -> bool:
    try:
        addr = ipaddress.ip_address(token)
    except ValueError:
        return False
    if any(addr in net for net in IP_ALLOW):
        return False
    return not addr.is_global


def _declared_emails(root: Path) -> set[str]:
    out: set[str] = set()
    text = read_text_quiet(root / "pyproject.toml") or ""
    out.update(re.findall(r"email\s*=\s*[\"']([^\"']+@[^\"']+)[\"']", text))
    return out


def check_fingerprints(gate: Gate) -> None:
    allowed_emails = _declared_emails(gate.root)
    for path in iter_text_files(gate.root):
        rel = _rel(gate, path)
        if rel.startswith(VENDOR_PREFIX):
            continue
        text = read_text_quiet(path)
        if text is None:
            continue
        self_file = path.name == "check_release.py"
        for lineno, line in enumerate(text.splitlines(), 1):
            where = f"{rel}:{lineno}"
            if DRIVE_RE.search(line):
                gate.add(FAIL, "fp", "FP_DRIVE_PATH",
                         f"drive-absolute path; use portable locations ({where})", path)
            if USERS_RE.search(line):
                gate.add(FAIL, "fp", "FP_USER_PROFILE", f"absolute user-profile path ({where})", path)
            for found in EMAIL_RE.findall(line):
                if found not in allowed_emails:
                    gate.add(FAIL, "fp", "FP_EMAIL", f"personal email address ({where})", path)
            for token in IP_RE.findall(line):
                if _ip_flagged(token):
                    gate.add(FAIL, "fp", "FP_PRIVATE_IP", f"non-public IP {token} ({where})", path)
            if TSNET_RE.search(line):
                gate.add(FAIL, "fp", "FP_TAILNET", f"tailnet DNS reference ({where})", path)
            if PRIVATE_ENV_RE.search(line):
                gate.add(FAIL, "fp", "FP_PRIVATE_ENV", f"private secret-store reference ({where})", path)
            if PRIVKEY_RE.search(line):
                gate.add(FAIL, "secret", "FP_PRIVKEY", f"private key block ({where})", path)
            for value in KEY_ASSIGN_RE.findall(line):
                if not value.lower().startswith(PLACEHOLDER_PREFIXES):
                    gate.add(FAIL, "secret", "FP_KEY_VALUE", f"credential literal ({where})", path)
            if not self_file:
                for pat in SECRET_PATTERNS:
                    if pat.search(line):
                        gate.add(FAIL, "secret", "FP_TOKEN_SHAPE",
                                 f"token-shaped literal {pat.pattern} ({where})", path)
                for pat in EDR_PATTERNS:
                    if pat.search(line):
                        gate.add(FAIL, "edr", "EDR_RESIDUE",
                                 f"forbidden EDR pattern {pat.pattern} ({where})", path)
                for pat in HOUSE_PATTERNS:
                    if pat.search(line):
                        gate.add(FAIL, "fp", "FP_HOUSE_WORKFLOW",
                                 f"private house workflow reference ({where})", path)
            if path.suffix.lower() == ".md" and ("—" in line or "–" in line):
                gate.add(FAIL, "copy", "DASH_FORBIDDEN", f"em/en-dash in copy ({where})", path)
            if path.suffix.lower() == ".md" and "\\`" in line:
                gate.add(FAIL, "copy", "BACKTICK_ESCAPE", f"escaped backtick in markdown ({where})", path)


def check_private_fingerprints(gate: Gate, patterns_path: Path) -> None:
    try:
        raw = patterns_path.read_text(encoding="utf-8")
    except OSError as exc:
        print(f"error: cannot read fingerprints file: {exc}", file=sys.stderr)
        raise SystemExit(2)
    patterns: list[tuple[re.Pattern, str]] = []
    for lineno, line in enumerate(raw.splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        regex, _, desc = stripped.partition("::")
        try:
            patterns.append((re.compile(regex.strip()), desc.strip() or regex.strip()))
        except re.error as exc:
            print(f"error: bad regex line {lineno}: {exc}", file=sys.stderr)
            raise SystemExit(2)
    for path in iter_text_files(gate.root):
        rel = _rel(gate, path)
        if rel.startswith(VENDOR_PREFIX):
            continue
        text = read_text_quiet(path) or ""
        for lineno, line in enumerate(text.splitlines(), 1):
            for regex, desc in patterns:
                if regex.search(line):
                    gate.add(FAIL, "priv", "PRIV_SITE_MATCH",
                             f"private fingerprint ({desc}) at {rel}:{lineno}", path)


SECRET_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".bat", ".cmd", ".vbs", ".ahk", ".ps1", ".psm1")


def check_secret_files(gate: Gate) -> None:
    for path in iter_tree_files(gate.root):
        name = path.name
        if name == ".env" or (name.startswith(".env.") and name != ".env.example"):
            gate.add(FAIL, "secret", "SECRET_ENV_FILE", "real env file must not be committed", path)
        elif name.lower().endswith(SECRET_SUFFIXES):
            gate.add(FAIL, "secret", "SECRET_KEY_FILE",
                     "key material or non-portable script must not be committed", path)


def check_gitignore(gate: Gate) -> None:
    path = gate.root / ".gitignore"
    text = read_text_quiet(path)
    if text is None:
        gate.add(FAIL, "secret", "GITIGNORE_MISSING", ".gitignore is required", path)
        return
    active = [ln.strip() for ln in text.splitlines()
              if ln.strip() and not ln.strip().startswith(("#", "!"))]
    for token in (".env", ".pem", ".key"):
        if not any(token in ln for ln in active):
            gate.add(FAIL, "secret", "GITIGNORE_GAP", f".gitignore does not cover {token}", path)


# ---------------------------------------------------------------- python

def _package_files(root: Path) -> list[Path]:
    pkg = root / "src" / PACKAGE
    if not pkg.is_dir():
        return []
    return [p for p in sorted(pkg.rglob("*.py")) if not p.is_symlink() and not _is_skipped(p, root)]


def check_py310_grammar(gate: Gate) -> None:
    for path in iter_tree_files(gate.root):
        if path.suffix != ".py":
            continue
        text = read_text_quiet(path)
        if text is None:
            continue
        try:
            ast.parse(text, filename=path.name, feature_version=(3, 10))
        except SyntaxError as exc:
            gate.add(FAIL, "py", "PY310_GRAMMAR",
                     f"not Python 3.10 grammar (line {exc.lineno}: {exc.msg})", path)


NETWORK_MODULES = {
    "socket", "urllib", "http", "requests", "httpx", "aiohttp", "ftplib", "smtplib",
    "websocket", "websockets", "urllib3", "boto3", "fal_client", "replicate",
}
KEY_NAME_RE = re.compile(r"(?i)(KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL)")


def _env_name(node: ast.Call) -> str | None:
    func = node.func
    is_get = (isinstance(func, ast.Attribute) and func.attr in ("get", "getenv")
              and ((isinstance(func.value, ast.Attribute) and func.value.attr == "environ")
                   or (isinstance(func.value, ast.Name) and func.value.id == "os")))
    if is_get and node.args and isinstance(node.args[0], ast.Constant):
        return str(node.args[0].value)
    return None


def check_runtime_offline(gate: Gate) -> None:
    """Runtime package: no network imports, no key env reads, no shell."""
    for path in _package_files(gate.root):
        text = read_text_quiet(path)
        if text is None:
            continue
        try:
            tree = ast.parse(text, filename=path.name)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.split(".")[0] in NETWORK_MODULES:
                        gate.add(FAIL, "offline", "NETWORK_IMPORT",
                                 f"import {alias.name} (line {node.lineno})", path)
            elif isinstance(node, ast.ImportFrom) and not node.level:
                if (node.module or "").split(".")[0] in NETWORK_MODULES:
                    gate.add(FAIL, "offline", "NETWORK_IMPORT",
                             f"from {node.module} import (line {node.lineno})", path)
            elif isinstance(node, ast.Subscript):
                val = node.value
                if (isinstance(val, ast.Attribute) and val.attr == "environ"
                        and isinstance(node.slice, ast.Constant)
                        and KEY_NAME_RE.search(str(node.slice.value))):
                    gate.add(FAIL, "offline", "KEY_ENV_READ",
                             f"reads credential env var (line {node.lineno})", path)
            elif isinstance(node, ast.Call):
                name = _env_name(node)
                if name and KEY_NAME_RE.search(name):
                    gate.add(FAIL, "offline", "KEY_ENV_READ",
                             f"reads credential env var {name} (line {node.lineno})", path)
                for kw in node.keywords:
                    if (kw.arg == "shell" and isinstance(kw.value, ast.Constant)
                            and kw.value.value is True):
                        gate.add(FAIL, "py", "SHELL_TRUE", f"shell=True (line {node.lineno})", path)
                func = node.func
                if (isinstance(func, ast.Attribute) and func.attr in ("system", "popen")
                        and isinstance(func.value, ast.Name) and func.value.id == "os"):
                    gate.add(FAIL, "py", "OS_SYSTEM", f"os.{func.attr} (line {node.lineno})", path)


# ---------------------------------------------------------------- manifest

def _project_section(text: str, section: str) -> str:
    out: list[str] = []
    inside = False
    for line in text.splitlines():
        header = re.match(r"^\s*\[([^\]]+)\]\s*$", line)
        if header:
            inside = header.group(1).strip() == section
            continue
        if inside:
            out.append(line)
    return "\n".join(out)


def _cli_subcommands(root: Path) -> set[str]:
    text = read_text_quiet(root / "src" / PACKAGE / "cli.py") or ""
    return set(re.findall(r"add_parser\(\s*[\"']([\w-]+)[\"']", text))


def check_manifest(gate: Gate) -> None:
    root = gate.root
    pyproject = root / "pyproject.toml"
    text = read_text_quiet(pyproject)
    if text is None:
        gate.add(FAIL, "manifest", "NO_PYPROJECT", "pyproject.toml is required", pyproject)
        return
    project = _project_section(text, "project")
    req = re.search(r"requires-python\s*=\s*[\"']([^\"']+)[\"']", project)
    if not req or not re.search(r">=\s*3\.(1\d|[2-9]\d)", req.group(1)):
        gate.add(FAIL, "manifest", "REQ_PYTHON_FLOOR", "requires-python >=3.10 floor is required", pyproject)
    if not re.search(r"(?m)^\s*license", project):
        gate.add(FAIL, "manifest", "LICENSE_MISSING", "project.license declaration is required", pyproject)

    versions: dict[str, str] = {}
    ver = re.search(r"(?m)^version\s*=\s*[\"']([^\"']+)[\"']", project)
    if ver:
        versions["pyproject"] = ver.group(1)
    init = root / "src" / PACKAGE / "__init__.py"
    init_src = read_text_quiet(init)
    if init_src is None:
        gate.add(FAIL, "manifest", "PKG_MISSING", f"src/{PACKAGE}/__init__.py is required", init)
    else:
        m = re.search(r"__version__\s*=\s*[\"']([^\"']+)[\"']", init_src)
        if m:
            versions["package"] = m.group(1)
    contract_path = root / "docs" / "CLI-CONTRACT.json"
    contract = _load_json(contract_path)
    if isinstance(contract, dict) and contract.get("version"):
        versions["contract"] = str(contract["version"])
    routes_path = root / "routes.json"
    routes = _load_json(routes_path)
    if isinstance(routes, dict) and routes.get("version"):
        versions["routes"] = str(routes["version"])
    changelog = read_text_quiet(root / "CHANGELOG.md") or ""
    released = re.findall(r"(?m)^## \[(\d+\.\d+\.\d+[^\]]*)\]", changelog)
    if released:
        versions["changelog"] = released[0]
    for wf in sorted((root / ".github" / "workflows").glob("*.y*ml")):
        pin = re.search(r"__version__ == '([^']+)'", read_text_quiet(wf) or "")
        if pin:
            versions[f"ci:{wf.name}"] = pin.group(1)
    if len(set(versions.values())) > 1:
        detail = ", ".join(f"{k}={v}" for k, v in sorted(versions.items()))
        gate.add(FAIL, "manifest", "VERSION_SKEW", f"version mismatch: {detail}", pyproject)

    scripts = _project_section(text, "project.scripts")
    for name, target in re.findall(r"(?m)^\s*([\w-]+)\s*=\s*[\"']([\w.]+:\w+)[\"']", scripts):
        mod, _, func = target.partition(":")
        mod_path = root / "src" / Path(*mod.split("."))
        src = read_text_quiet(mod_path.with_suffix(".py")) or ""
        if not re.search(rf"(?m)^def {re.escape(func)}\(", src):
            gate.add(FAIL, "manifest", "ENTRY_UNRESOLVED", f"console entry {name} -> {target}", pyproject)
    if not (root / "src" / PACKAGE / "__main__.py").is_file():
        gate.add(FAIL, "manifest", "MODULE_ENTRY_MISSING",
                 f"python -m {PACKAGE} needs __main__.py (catalog run.kind=module)", init)

    for name in ("README.md", "LICENSE", "CHANGELOG.md", ".legends-module", ".legends-router-pin",
                 "routes.json", "docs/CLI-CONTRACT.json", "docs/AGENT-RECIPE.md",
                 "skills/cto-legends/SKILL.md"):
        if not (root / name).is_file():
            gate.add(FAIL, "manifest", "RESOURCE_FILE_MISSING", f"{name} is required", root / name)
    module_id = (read_text_quiet(root / ".legends-module") or "").strip()
    if module_id and module_id != MODULE:
        gate.add(FAIL, "manifest", "MODULE_ID", f".legends-module is {module_id!r}", root / ".legends-module")
    pin = (read_text_quiet(root / ".legends-router-pin") or "").strip()
    if pin and not re.fullmatch(r"[0-9a-f]{40}", pin):
        gate.add(FAIL, "manifest", "ROUTER_PIN_SHAPE", "router pin must be a 40-hex commit",
                 root / ".legends-router-pin")
    for name in ("NOTICE", "PRIVACY.md", "THIRD_PARTY_NOTICES.md", "SECURITY.md", "MANIFEST.in",
                 "docs/router-provenance.json"):
        if not (root / name).is_file():
            gate.add(WARN, "manifest", "PEER_FILE_MISSING",
                     f"{name} is present on peer modules (legends-hetzner) but not here", root / name)
    skills = root / "skills"
    if skills.is_dir():
        for candidate in sorted(skills.glob("*/SKILL.md")):
            if candidate.parent.name != "cto-legends":
                gate.add(FAIL, "manifest", "SKILL_NON_CANONICAL",
                         "only the central cto-legends skill may register", candidate)
    if (root / "SKILL.md").exists():
        gate.add(FAIL, "manifest", "SKILL_NON_CANONICAL", "root SKILL.md must not ship", root / "SKILL.md")
    workflows = list((root / ".github" / "workflows").glob("*.y*ml"))
    if not workflows:
        gate.add(FAIL, "manifest", "WORKFLOW_MISSING", ".github/workflows needs a workflow",
                 root / ".github" / "workflows")
    for folder in ("docs", "assets"):
        for path in sorted((root / folder).rglob("*.json")) if (root / folder).is_dir() else []:
            if _load_json(path) is None:
                gate.add(FAIL, "manifest", "JSON_INVALID", "invalid JSON payload", path)
    if routes_path.is_file() and routes is None:
        gate.add(FAIL, "manifest", "JSON_INVALID", "invalid JSON payload", routes_path)
    check_contract(gate, contract, routes)


def check_contract(gate: Gate, contract, routes) -> None:
    root = gate.root
    cli_cmds = _cli_subcommands(root)
    if not cli_cmds:
        gate.add(FAIL, "contract", "CLI_UNPARSED", "no subcommands found in cli.py",
                 root / "src" / PACKAGE / "cli.py")
        return
    if isinstance(contract, dict):
        cmds = set((contract.get("commands") or {}).keys())
        if cmds != cli_cmds:
            gate.add(FAIL, "contract", "CONTRACT_DRIFT",
                     f"contract commands {sorted(cmds)} != cli {sorted(cli_cmds)}",
                     root / "docs" / "CLI-CONTRACT.json")
        for name, spec in (contract.get("commands") or {}).items():
            if isinstance(spec, dict) and spec.get("network") is not False:
                gate.add(FAIL, "contract", "CONTRACT_NETWORK",
                         f"command {name} must declare network: false", root / "docs" / "CLI-CONTRACT.json")
    if isinstance(routes, dict):
        if routes.get("schema") != "legends.routes/v1" or routes.get("module") != MODULE:
            gate.add(FAIL, "contract", "ROUTES_SCHEMA", "routes.json schema/module mismatch", root / "routes.json")
        route_list = routes.get("routes") or []
        heads = {str(r.get("command", "")).split()[0] for r in route_list if isinstance(r, dict)}
        if heads != cli_cmds:
            gate.add(FAIL, "contract", "ROUTES_DRIFT",
                     f"routes {sorted(heads)} != cli {sorted(cli_cmds)}", root / "routes.json")
        for r in route_list:
            if not isinstance(r, dict):
                continue
            if r.get("cost_usd") != 0 or r.get("network") is not False or r.get("auth") != "none":
                gate.add(FAIL, "contract", "ROUTE_NOT_OFFLINE",
                         f"route {r.get('command')} must be $0, network false, auth none", root / "routes.json")


# ---------------------------------------------------------------- recipe

CMD_MENTION_RE = re.compile(r"legends-seedance\s+([a-z][\w-]*)")
NON_COMMAND_WORDS = {"is", "and", "for", "on", "via", "the", "kit", "skill", "module", "a", "to", "in"}


def check_recipe(gate: Gate) -> None:
    root = gate.root
    for name in CATALOG_INSTRUCTIONS:
        if not (root / name).is_file():
            gate.add(FAIL, "recipe", "CATALOG_INSTRUCTION_MISSING",
                     f"catalog lists {name} as an instruction file", root / name)
    recipe = read_text_quiet(root / "docs" / "AGENT-RECIPE.md") or ""
    if recipe:
        if "legends-seedance doctor" not in recipe:
            gate.add(FAIL, "recipe", "RECIPE_NO_DOCTOR", "recipe must start from a doctor readiness check",
                     root / "docs" / "AGENT-RECIPE.md")
        if "cto-legends handoff legends-seedance" not in recipe:
            gate.add(WARN, "recipe", "RECIPE_NO_HANDOFF", "recipe should name its cto-legends handoff",
                     root / "docs" / "AGENT-RECIPE.md")
    cli_cmds = _cli_subcommands(root)
    for name in CATALOG_INSTRUCTIONS:
        text = read_text_quiet(root / name) or ""
        for lineno, line in enumerate(text.splitlines(), 1):
            for word in CMD_MENTION_RE.findall(line):
                if word in NON_COMMAND_WORDS or not cli_cmds:
                    continue
                if word not in cli_cmds:
                    gate.add(FAIL, "recipe", "RECIPE_UNKNOWN_COMMAND",
                             f"docs mention unknown subcommand {word!r} ({name}:{lineno})", root / name)


# ---------------------------------------------------------------- links

LINK_RE = re.compile(r"\]\(([^)]*)\)")


def check_links(gate: Gate) -> None:
    for path in iter_text_files(gate.root):
        if path.suffix.lower() != ".md" or _rel(gate, path).startswith(VENDOR_PREFIX):
            continue
        text = read_text_quiet(path) or ""
        for match in LINK_RE.finditer(text):
            target = match.group(1).strip().strip("<>").split(" ")[0]
            if not target or target.startswith("#") or "://" in target or target.startswith("mailto:"):
                continue
            target = target.partition("#")[0].strip()
            if not target:
                continue
            if target.startswith("/"):
                gate.add(WARN, "link", "LINK_ABSOLUTE", f"site-rooted link {target}", path)
            elif not (path.parent / target).exists():
                gate.add(FAIL, "link", "LINK_BROKEN", f"relative link target missing: {target}", path)


# ---------------------------------------------------------------- assets

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
PNG_METADATA_CHUNKS = {"tEXt", "iTXt", "zTXt", "eXIf"}
WEBP_METADATA_CHUNKS = {b"EXIF", b"XMP "}
ASSET_SPECS = {
    "assets/banner.png": (4096, 1024, None),
    "assets/preview.png": (1024, 256, None),
    "assets/social-preview.png": (1280, 640, 1_000_000),
}


def _png_dims(path: Path) -> tuple[int, int] | None:
    try:
        data = path.read_bytes()[:32]
    except OSError:
        return None
    if len(data) < 24 or not data.startswith(PNG_MAGIC):
        return None
    return struct.unpack(">II", data[16:24])


def _image_metadata_issues(path: Path) -> list[str]:
    try:
        raw = path.read_bytes()
    except OSError:
        return []
    issues: list[str] = []
    if path.suffix.lower() == ".png" and raw.startswith(PNG_MAGIC):
        offset = 8
        while offset + 8 <= len(raw):
            length = struct.unpack(">I", raw[offset:offset + 4])[0]
            chunk = raw[offset + 4:offset + 8].decode("latin1", errors="ignore")
            if chunk in PNG_METADATA_CHUNKS:
                issues.append(f"PNG metadata chunk {chunk}")
            if chunk == "IEND":
                break
            offset += 12 + length
    elif path.suffix.lower() == ".webp" and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        offset = 12
        while offset + 8 <= len(raw):
            tag = raw[offset:offset + 4]
            length = struct.unpack("<I", raw[offset + 4:offset + 8])[0]
            if tag in WEBP_METADATA_CHUNKS:
                issues.append(f"WebP metadata chunk {tag!r}")
                break
            offset += 8 + length + (length % 2)
    return issues


def check_assets(gate: Gate) -> None:
    for name, (width, height, max_bytes) in ASSET_SPECS.items():
        path = gate.root / name
        if not path.is_file():
            gate.add(FAIL, "asset", "ASSET_MISSING", "required release artwork is missing", path)
            continue
        dims = _png_dims(path)
        if dims is None:
            gate.add(WARN, "asset", "ASSET_UNPARSED", "cannot parse PNG header", path)
        elif dims != (width, height):
            gate.add(FAIL, "asset", "ASSET_DIMS", f"expected {width}x{height}, found {dims[0]}x{dims[1]}", path)
        if max_bytes is not None and path.stat().st_size > max_bytes:
            gate.add(FAIL, "asset", "ASSET_SIZE", f"exceeds {max_bytes} bytes", path)
    manifest = gate.root / "assets" / "manifest.json"
    if manifest.is_file():
        data = _load_json(manifest)
        entries = data.get("files") if isinstance(data, dict) else None
        if not isinstance(entries, list):
            gate.add(FAIL, "asset", "ASSET_MANIFEST_INVALID", "assets/manifest.json missing files list", manifest)
        else:
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                target = gate.root / "assets" / str(entry.get("name", ""))
                try:
                    raw = target.read_bytes()
                except OSError:
                    gate.add(FAIL, "asset", "ASSET_MISSING", f"manifest asset missing: {entry.get('name')}", target)
                    continue
                if "bytes" in entry and len(raw) != entry.get("bytes"):
                    gate.add(FAIL, "asset", "ASSET_MANIFEST_BYTES", f"byte mismatch: {entry.get('name')}", target)
                if "sha256" in entry and hashlib.sha256(raw).hexdigest() != entry.get("sha256"):
                    gate.add(FAIL, "asset", "ASSET_MANIFEST_HASH", f"hash mismatch: {entry.get('name')}", target)
    for path in iter_tree_files(gate.root):
        if path.suffix.lower() in {".png", ".webp"}:
            for issue in _image_metadata_issues(path):
                gate.add(FAIL, "asset", "ASSET_METADATA", issue, path)


# ---------------------------------------------------------------- main

def run_all(root: Path, fingerprints: Path | None = None) -> Gate:
    gate = Gate(root)
    check_line_endings(gate)
    check_fingerprints(gate)
    if fingerprints is not None:
        check_private_fingerprints(gate, fingerprints)
    check_secret_files(gate)
    check_gitignore(gate)
    check_py310_grammar(gate)
    check_runtime_offline(gate)
    check_manifest(gate)
    check_recipe(gate)
    check_links(gate)
    check_assets(gate)
    return gate


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=f"Offline release gate for {MODULE}.")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument("--fingerprints", type=Path, default=None,
                        help="private site-pattern file (never published)")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    parser.add_argument("--strict", action="store_true", help="warnings also fail")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    if not root.is_dir():
        print(f"error: root is not a directory: {root}", file=sys.stderr)
        return 2
    gate = run_all(root, args.fingerprints)
    fails, warns = gate.fail_count(), gate.warn_count()
    if args.format == "json":
        print(json.dumps({"tool": "check_release", "tool_version": TOOL_VERSION, "module": MODULE,
                          "fail": fails, "warn": warns,
                          "findings": [f.as_dict() for f in gate.findings]}, indent=2, sort_keys=True))
    else:
        for item in sorted(gate.findings, key=lambda f: (f.level != FAIL, f.code, f.path, f.message)):
            where = f" [{item.path}]" if item.path else ""
            print(f"{item.level} {item.group}/{item.code}: {item.message}{where}")
        print(f"check_release: {fails} FAIL, {warns} WARN (excluded content scans: {VENDOR_PREFIX})")
    if fails or (warns and args.strict):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

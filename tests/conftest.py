"""Shared markers for the legends-seedance suite.

Tests marked ``@pytest.mark.requires_ffmpeg`` drive real ffmpeg/ffprobe on
synthetic clips (integration tier). Everything else is hermetic: no
binaries, no network, no keys. CI installs ffmpeg so both tiers run
there; a box without ffmpeg still gets a green hermetic tier.
Set LEGENDS_SEEDANCE_REQUIRE_FFMPEG=1 to turn those skips into failures.
"""

from __future__ import annotations

import os
import shutil

import pytest


def _has_ffmpeg() -> bool:
    return bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def pytest_configure(config):
    config.addinivalue_line("markers", "requires_ffmpeg: needs real ffmpeg and ffprobe on PATH")


def pytest_collection_modifyitems(config, items):
    if _has_ffmpeg():
        return
    if os.environ.get("LEGENDS_SEEDANCE_REQUIRE_FFMPEG") == "1":
        raise pytest.UsageError("LEGENDS_SEEDANCE_REQUIRE_FFMPEG=1 but ffmpeg/ffprobe are not on PATH")
    skip = pytest.mark.skip(reason="ffmpeg/ffprobe not on PATH (integration tier)")
    for item in items:
        if "requires_ffmpeg" in item.keywords:
            item.add_marker(skip)

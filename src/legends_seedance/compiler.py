"""Structured prompt compiler for Seedance 2.0 and 2.5 edits.

Produces tight, high-signal 55-110 word prompts that put action verbs,
inline reference tags, and second-level timestamps up front, with a
concise preservation and constraints tail. Framing, aspect, and style
are caller parameters; nothing about a specific production is baked in.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass
class SurgicalEditSpec:
    target_window: str  # e.g. "1.4s to 2.5s"
    old_element: str    # e.g. "the bright neon-green masked region on the prop"
    new_element: str    # e.g. "a natural hand with slim fingers in matching skin tone"
    contact_physics: str
    lighting_match: str
    preserve_tail: str
    video_tag: str = "@Video1"
    image_tag: str = "@Image1"
    constraints: Optional[str] = None


@dataclass
class CharacterSwapSpec:
    old_subject: str
    new_subject: str
    wardrobe_details: str
    framing_motion_lock: str
    lighting_and_env: str
    silent_lips_lock: bool = False
    preserve_letterbox: bool = False
    video_tag: str = "@Video1"
    image_tag: str = "@Image1"
    constraints: Optional[str] = None


@dataclass
class CreativeEditSpec:
    action: str
    subject: str
    environment: str
    camera: str = ""
    lighting: str = ""
    style: str = ""
    aspect: str = "16:9"
    video_tag: str = "@Video1"
    image_tag: str = "@Image1"
    constraints: Optional[str] = None


def compile_surgical_edit(spec: SurgicalEditSpec) -> str:
    """Compile a verb-first, timestamp-scoped surgical edit prompt."""
    lines = [
        f"Edit {spec.video_tag} from {spec.target_window}. Completely remove {spec.old_element} and replace it with {spec.new_element} from {spec.image_tag}.",
        f"{spec.contact_physics} {spec.lighting_match}".strip(),
        f"{spec.preserve_tail} {spec.image_tag} defines only the replacement appearance.".strip(),
    ]
    if spec.constraints:
        lines.append(f"Constraints: {spec.constraints}")
    return "\n\n".join(x for x in lines if x).strip()


def compile_character_swap(spec: CharacterSwapSpec) -> str:
    """Compile a concise character replacement prompt."""
    lines = [
        f"Edit {spec.video_tag}. Replace {spec.old_subject} with {spec.new_subject} from {spec.image_tag}, wearing {spec.wardrobe_details}.",
        f"{spec.framing_motion_lock} {spec.lighting_and_env}".strip(),
    ]
    if spec.silent_lips_lock:
        lines.append("Keep lips softly closed and completely still throughout the entire shot.")
    preserve = "all other scene elements, camera motion, and lighting"
    if spec.preserve_letterbox:
        preserve += ", including any existing letterbox bars"
    tail = f"Keep {preserve} from {spec.video_tag} unchanged. {spec.image_tag} defines appearance and wardrobe only."
    if spec.constraints:
        tail += f" Constraints: {spec.constraints}"
    lines.append(tail)
    return "\n\n".join(x for x in lines if x).strip()


def compile_creative_edit(spec: CreativeEditSpec) -> str:
    """Compile a general creative edit or generation prompt."""
    parts = [f"Edit {spec.video_tag}. {spec.action} {spec.subject} from {spec.image_tag}. "
             f"Setting: {spec.environment}. Aspect {spec.aspect}."]
    extras = " ".join(x for x in (spec.camera, spec.lighting, spec.style) if x).strip()
    if extras:
        parts.append(extras)
    if spec.constraints:
        parts.append(f"Constraints: {spec.constraints}")
    return "\n\n".join(parts).strip()


def compile_side_profile_lock(subject: str, action: str, *, lighting: str = "",
                              video_tag: str = "@Video1",
                              image_tag: str = "@Image1") -> str:
    """Anti-frontal-pull preset: locks a true 90 degree side profile.

    Pair with a two-panel 16:9 reference card (frontal continuity panel
    on the left, clean side profile on the right). Reference cards must
    stay 16:9 and borderless so the model does not drop or crop them.
    """
    lighting_part = f"{lighting} " if lighting else ""
    return (
        f"Edit {video_tag}. Replace the subject with {subject} from {image_tag}, "
        f"locked at an exact 90 degree side profile, one ear visible, nose pointing "
        f"fully to frame edge, no three-quarter turn toward camera. {action} "
        f"{lighting_part}"
        f"Hold the strict side profile through the whole shot. "
        f"Keep camera position, framing, lighting, and background from {video_tag} unchanged. "
        f"{image_tag} defines appearance only."
    )

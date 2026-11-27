"""Seedance 2.0 / 2.5 prompt linter and anti-pass-through validator.

Combines official Video Edit and Omni Reference specs with empirically
observed practitioner findings. Recognizes @Image1, [Image1], and
{{Image1}} style tags used across hosts.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable, Literal

TaskMode = Literal["video_edit", "surgical_edit", "reference", "extend"]

MAX_RECOMMENDED_PROMPT_CHARS = 2000
MODEL_REF_CAPS = {
    "2.0": {"Image": 9, "Video": 3, "Audio": 3, "total": 12},
    "2.5": {"Image": 30, "Video": 10, "Audio": 10, "total": 50},
}
OPTIMAL_MIN_WORDS = 35
OPTIMAL_MAX_WORDS = 115
HARD_WARN_WORDS = 160

# Known Seedance token traps proven empirically or in practitioner audits.
TOKEN_TRAPS: list[tuple[re.Pattern[str], str, str, str]] = [
    (
        re.compile(r"\bballet\b", re.IGNORECASE),
        "error",
        "TRAP_BALLET_BOW",
        "Token 'ballet' triggers unwanted decorative toe bows on flat shoes. Use 'plain smooth matte-black leather flat slip-on shoe with flat ribbed criss-cross straps'.",
    ),
    (
        re.compile(r"\bbow(?:s)?\b", re.IGNORECASE),
        "warning",
        "TRAP_NEGATED_BOW",
        "Mentioning 'bow' (even negated as 'no bow') activates bow tokens in diffusion cross-attention. Describe the smooth undecorated toe vamp positively instead.",
    ),
    (
        re.compile(r"\bleggings?\b", re.IGNORECASE),
        "warning",
        "TRAP_LEGGINGS_ANKLE_CUT",
        "Token 'leggings' biases Seedance toward ankle-length pants with bare exposed feet. Use 'continuous solid opaque matte-black footed stockings covering legs, ankles, insteps, and feet seamlessly into the shoes'.",
    ),
    (
        re.compile(r"\bnegative\s*:", re.IGNORECASE),
        "error",
        "TRAP_SD_NEGATIVE_SYNTAX",
        "Seedance 2.0/2.5 has no native negative prompt field. 'negative:' syntax confuses sequential attention and can increase unwanted artifacts. Use positive descriptions plus a short trailing 'Constraints:' line.",
    ),
    (
        re.compile(r"\b(?:hyper[- ]?realistic|masterpiece|8k|award[- ]?winning|photorealistic\s+4k)\b", re.IGNORECASE),
        "info",
        "TRAP_BUZZWORD_SLOP",
        "Generic quality buzzwords dilute Seedance attention weight. Replace with concrete lens, lighting direction, and surface texture cues.",
    ),
]

SILENT_SPEECH_TRAPS = re.compile(
    r"\b(?:speak(?:s|ing)?|speech|talk(?:s|ing)?|dialog(?:ue)?|articulate|words?|mouth\s+opening|lip[- ]?sync)\b",
    re.IGNORECASE,
)

EDIT_VERBS = re.compile(
    r"\b(?:edit|replace|remove|delete|swap|substitute|change|insert|add|inpaint|cover|redraw)\b",
    re.IGNORECASE,
)

TIMESTAMP_PATTERN = re.compile(
    r"(?:\b\d+(?:\.\d+)?\s*(?:s|sec|seconds?)\s*(?:to|-|\u2013|\u2014)\s*\d+(?:\.\d+)?\s*(?:s|sec|seconds?)\b|\b0?:\d{2}\s*(?:to|-|\u2013|\u2014)\s*0?:\d{2}\b)",
    re.IGNORECASE,
)

INLINE_TAG_PATTERN = re.compile(
    r"(?:@(Image|Video|Audio)(\d+)|\{\{(Image|Video|Audio)(\d+)\}\}|\[(Image|Video|Audio)(\d+)\])"
)
PRESERVE_OPENER_PATTERN = re.compile(
    r"^\s*(?:edit\s+(?:@?Video\d+|\{\{Video\d+\}\}|\[Video\d+\])[^.\n]*\.\s*)?(?:preserve|keep|maintain)\s+(?:every|all|the\s+exact)",
    re.IGNORECASE,
)
REF_VIDEO_PHRASE = re.compile(r"\breference\s+video\b", re.IGNORECASE)


@dataclass
class LintIssue:
    severity: Literal["error", "warning", "info"]
    code: str
    message: str


@dataclass
class LintReport:
    ok: bool
    score: int
    mode: TaskMode
    word_count: int
    char_count: int
    has_inline_video_ref: bool
    has_inline_image_ref: bool
    has_timestamp_scope: bool
    model: str = "2.5"
    max_chars: int = MAX_RECOMMENDED_PROMPT_CHARS
    issues: list[LintIssue] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "score": self.score,
            "mode": self.mode,
            "model": self.model,
            "max_chars": self.max_chars,
            "word_count": self.word_count,
            "char_count": self.char_count,
            "has_inline_video_ref": self.has_inline_video_ref,
            "has_inline_image_ref": self.has_inline_image_ref,
            "has_timestamp_scope": self.has_timestamp_scope,
            "issues": [
                {"severity": i.severity, "code": i.code, "message": i.message}
                for i in self.issues
            ],
        }


def lint_prompt(
    prompt: str,
    *,
    mode: TaskMode = "video_edit",
    silent_clip: bool = False,
    expect_masked_region: bool = False,
    banned_words: Iterable[str] = (),
    max_chars: int = MAX_RECOMMENDED_PROMPT_CHARS,
    model: str = "2.5",
) -> LintReport:
    """Audit a Seedance 2.0/2.5 prompt against official + empirical rules."""
    text = prompt.strip()
    words = re.findall(r"\S+", text)
    word_count = len(words)
    char_count = len(text)
    issues: list[LintIssue] = []

    if not text:
        return LintReport(
            ok=False,
            score=0,
            mode=mode,
            word_count=0,
            char_count=0,
            has_inline_video_ref=False,
            has_inline_image_ref=False,
            has_timestamp_scope=False,
            model=str(model), max_chars=int(max_chars),
            issues=[LintIssue("error", "EMPTY_PROMPT", "Prompt is empty.")],
        )

    if char_count > max_chars:
        issues.append(
            LintIssue(
                "error",
                "OVER_CHAR_CAP",
                f"Prompt is {char_count} chars (configured max is {max_chars}). Trim tightly or raise --max-chars for API hosts.",
            )
        )

    # 2. Word-budget attention decay check
    if word_count > HARD_WARN_WORDS:
        issues.append(
            LintIssue(
                "warning",
                "ATTENTION_DECAY_LONG",
                f"Prompt is {word_count} words (optimal Seedance 2.5 edit budget is {OPTIMAL_MIN_WORDS}-{OPTIMAL_MAX_WORDS} words). Prompts >{HARD_WARN_WORDS} words lose cross-attention on mid/late instructions.",
            )
        )
    elif word_count > OPTIMAL_MAX_WORDS:
        issues.append(
            LintIssue(
                "info",
                "PROMPT_SLIGHTLY_LONG",
                f"Prompt is {word_count} words; consider tightening toward {OPTIMAL_MIN_WORDS}-{OPTIMAL_MAX_WORDS} words for sharper edit adherence.",
            )
        )

    # 3. Inline vs bottom-dumped reference binding check
    # Strip any trailing "References: ..." line to verify real inline mentions exist inside sentences!
    body_without_footer = re.sub(r"\n*\s*References\s*:.*$", "", text, flags=re.IGNORECASE | re.DOTALL).strip()
    tagged = []
    for groups in INLINE_TAG_PATTERN.findall(body_without_footer):
        kind = next(g for g in (groups[0], groups[2], groups[4]) if g)
        num = next(g for g in (groups[1], groups[3], groups[5]) if g)
        tagged.append((kind, int(num)))
    inline_tags = [k for k, _ in tagged]
    has_inline_video = "Video" in inline_tags
    has_inline_image = "Image" in inline_tags
    caps = MODEL_REF_CAPS.get(str(model), MODEL_REF_CAPS["2.5"])
    for kind in ("Image", "Video", "Audio"):
        seen = {n for k, n in tagged if k == kind}
        if seen and max(seen) > caps[kind]:
            issues.append(LintIssue("error", "REF_CAP_EXCEEDED",
                f"Seedance {model} allows at most {caps[kind]} {kind.lower()} references; found tag index {max(seen)}."))
    total_refs = len({(k, n) for k, n in tagged})
    if total_refs > caps["total"]:
        issues.append(LintIssue("error", "REF_CAP_EXCEEDED",
            f"Seedance {model} allows at most {caps['total']} total references; found {total_refs}."))

    if mode in ("video_edit", "surgical_edit"):
        if not has_inline_video:
            issues.append(
                LintIssue(
                    "error",
                    "MISSING_INLINE_VIDEO_TAG",
                    "Use inline '@Video1' (or '{{Video1}}') directly next to the edit verb inside the prompt body, not plain 'Video1' or only in a trailing References footer.",
                )
            )
        if not has_inline_image:
            issues.append(
                LintIssue(
                    "warning",
                    "MISSING_INLINE_IMAGE_TAG",
                    "No inline '@Image1' (or '{{Image1}}') binding found in prompt body. Bind replacement assets inline next to the replacement target.",
                )
            )
        if re.search(r"(?:^|\n)\s*References\s*:", text, re.IGNORECASE):
            issues.append(
                LintIssue(
                    "warning",
                    "FOOTER_CHIP_DUMP",
                    "Trailing 'References:' footer detected. Prefer inline chip binding inside sentences so cross-attention links each asset to its exact action verb.",
                )
            )
        if REF_VIDEO_PHRASE.search(text):
            issues.append(
                LintIssue(
                    "error",
                    "REFERENCE_VIDEO_PHRASE_IN_EDIT",
                    "Never call the base clip 'reference video' in Video Edit mode; ByteDance specs treat that phrase as Reference-to-Video generation instead of timeline-locked editing.",
                )
            )

    # 4. Action-verb-first vs Preserve-first anti-pass-through check
    first_160 = body_without_footer[:160]
    if mode in ("video_edit", "surgical_edit"):
        if not EDIT_VERBS.search(first_160):
            issues.append(
                LintIssue(
                    "error",
                    "MISSING_LEAD_EDIT_VERB",
                    "First sentence lacks an explicit edit verb (Edit/Replace/Remove/Swap). Seedance 2.5 triggers editing via action verbs.",
                )
            )
        if PRESERVE_OPENER_PATTERN.search(body_without_footer):
            issues.append(
                LintIssue(
                    "warning",
                    "PRESERVE_FIRST_PASS_THROUGH_RISK",
                    "Leading with 'Preserve/Keep everything unchanged...' biases Video Edit toward identity pass-through. Lead with the timestamped replacement first and put the concise preservation clause last.",
                )
            )

    # 5. Timestamp scoping for surgical edits
    has_timestamp = bool(TIMESTAMP_PATTERN.search(body_without_footer))
    if mode == "surgical_edit" and not has_timestamp:
        issues.append(
            LintIssue(
                "error",
                "MISSING_TIMESTAMP_SCOPE",
                "Surgical local edits MUST include second-level timestamp scoping (e.g. 'From 1.4s to 2.5s, replace...') so temporal attention focuses on the active frames instead of diluting to pass-through.",
            )
        )

    # 6. Masked region check
    if expect_masked_region:
        if not re.search(r"\b(?:green|magenta|cyan|masked|mask|highlight|inpaint)\b", body_without_footer, re.IGNORECASE):
            issues.append(
                LintIssue(
                    "error",
                    "MASK_NOT_REFERENCED",
                    "Masked video input selected, but prompt never instructs Seedance to remove/replace the masked color region.",
                )
            )

    # 7. Silent clip speech-token guard
    if silent_clip:
        m = SILENT_SPEECH_TRAPS.search(body_without_footer)
        if m:
            issues.append(
                LintIssue(
                    "error",
                    "SILENT_CLIP_SPEECH_TOKEN",
                    f"Silent clip prompt contains speech token '{m.group(0)}'. Even negated ('does not speak'), speech tokens trigger hallucinated mouth movement. Use positive phrasing: 'lips softly closed and completely still'.",
                )
            )

    # 8. Built-in known token traps
    for pat, sev, code, msg in TOKEN_TRAPS:
        if pat.search(body_without_footer):
            issues.append(LintIssue(sev, code, msg))

    # 9. Custom project banned words
    for bw in banned_words:
        bw_clean = bw.strip()
        if bw_clean and re.search(rf"\b{re.escape(bw_clean)}\b", body_without_footer, re.IGNORECASE):
            issues.append(
                LintIssue(
                    "error",
                    "CUSTOM_BANNED_TOKEN",
                    f"Prompt contains project-banned token '{bw_clean}'.",
                )
            )

    # Score calculation
    score = 100
    for issue in issues:
        if issue.severity == "error":
            score -= 22
        elif issue.severity == "warning":
            score -= 10
        else:
            score -= 3
    score = max(0, score)
    ok = not any(i.severity == "error" for i in issues)

    return LintReport(
        ok=ok,
        score=score,
        mode=mode,
        word_count=word_count,
        char_count=char_count,
        has_inline_video_ref=has_inline_video,
        has_inline_image_ref=has_inline_image,
        has_timestamp_scope=has_timestamp,
        model=str(model), max_chars=int(max_chars),
        issues=issues,
    )

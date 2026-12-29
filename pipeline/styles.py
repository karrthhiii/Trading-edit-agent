"""One-tap video style presets (pacing, captions, color grade, disclaimer, music, B-roll mood)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

MUSIC_EXTS = {".mp3", ".wav"}

STYLE_NAMES = ("lesson", "motivational", "emotional", "update", "conversation")

STYLES: dict[str, dict[str, Any]] = {
    "lesson": {
        "name": "lesson",
        "description": "Clean educational trading breakdown with top-zone disclaimer.",
        "silence": {
            "noise_db": -32.0,
            "min_silence": 0.35,
            "pad": 0.08,
        },
        "captions": {
            "uppercase": False,
            "max_words_per_line": 4,
            "highlight_color": "&H0000E5FF&",  # crisp cyan/yellow accent
            "font_size": 58,
        },
        "video_grade": "",
        "show_disclaimer": True,
        "music_dir": "assets/music/lesson",
        "broll_mood_suffix": "minimal clean chart",
    },
    "motivational": {
        "name": "motivational",
        "description": "Punchy pacing, bold uppercase captions, vibrant contrast grade.",
        "silence": {
            "noise_db": -30.0,
            "min_silence": 0.28,
            "pad": 0.06,
        },
        "captions": {
            "uppercase": True,
            "max_words_per_line": 3,
            "highlight_color": "&H0000D7FF&",  # energetic gold
            "font_size": 66,
        },
        "video_grade": "eq=contrast=1.06:saturation=1.12",
        "show_disclaimer": False,
        "music_dir": "assets/music/motivational",
        "broll_mood_suffix": "cinematic focus ambition",
    },
    "emotional": {
        "name": "emotional",
        "description": "Serious, reality-check, reflective tone with muted vignette grade.",
        "silence": {
            "noise_db": -35.0,
            "min_silence": 0.80,
            "pad": 0.16,
        },
        "captions": {
            "uppercase": False,
            "max_words_per_line": 4,
            "highlight_color": "&H00E0E0E0&",  # subtle soft silver
            "font_size": 56,
        },
        "video_grade": "eq=contrast=1.05:saturation=0.78,vignette=PI/5",
        "show_disclaimer": False,
        "music_dir": "assets/music/emotional",
        "broll_mood_suffix": "moody dark reflective",
    },
    "update": {
        "name": "update",
        "description": "Tight, clean commentary pacing for quick market or news updates.",
        "silence": {
            "noise_db": -32.0,
            "min_silence": 0.32,
            "pad": 0.07,
        },
        "captions": {
            "uppercase": True,
            "max_words_per_line": 4,
            "highlight_color": "&H00FFCC00&",  # bright cool cyan
            "font_size": 60,
        },
        "video_grade": "",
        "show_disclaimer": False,
        "music_dir": "assets/music/update",
        "broll_mood_suffix": "modern news studio",
    },
    "conversation": {
        "name": "conversation",
        "description": "Natural gentle pacing suited for podcasts and long-form dialogue.",
        "silence": {
            "noise_db": -36.0,
            "min_silence": 1.20,
            "pad": 0.20,
        },
        "captions": {
            "uppercase": False,
            "max_words_per_line": 5,
            "highlight_color": "&H0000E5FF&",
            "font_size": 54,
        },
        "video_grade": "",
        "show_disclaimer": False,
        "music_dir": "assets/music/conversation",
        "broll_mood_suffix": "warm studio conversation",
    },
}


def get_style(style_name: str | None = None) -> dict[str, Any]:
    """Return a copy of the requested style preset (defaults to 'lesson')."""
    key = (style_name or "lesson").strip().lower()
    if key not in STYLES:
        raise ValueError(f"Unknown style '{key}'. Expected one of {list(STYLE_NAMES)}")
    base = STYLES[key]
    return {
        **base,
        "silence": dict(base["silence"]),
        "captions": dict(base["captions"]),
    }


def apply_broll_mood(query: str, style_name: str | None = None) -> str:
    """Append the style's B-roll mood keyword suffix to a search query."""
    clean = (query or "").strip()
    suffix = str(get_style(style_name).get("broll_mood_suffix") or "").strip()
    if not clean:
        return suffix
    if not suffix or suffix.lower() in clean.lower():
        return clean
    return f"{clean} {suffix}"


def find_music_track(style_name: str | None = None, root_dir: str | Path = ".") -> Path | None:
    """Return the first MP3/WAV file in assets/music/<style>/, or None if empty."""
    style = get_style(style_name)
    music_dir = Path(root_dir) / style["music_dir"]
    if not music_dir.is_dir():
        return None
    candidates = sorted(
        p for p in music_dir.iterdir()
        if p.is_file() and p.suffix.lower() in MUSIC_EXTS and p.stat().st_size > 0
    )
    return candidates[0] if candidates else None

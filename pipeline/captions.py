"""Auto-captions engine (faster-whisper small CPU int8 + Tamil/English/Tanglish mobile-safe ASS & SRT)."""

from __future__ import annotations

import importlib.metadata
import inspect
import json
import os
import re
import shutil
import subprocess
import wave
from pathlib import Path
from typing import Any

DEFAULT_GLOSSARY_PATH = "config/trading_glossary.txt"
DEFAULT_MODEL_SIZE = "small"

CAPTION_LANGUAGES = ("tanglish", "english", "tamil")
DEFAULT_CAPTION_LANGUAGE = "tanglish"

FONT_LATIN = "DejaVu Sans"
FONT_INTER = "Inter"
FONT_TAMIL = "Noto Sans Tamil"
BUNDLED_FONTS_DIR = "assets/fonts"
INTER_VARIABLE_FILE = "InterVariable.ttf"

CHUNK_WINDOW_SECONDS = 4.0
CHUNK_OVERLAP_SECONDS = 0.5
CHUNK_STEP_SECONDS = 3.5
CHUNK_KEEP_OFFSET_SECONDS = 0.25
CHUNK_DEDUP_EPS_SECONDS = 0.05
STUCK_WORD_WARN_SECONDS = 3.0

VOICE_DENOISE_FILTER = (
    "highpass=f=115:p=2,lowpass=f=10000,"
    "afftdn=nr=14:nf=-36:tn=1,"
    "equalizer=f=300:t=q:w=1.0:g=-2.5,"
    "equalizer=f=3000:t=q:w=1.2:g=2,"
    "highshelf=f=7500:g=1,"
    "deesser=i=0.3"
)

# Strict mobile-safe 9:16 margins (pixels on 1080x1920 canvas)
SAFE_MARGIN_BOTTOM_MIN = 300
SAFE_MARGIN_TOP_MIN = 180
SAFE_MARGIN_SIDE_MIN = 80

DEFAULT_MARGIN_BOTTOM = 320
DEFAULT_MARGIN_TOP = 190
DEFAULT_MARGIN_SIDE = 80

# Timing clamps to stop stuck/lingering or overlapping captions
MAX_WORD_DURATION = 0.9
MAX_PHRASE_DURATION = 2.6
MAX_PHRASE_TAIL_AFTER_WORD = 0.15
MAX_LINE_CHARS = 22
DEFAULT_FONT_SIZE = 50
DEFAULT_BEAM_SIZE = 2

_TAMIL_UNICODE_RE = re.compile(r"[\u0b80-\u0bff]")

_TAMIL_INDEPENDENT_VOWELS: dict[str, str] = {
    "\u0b85": "a",   # அ
    "\u0b86": "aa",  # ஆ
    "\u0b87": "i",   # இ
    "\u0b88": "ee",  # ஈ
    "\u0b89": "u",   # உ
    "\u0b8a": "oo",  # ஊ
    "\u0b8e": "e",   # எ
    "\u0b8f": "ae",  # ஏ
    "\u0b90": "ai",  # ஐ
    "\u0b92": "o",   # ஒ
    "\u0b93": "oo",  # ஓ
    "\u0b94": "au",  # ஔ
}

_TAMIL_CONSONANTS: dict[str, str] = {
    "\u0b95": "k",   # க
    "\u0b99": "ng",  # ங
    "\u0b9a": "ch",  # ச
    "\u0b9c": "j",   # ஜ
    "\u0b9e": "nj",  # ஞ
    "\u0b9f": "t",   # ட
    "\u0ba3": "n",   # ண
    "\u0ba4": "th",  # த
    "\u0ba8": "n",   # ந
    "\u0ba9": "n",   # ன
    "\u0baa": "p",   # ப
    "\u0bae": "m",   # ம
    "\u0baf": "y",   # ய
    "\u0bb0": "r",   # ர
    "\u0bb1": "r",   # ற
    "\u0bb2": "l",   # ல
    "\u0bb3": "l",   # ள
    "\u0bb4": "zh",  # ழ
    "\u0bb5": "v",   # வ
    "\u0bb6": "sh",  # ஶ
    "\u0bb7": "sh",  # ஷ
    "\u0bb8": "s",   # ஸ
    "\u0bb9": "h",   # ஹ
}

_TAMIL_VOWEL_SIGNS: dict[str, str] = {
    "\u0bbe": "aa",  # ா
    "\u0bbf": "i",   # ி
    "\u0bc0": "ee",  # ீ
    "\u0bc1": "u",   # ு
    "\u0bc2": "oo",  # ூ
    "\u0bc6": "e",   # ெ
    "\u0bc7": "ae",  # ே
    "\u0bc8": "ai",  # ை
    "\u0bca": "o",   # ொ
    "\u0bcb": "oo",  # ோ
    "\u0bcc": "au",  # ௌ
    "\u0bd7": "u",   # ௗ
}

_TAMIL_VIRAMA = "\u0bcd"
_TAMIL_DIGITS: dict[str, str] = {chr(0x0BE6 + d): str(d) for d in range(10)}


def has_tamil_unicode(text: str) -> bool:
    """Return True if text contains any code point in Tamil Unicode block U+0B80–U+0BFF."""
    return bool(_TAMIL_UNICODE_RE.search(text or ""))


def transliterate_tamil_to_tanglish(text: str) -> str:
    """Deterministically transliterate Tamil Unicode (U+0B80–U+0BFF) into ASCII Romanized Tanglish."""
    if not text or not has_tamil_unicode(text):
        return text or ""

    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in _TAMIL_CONSONANTS:
            base = _TAMIL_CONSONANTS[ch]
            nxt = text[i + 1] if i + 1 < n else ""
            if nxt == _TAMIL_VIRAMA:
                out.append(base)
                i += 2
                continue
            if nxt in _TAMIL_VOWEL_SIGNS:
                out.append(base + _TAMIL_VOWEL_SIGNS[nxt])
                i += 2
                continue
            out.append(base + "a")
            i += 1
        elif ch in _TAMIL_INDEPENDENT_VOWELS:
            out.append(_TAMIL_INDEPENDENT_VOWELS[ch])
            i += 1
        elif ch in _TAMIL_VOWEL_SIGNS:
            out.append(_TAMIL_VOWEL_SIGNS[ch])
            i += 1
        elif ch == "\u0b83":  # ஃ
            out.append("h")
            i += 1
        elif ch == "\u0b82":  # anusvara
            out.append("m")
            i += 1
        elif ch in _TAMIL_DIGITS:
            out.append(_TAMIL_DIGITS[ch])
            i += 1
        elif _TAMIL_UNICODE_RE.match(ch):
            # Drop remaining unsupported Tamil block marks so zero dotted circles reach DejaVu Sans
            i += 1
        else:
            out.append(ch)
            i += 1

    collapsed = re.sub(r"[ \t]+", " ", "".join(out)).strip()
    return collapsed


def sanitize_caption_text(text: str, caption_language: str = DEFAULT_CAPTION_LANGUAGE) -> str:
    """Clean text for the target caption language (transliterate Tamil if tanglish)."""
    clean = re.sub(r"[ \t]+", " ", str(text or "")).strip()
    lang = normalize_caption_language(caption_language)
    if lang == "tanglish" and has_tamil_unicode(clean):
        return transliterate_tamil_to_tanglish(clean)
    return clean


def normalize_caption_language(caption_language: str | None) -> str:
    """Validate and normalize caption language to tanglish, english, or tamil."""
    lang = (caption_language or DEFAULT_CAPTION_LANGUAGE).strip().lower()
    if lang not in CAPTION_LANGUAGES:
        raise ValueError(f"Unsupported caption_language '{lang}'. Expected one of {list(CAPTION_LANGUAGES)}")
    return lang


def resolve_caption_font(
    caption_language: str | None = DEFAULT_CAPTION_LANGUAGE,
    prefer_bundled: bool = True,
    fonts_dir: str | Path = BUNDLED_FONTS_DIR,
) -> tuple[str, str | None]:
    """Return (font_family, fonts_dir_or_none) supporting bundled Inter with DejaVu Sans fallback.

    Tamil always uses Noto Sans Tamil via system fonts.
    """
    lang = normalize_caption_language(caption_language)
    if lang == "tamil":
        return FONT_TAMIL, None
    if prefer_bundled:
        fdir = Path(fonts_dir)
        if (fdir / INTER_VARIABLE_FILE).is_file():
            return FONT_INTER, str(fdir)
    return FONT_LATIN, None


def get_font_for_language(
    caption_language: str | None = DEFAULT_CAPTION_LANGUAGE,
    prefer_bundled: bool = False,
    fonts_dir: str | Path = BUNDLED_FONTS_DIR,
) -> str:
    """Return the appropriate font family for the requested caption language."""
    font_name, _ = resolve_caption_font(caption_language, prefer_bundled=prefer_bundled, fonts_dir=fonts_dir)
    return font_name


def load_glossary_terms(glossary_path: str | Path = DEFAULT_GLOSSARY_PATH) -> list[str]:
    """Load non-empty, non-comment terms from a glossary text file."""
    path = Path(glossary_path)
    if not path.is_file():
        return []
    terms: list[str] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        terms.append(line)
    return terms


def load_glossary_prompt(glossary_path: str | Path = DEFAULT_GLOSSARY_PATH) -> str:
    """Build Whisper initial_prompt string from the trading + Tanglish glossary file."""
    terms = load_glossary_terms(glossary_path)
    if not terms:
        return ""
    return "Educational Tamil-English Tanglish trading commentary terms: " + ", ".join(terms) + "."


def format_srt_timestamp(seconds: float) -> str:
    """Format seconds as SRT timestamp HH:MM:SS,mmm."""
    total_ms = max(0, int(round(float(seconds) * 1000)))
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def format_ass_timestamp(seconds: float) -> str:
    """Format seconds as ASS timestamp H:MM:SS.cc."""
    total_cs = max(0, int(round(float(seconds) * 100)))
    hours, rem = divmod(total_cs, 360_000)
    minutes, rem = divmod(rem, 6_000)
    secs, cs = divmod(rem, 100)
    return f"{hours:d}:{minutes:02d}:{secs:02d}.{cs:02d}"


def escape_ass_text(text: str) -> str:
    """Escape characters that conflict with ASS override tags."""
    return (
        text.replace("\\", r"\\")
        .replace("{", r"\{")
        .replace("}", r"\}")
        .replace("\r\n", r"\N")
        .replace("\n", r"\N")
    )


def enforce_safe_margins(
    margin_left: int = DEFAULT_MARGIN_SIDE,
    margin_right: int = DEFAULT_MARGIN_SIDE,
    margin_top: int = DEFAULT_MARGIN_TOP,
    margin_bottom: int = DEFAULT_MARGIN_BOTTOM,
) -> dict[str, int]:
    """Clamp caption margins to satisfy strict 9:16 mobile safe zones (bottom>=300, top>=180, sides>=80)."""
    return {
        "left": max(SAFE_MARGIN_SIDE_MIN, int(margin_left)),
        "right": max(SAFE_MARGIN_SIDE_MIN, int(margin_right)),
        "top": max(SAFE_MARGIN_TOP_MIN, int(margin_top)),
        "bottom": max(SAFE_MARGIN_BOTTOM_MIN, int(margin_bottom)),
    }


def wrap_caption_lines(text: str, max_chars: int = MAX_LINE_CHARS) -> str:
    """Hard-wrap plain caption text at <= max_chars per line using ASS newline '\\N'."""
    words = str(text or "").strip().split()
    if not words:
        return ""
    limit = max(8, int(max_chars))
    lines: list[str] = []
    cur: list[str] = []
    cur_len = 0
    for word in words:
        add_len = len(word) if not cur else (cur_len + 1 + len(word))
        if cur and add_len > limit:
            lines.append(" ".join(cur))
            cur = [word]
            cur_len = len(word)
        else:
            cur.append(word)
            cur_len = add_len
    if cur:
        lines.append(" ".join(cur))
    return r"\N".join(lines)


def _compute_wrap_breaks(tokens: list[str], max_chars: int = MAX_LINE_CHARS) -> set[int]:
    """Return token indices before which an ASS '\\N' line break must be inserted."""
    breaks: set[int] = set()
    limit = max(8, int(max_chars))
    line_len = 0
    for idx, tok in enumerate(tokens):
        if idx == 0:
            line_len = len(tok)
            continue
        if line_len + 1 + len(tok) > limit:
            breaks.add(idx)
            line_len = len(tok)
        else:
            line_len += 1 + len(tok)
    return breaks


def clamp_and_sanitize_phrases(
    phrases: list[dict[str, Any]],
    max_word_duration: float = MAX_WORD_DURATION,
    max_phrase_duration: float = MAX_PHRASE_DURATION,
    max_tail_after_word: float = MAX_PHRASE_TAIL_AFTER_WORD,
    caption_language: str = DEFAULT_CAPTION_LANGUAGE,
) -> list[dict[str, Any]]:
    """Clamp stuck word/phrase durations, enforce non-overlap, and transliterate Tamil in tanglish mode."""
    lang = normalize_caption_language(caption_language)
    cleaned: list[dict[str, Any]] = []

    for phrase in phrases or []:
        if not isinstance(phrase, dict):
            continue
        p_start = max(0.0, float(phrase.get("start", 0.0)))
        p_end = max(p_start + 0.08, float(phrase.get("end", p_start + 0.5)))

        sanitized_words: list[dict[str, Any]] = []
        raw_words = phrase.get("words") or []
        prev_w_end = p_start
        for w in raw_words:
            tok = sanitize_caption_text(str(w.get("word", "")), caption_language=lang)
            if not tok:
                continue
            ws = max(prev_w_end if sanitized_words else 0.0, float(w.get("start", p_start)))
            raw_we = float(w.get("end", ws + 0.12))
            we = max(ws + 0.04, min(raw_we, ws + max_word_duration))
            sanitized_words.append({"word": tok, "start": round(ws, 3), "end": round(we, 3)})
            prev_w_end = we

        if sanitized_words:
            p_start = sanitized_words[0]["start"]
            raw_cap = min(p_end, sanitized_words[-1]["end"] + max_tail_after_word, p_start + max_phrase_duration)
            p_end = max(p_start + 0.08, raw_cap)
            # Re-clamp words strictly inside [p_start, p_end]
            for w in sanitized_words:
                w["start"] = round(min(w["start"], max(p_start, p_end - 0.04)), 3)
                w["end"] = round(max(w["start"] + 0.04, min(w["end"], p_end)), 3)
            p_text = " ".join(w["word"] for w in sanitized_words)
        else:
            p_text = sanitize_caption_text(str(phrase.get("text", "")), caption_language=lang)
            p_end = max(p_start + 0.08, min(p_end, p_start + max_phrase_duration))

        if not p_text:
            continue

        cleaned.append(
            {
                "start": round(p_start, 3),
                "end": round(p_end, 3),
                "text": p_text,
                "words": sanitized_words,
            }
        )

    cleaned.sort(key=lambda item: (item["start"], item["end"]))

    # Enforce strict non-overlap: phrase.end <= next_phrase.start
    for idx in range(len(cleaned) - 1):
        curr = cleaned[idx]
        nxt = cleaned[idx + 1]
        if curr["end"] > nxt["start"]:
            curr["end"] = round(max(curr["start"], nxt["start"]), 3)
            if curr["words"]:
                trimmed_words: list[dict[str, Any]] = []
                for w in curr["words"]:
                    if w["start"] >= curr["end"]:
                        continue
                    w["end"] = round(min(w["end"], curr["end"]), 3)
                    trimmed_words.append(w)
                if trimmed_words:
                    curr["words"] = trimmed_words
                    curr["text"] = " ".join(w["word"] for w in trimmed_words)

    return [p for p in cleaned if p["end"] > p["start"] + 0.02 and p["text"].strip()]


def detect_suspect_repeats(
    phrases: list[dict[str, Any]],
    min_gap_s: float = 1.5,
) -> list[dict[str, Any]]:
    """Detect identical consecutive 1-2 word phrases separated by > min_gap_s (possible Whisper loop)."""
    suspects: list[dict[str, Any]] = []
    for idx in range(1, len(phrases or [])):
        prev = phrases[idx - 1]
        curr = phrases[idx]
        prev_txt = re.sub(r"[^a-z0-9\u0b80-\u0bff]+", " ", str(prev.get("text", "")).lower()).strip()
        curr_txt = re.sub(r"[^a-z0-9\u0b80-\u0bff]+", " ", str(curr.get("text", "")).lower()).strip()
        if not curr_txt or prev_txt != curr_txt:
            continue
        if len(curr_txt.split()) > 2:
            continue
        gap = float(curr.get("start", 0.0)) - float(prev.get("end", 0.0))
        if gap > min_gap_s:
            suspects.append(
                {
                    "text": str(curr.get("text", "")).strip(),
                    "prev_start": round(float(prev.get("start", 0.0)), 3),
                    "start": round(float(curr.get("start", 0.0)), 3),
                    "gap": round(gap, 3),
                }
            )
    return suspects


def group_segments_into_phrases(
    segments: list[dict[str, Any]],
    max_words: int = 4,
    max_chars: int = MAX_LINE_CHARS,
    max_pause: float = 0.55,
    caption_language: str = DEFAULT_CAPTION_LANGUAGE,
) -> list[dict[str, Any]]:
    """Split Whisper segments into clamped, non-overlapping 2-4 word mobile phrases."""
    word_limit = max(2, min(4, int(max_words)))
    lang = normalize_caption_language(caption_language)
    phrases: list[dict[str, Any]] = []

    for seg in segments:
        # Filter low-confidence Whisper hallucination segments when metadata is present
        no_speech = seg.get("no_speech_prob")
        avg_logprob = seg.get("avg_logprob")
        if no_speech is not None and avg_logprob is not None:
            if float(no_speech) > 0.6 and float(avg_logprob) < -1.0:
                continue

        seg_start = max(0.0, float(seg.get("start", 0.0)))
        seg_end = max(seg_start, float(seg.get("end", seg_start)))
        raw_words = seg.get("words") or []

        normalized_words: list[dict[str, Any]] = []
        if raw_words:
            for w in raw_words:
                token = sanitize_caption_text(str(w.get("word", "")), caption_language=lang)
                if not token:
                    continue
                ws = max(0.0, float(w.get("start", seg_start)))
                we = max(ws + 0.04, min(float(w.get("end", ws + 0.12)), ws + MAX_WORD_DURATION))
                normalized_words.append({"word": token, "start": ws, "end": we})
        else:
            cleaned_text = sanitize_caption_text(str(seg.get("text", "")), caption_language=lang)
            tokens = cleaned_text.split()
            if tokens:
                span = min(max(0.1, seg_end - seg_start), len(tokens) * MAX_WORD_DURATION)
                step = span / len(tokens)
                for idx, token in enumerate(tokens):
                    ws = seg_start + idx * step
                    we = seg_start + (idx + 1) * step
                    normalized_words.append({"word": token, "start": round(ws, 3), "end": round(we, 3)})

        if not normalized_words:
            continue

        bucket: list[dict[str, Any]] = []
        for word_item in normalized_words:
            if not bucket:
                bucket.append(word_item)
                continue

            candidate_text = " ".join(w["word"] for w in bucket + [word_item])
            gap = word_item["start"] - bucket[-1]["end"]
            span = word_item["end"] - bucket[0]["start"]
            if (
                len(bucket) >= word_limit
                or len(candidate_text) > max_chars
                or gap > max_pause
                or span > MAX_PHRASE_DURATION
            ):
                phrases.append(
                    {
                        "start": round(bucket[0]["start"], 3),
                        "end": round(max(bucket[-1]["end"], bucket[0]["start"] + 0.08), 3),
                        "text": " ".join(w["word"] for w in bucket),
                        "words": bucket,
                    }
                )
                bucket = [word_item]
            else:
                bucket.append(word_item)

        if bucket:
            phrases.append(
                {
                    "start": round(bucket[0]["start"], 3),
                    "end": round(max(bucket[-1]["end"], bucket[0]["start"] + 0.08), 3),
                    "text": " ".join(w["word"] for w in bucket),
                    "words": bucket,
                }
            )

    return clamp_and_sanitize_phrases(phrases, caption_language=lang)


def cleaned_captions_to_phrases(
    cleaned_captions: list[dict[str, Any]],
    max_words: int = 4,
    max_chars: int = MAX_LINE_CHARS,
    caption_language: str = DEFAULT_CAPTION_LANGUAGE,
) -> list[dict[str, Any]]:
    """Convert AI Director cleaned_captions list into clamped, non-overlapping word-timed phrases."""
    lang = normalize_caption_language(caption_language)
    segments: list[dict[str, Any]] = []
    for item in cleaned_captions or []:
        if not isinstance(item, dict):
            continue
        text = sanitize_caption_text(str(item.get("text") or ""), caption_language=lang)
        if not text:
            continue
        start = max(0.0, float(item.get("start", 0.0)))
        end = max(start + 0.08, float(item.get("end", start + 0.8)))
        seg: dict[str, Any] = {"start": start, "end": end, "text": text}
        if isinstance(item.get("words"), list) and item["words"]:
            seg["words"] = item["words"]
        segments.append(seg)
    return group_segments_into_phrases(
        segments,
        max_words=max_words,
        max_chars=max_chars,
        max_pause=0.65,
        caption_language=lang,
    )


def phrases_to_srt(phrases: list[dict[str, Any]]) -> str:
    """Render phrase list as standard SRT subtitle text."""
    blocks: list[str] = []
    for idx, phrase in enumerate(phrases, start=1):
        start_ts = format_srt_timestamp(phrase["start"])
        end_ts = format_srt_timestamp(max(phrase["end"], phrase["start"] + 0.05))
        text = str(phrase["text"]).strip()
        if not text:
            continue
        blocks.append(f"{idx}\n{start_ts} --> {end_ts}\n{text}")
    return ("\n\n".join(blocks) + "\n") if blocks else ""


def phrases_to_ass(
    phrases: list[dict[str, Any]],
    play_res_x: int = 1080,
    play_res_y: int = 1920,
    font_name: str | None = None,
    font_size: int = DEFAULT_FONT_SIZE,
    margin_left: int = DEFAULT_MARGIN_SIDE,
    margin_right: int = DEFAULT_MARGIN_SIDE,
    margin_top: int = DEFAULT_MARGIN_TOP,
    margin_bottom: int = DEFAULT_MARGIN_BOTTOM,
    primary_color: str = "&H00FFFFFF&",
    active_color: str = "&H0000E5FF&",
    outline_color: str = "&H00101010&",
    box_color: str = "&H80000000&",
    uppercase: bool = False,
    caption_language: str = DEFAULT_CAPTION_LANGUAGE,
    max_line_chars: int = MAX_LINE_CHARS,
) -> str:
    """Render kinetic word-by-word pop-in 9:16 ASS subtitles with smart wrapping & strict safe zones."""
    lang = normalize_caption_language(caption_language)
    resolved_font = (font_name or "").strip() or get_font_for_language(lang)
    apply_upper = bool(uppercase) and lang != "tamil"

    margins = enforce_safe_margins(
        margin_left=margin_left,
        margin_right=margin_right,
        margin_top=margin_top,
        margin_bottom=margin_bottom,
    )
    sanitized_phrases = clamp_and_sanitize_phrases(phrases, caption_language=lang)

    # WrapStyle: 0 enables smart line wrapping; MarginL/R >= 80 prevents edge overflow on 9:16.
    header = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {play_res_x}",
        f"PlayResY: {play_res_y}",
        "WrapStyle: 0",
        "ScaledBorderAndShadow: yes",
        f"; CaptionLanguage: {lang} | Font: {resolved_font}",
        f"; SafeZone Top>={margins['top']} Bottom>={margins['bottom']} Left>={margins['left']} Right>={margins['right']}",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: MobileSafe,{resolved_font},{font_size},{primary_color},{active_color},{outline_color},{box_color},"
        f"-1,0,0,0,100,100,1,0,1,5,2,2,{margins['left']},{margins['right']},{margins['bottom']},1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]

    events: list[str] = []
    for phrase in sanitized_phrases:
        words = phrase.get("words") or []
        p_start = max(0.0, float(phrase["start"]))
        p_end = max(p_start + 0.08, float(phrase["end"]))

        if words:
            display_tokens: list[str] = []
            for w in words:
                raw_tok = sanitize_caption_text(str(w["word"]), caption_language=lang)
                if apply_upper:
                    raw_tok = raw_tok.upper()
                display_tokens.append(raw_tok)
            break_indices = _compute_wrap_breaks(display_tokens, max_chars=max_line_chars)

            for idx, active_word in enumerate(words):
                ev_start = max(p_start, float(active_word["start"]))
                if idx + 1 < len(words):
                    ev_end = max(ev_start + 0.04, min(p_end, float(words[idx + 1]["start"])))
                else:
                    ev_end = max(ev_start + 0.04, p_end)

                parts: list[str] = []
                for w_idx, raw_tok in enumerate(display_tokens):
                    token = escape_ass_text(raw_tok)
                    styled = (
                        f"{{\\c{active_color}\\fscx100\\fscy100\\t(\\fscx112\\fscy112)}}{token}{{\\r}}"
                        if w_idx == idx
                        else token
                    )
                    if w_idx == 0:
                        parts.append(styled)
                    elif w_idx in break_indices:
                        parts.append(r"\N" + styled)
                    else:
                        parts.append(" " + styled)
                line_text = "".join(parts)
                events.append(
                    f"Dialogue: 0,{format_ass_timestamp(ev_start)},{format_ass_timestamp(ev_end)},"
                    f"MobileSafe,,0,0,0,,{line_text}"
                )
        else:
            base_raw = sanitize_caption_text(str(phrase.get("text", "")), caption_language=lang)
            if apply_upper:
                base_raw = base_raw.upper()
            wrapped = wrap_caption_lines(base_raw, max_chars=max_line_chars)
            raw_text = wrapped.replace(r"\N", "\n")
            escaped_text = escape_ass_text(raw_text)
            if not escaped_text:
                continue
            events.append(
                f"Dialogue: 0,{format_ass_timestamp(p_start)},{format_ass_timestamp(p_end)},"
                f"MobileSafe,,0,0,0,,{{\\c{active_color}\\t(\\fscx112\\fscy112)}}{escaped_text}{{\\r}}"
            )

    return "\n".join(header + events) + "\n"


def save_captions_files(
    phrases: list[dict[str, Any]],
    out_dir: str | Path,
    stem: str,
    play_res_x: int = 1080,
    play_res_y: int = 1920,
    font_name: str | None = None,
    font_size: int = DEFAULT_FONT_SIZE,
    active_color: str = "&H0000E5FF&",
    uppercase: bool = False,
    caption_language: str = DEFAULT_CAPTION_LANGUAGE,
    max_line_chars: int = MAX_LINE_CHARS,
) -> tuple[Path, Path]:
    """Save .srt and .ass caption files into out_dir and return (srt_path, ass_path)."""
    target_dir = Path(out_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    srt_path = target_dir / f"{stem}.srt"
    ass_path = target_dir / f"{stem}.ass"

    srt_path.write_text(phrases_to_srt(phrases), encoding="utf-8")
    ass_path.write_text(
        phrases_to_ass(
            phrases,
            play_res_x=play_res_x,
            play_res_y=play_res_y,
            font_name=font_name,
            font_size=font_size,
            active_color=active_color,
            uppercase=uppercase,
            caption_language=caption_language,
            max_line_chars=max_line_chars,
        ),
        encoding="utf-8",
    )
    return srt_path, ass_path


def count_ass_dialogue_lines(ass_path: str | Path | None) -> int:
    """Count Dialogue events written into an .ass subtitle file."""
    if not ass_path:
        return 0
    path = Path(ass_path)
    if not path.is_file():
        return 0
    try:
        return sum(
            1 for line in path.read_text(encoding="utf-8").splitlines() if line.startswith("Dialogue:")
        )
    except OSError:
        return 0


def save_words_json(words_payload: dict[str, Any], out_path: str | Path) -> Path:
    """Persist word-level Whisper transcript JSON (out/<episode_id>/<episode_id>_words.json)."""
    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(words_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return target


def build_extract_audio_cmd(
    media_path: str | Path,
    wav_path: str | Path,
    denoise: bool = True,
    ffmpeg_bin: str = "ffmpeg",
) -> list[str]:
    """Build FFmpeg command extracting 16kHz mono PCM WAV (optionally noise-reduced for Whisper)."""
    cmd = [
        ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-i",
        str(media_path),
        "-vn",
    ]
    if denoise:
        cmd.extend(["-af", VOICE_DENOISE_FILTER])
    cmd.extend([
        "-ar",
        "16000",
        "-ac",
        "1",
        "-c:a",
        "pcm_s16le",
        str(wav_path),
    ])
    return cmd


def extract_trimmed_audio_wav(
    media_path: str | Path,
    wav_path: str | Path,
    denoise: bool = True,
) -> dict[str, Any]:
    """Extract 16kHz mono PCM WAV from a trimmed/concatenated video for Whisper."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return {
            "ok": False,
            "wav_path": None,
            "blocked": [
                {
                    "stage": "captions",
                    "reason": "ffmpeg is not installed in PATH",
                    "detail": "Cannot extract trimmed audio for Whisper",
                }
            ],
        }

    out_wav = Path(wav_path)
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    cmd = build_extract_audio_cmd(media_path, out_wav, denoise=denoise, ffmpeg_bin=ffmpeg_bin)
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    except Exception as exc:
        return {
            "ok": False,
            "wav_path": None,
            "blocked": [{"stage": "captions", "reason": "Audio extraction failed", "detail": str(exc)}],
        }

    if proc.returncode != 0 or not out_wav.exists():
        err = (proc.stderr or proc.stdout or "Unknown ffmpeg error").strip()
        return {
            "ok": False,
            "wav_path": None,
            "blocked": [{"stage": "captions", "reason": "Audio extraction error", "detail": err[-300:]}],
        }

    return {"ok": True, "wav_path": str(out_wav), "blocked": []}


def get_installed_versions() -> dict[str, str]:
    """Return installed faster-whisper and av package versions for diagnostics."""
    versions: dict[str, str] = {}
    for pkg in ("faster-whisper", "av"):
        try:
            versions[pkg] = importlib.metadata.version(pkg)
        except importlib.metadata.PackageNotFoundError:
            versions[pkg] = "not-installed"
    return versions


def _filter_supported_kwargs(callable_obj: Any, desired: dict[str, Any]) -> dict[str, Any]:
    """Inspect a callable's signature and return only kwargs it explicitly accepts (or all if **kwargs)."""
    try:
        sig = inspect.signature(callable_obj)
    except (TypeError, ValueError):
        return dict(desired)
    params = sig.parameters
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return dict(desired)
    return {k: v for k, v in desired.items() if k in params}


def load_wav_float32(wav_path: str | Path, target_sample_rate: int = 16000) -> Any:
    """Load a PCM WAV file via stdlib wave into a 1D float32 NumPy array in [-1.0, 1.0].

    Avoids PyAV's av.open(..., metadata_errors=...) crash inside faster-whisper.
    """
    import numpy as np  # type: ignore[import-not-found]

    with wave.open(str(wav_path), "rb") as wf:
        sample_width = wf.getsampwidth()
        n_channels = wf.getnchannels()
        sample_rate = wf.getframerate()
        n_frames = wf.getnframes()
        raw_frames = wf.readframes(n_frames)

    if sample_width != 2:
        raise ValueError(f"Expected 16-bit PCM WAV (sampwidth=2), got sampwidth={sample_width}")
    if not raw_frames:
        return np.zeros(0, dtype=np.float32)

    samples = np.frombuffer(raw_frames, dtype=np.int16).astype(np.float32) / 32768.0
    if n_channels > 1:
        usable = (samples.size // n_channels) * n_channels
        samples = samples[:usable].reshape(-1, n_channels).mean(axis=1)

    if sample_rate != target_sample_rate and samples.size > 1 and sample_rate > 0:
        out_len = max(1, int(round(samples.size * (float(target_sample_rate) / float(sample_rate)))))
        old_idx = np.linspace(0.0, 1.0, num=samples.size, dtype=np.float32)
        new_idx = np.linspace(0.0, 1.0, num=out_len, dtype=np.float32)
        samples = np.interp(new_idx, old_idx, samples)

    return np.ascontiguousarray(np.clip(samples, -1.0, 1.0), dtype=np.float32)


def detect_stuck_word_warnings(
    raw_words: list[dict[str, Any]],
    max_duration: float = STUCK_WORD_WARN_SECONDS,
) -> list[dict[str, Any]]:
    """Flag raw Whisper words spanning longer than max_duration (default > 3.0s) before clamping."""
    flagged: list[dict[str, Any]] = []
    for item in raw_words or []:
        if not isinstance(item, dict):
            continue
        start = float(item.get("start", 0.0))
        end = float(item.get("end", start))
        dur = end - start
        if dur > float(max_duration):
            flagged.append(
                {
                    "word": str(item.get("word", "")).strip(),
                    "start": round(start, 3),
                    "end": round(end, 3),
                    "duration": round(dur, 3),
                }
            )
    return flagged


def transcribe_audio_chunks(
    model: Any,
    audio_array: Any,
    base_transcribe_kwargs: dict[str, Any],
    caption_language: str = DEFAULT_CAPTION_LANGUAGE,
    sample_rate: int = 16000,
    window_seconds: float = CHUNK_WINDOW_SECONDS,
    overlap_seconds: float = CHUNK_OVERLAP_SECONDS,
    keep_offset_seconds: float = CHUNK_KEEP_OFFSET_SECONDS,
    dedup_eps_seconds: float = CHUNK_DEDUP_EPS_SECONDS,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], str, float]:
    """Transcribe audio in overlapping 4.0s/0.5s chunks (step=3.5s), never locking language in tanglish mode."""
    lang = normalize_caption_language(caption_language)
    sr = max(1, int(sample_rate))
    total_samples = len(audio_array)
    total_dur = float(total_samples) / float(sr)
    win = max(1.0, float(window_seconds))
    ov = max(0.0, min(win * 0.4, float(overlap_seconds)))
    step = max(0.5, win - ov)

    segments_out: list[dict[str, Any]] = []
    flat_words: list[dict[str, Any]] = []
    raw_word_timings: list[dict[str, Any]] = []
    last_end = -1.0
    detected_lang = "unknown"
    detected_prob = 0.0

    # CRITICAL TANGLISH FIX: never lock language after chunk 0 when caption_language == "tanglish"
    locked_language: str | None = None

    chunk_idx = 0
    cur_start = 0.0
    while cur_start < max(total_dur, 0.01):
        cur_end = min(total_dur, cur_start + win)
        s_idx = int(round(cur_start * sr))
        e_idx = min(total_samples, int(round(cur_end * sr)))
        if e_idx <= s_idx:
            break
        slice_arr = audio_array[s_idx:e_idx]
        chunk_kwargs = dict(base_transcribe_kwargs)
        if lang == "tanglish":
            chunk_kwargs["language"] = None
        else:
            chunk_kwargs["language"] = locked_language if locked_language else None

        raw_segments, info = model.transcribe(slice_arr, **chunk_kwargs)
        info_lang = str(getattr(info, "language", None) or "unknown")
        info_prob = round(float(getattr(info, "language_probability", 0.0) or 0.0), 4)
        if chunk_idx == 0:
            detected_lang = info_lang
            detected_prob = info_prob
            if lang != "tanglish" and info_lang != "unknown":
                locked_language = info_lang

        keep_after = cur_start if chunk_idx == 0 else (cur_start + float(keep_offset_seconds))
        chunk_words: list[dict[str, Any]] = []
        for seg in raw_segments:
            seg_raw_words = getattr(seg, "words", None) or []
            for w in seg_raw_words:
                raw_text = str(getattr(w, "word", "")).strip()
                clean_tok = sanitize_caption_text(raw_text, caption_language=lang)
                if not clean_tok:
                    continue
                raw_ws = cur_start + float(getattr(w, "start", seg.start))
                raw_we = cur_start + float(getattr(w, "end", seg.end))
                if raw_ws < keep_after:
                    continue
                if flat_words and raw_ws < last_end - float(dedup_eps_seconds):
                    continue
                raw_word_timings.append({"word": clean_tok, "start": round(raw_ws, 3), "end": round(raw_we, 3)})
                ws = round(raw_ws, 3)
                we = round(min(raw_we, ws + MAX_WORD_DURATION), 3)
                w_item = {"word": clean_tok, "start": ws, "end": max(ws + 0.04, we)}
                chunk_words.append(w_item)
                flat_words.append(w_item)
                last_end = max(last_end, raw_we)

            if not seg_raw_words:
                clean_seg = sanitize_caption_text(str(getattr(seg, "text", "")), caption_language=lang)
                if clean_seg:
                    ss = cur_start + float(seg.start)
                    se = cur_start + float(seg.end)
                    if ss >= keep_after and ss >= last_end - float(dedup_eps_seconds):
                        segments_out.append(
                            {"start": round(ss, 3), "end": round(se, 3), "text": clean_seg, "words": []}
                        )
                        last_end = max(last_end, se)

        if chunk_words:
            segments_out.append(
                {
                    "start": chunk_words[0]["start"],
                    "end": chunk_words[-1]["end"],
                    "text": " ".join(w["word"] for w in chunk_words),
                    "words": chunk_words,
                }
            )

        if cur_end >= total_dur:
            break
        cur_start += step
        chunk_idx += 1

    return segments_out, flat_words, raw_word_timings, detected_lang, detected_prob


def generate_captions(
    trimmed_media_path: str | Path,
    out_dir: str | Path,
    stem: str,
    glossary_path: str | Path = DEFAULT_GLOSSARY_PATH,
    model_size: str = DEFAULT_MODEL_SIZE,
    tmp_dir: str | Path = "tmp/captions",
    max_words: int = 4,
    use_glossary: bool = True,
    font_size: int = DEFAULT_FONT_SIZE,
    active_color: str = "&H0000E5FF&",
    uppercase: bool = False,
    caption_language: str = DEFAULT_CAPTION_LANGUAGE,
    episode_id: str | None = None,
    denoise_audio: bool = False,
    wav_input_path: str | Path | None = None,
    beam_size: int = DEFAULT_BEAM_SIZE,
    whisper_chunks: bool = False,
    prefer_bundled_font: bool = False,
    fonts_dir: str | Path = BUNDLED_FONTS_DIR,
) -> dict[str, Any]:
    """Run faster-whisper (small, CPU int8, auto-detect, anti-loop kwargs) on silence-cut denoised audio."""
    lang = normalize_caption_language(caption_language)
    font_name, resolved_fonts_dir = resolve_caption_font(
        lang,
        prefer_bundled=prefer_bundled_font,
        fonts_dir=fonts_dir,
    )
    versions = get_installed_versions()
    version_tag = f"faster-whisper={versions['faster-whisper']}, av={versions['av']}"

    try:
        from faster_whisper import WhisperModel  # type: ignore[import-not-found]
    except ImportError:
        return {
            "ok": False,
            "srt_path": None,
            "ass_path": None,
            "words_path": None,
            "words_data": None,
            "phrases": [],
            "suspect_repeats": [],
            "stuck_word_warnings": [],
            "detected_language": "unknown",
            "language_probability": 0.0,
            "caption_language": lang,
            "font_name": font_name,
            "fonts_dir": resolved_fonts_dir,
            "caption_line_count": 0,
            "dialogue_count": 0,
            "versions": versions,
            "warnings": [f"Captions skipped: faster-whisper not installed ({version_tag})."],
            "blocked": [
                {
                    "stage": "captions",
                    "reason": "faster-whisper is not installed",
                    "detail": f"Install with: pip install -r requirements.txt ({version_tag})",
                }
            ],
        }

    if wav_input_path and Path(wav_input_path).is_file():
        wav_path = Path(wav_input_path)
    else:
        wav_path = Path(tmp_dir) / f"{stem}_trimmed.wav"
        ext_res = extract_trimmed_audio_wav(trimmed_media_path, wav_path, denoise=denoise_audio)
        if not ext_res["ok"]:
            return {
                "ok": False,
                "srt_path": None,
                "ass_path": None,
                "words_path": None,
                "words_data": None,
                "phrases": [],
                "suspect_repeats": [],
                "stuck_word_warnings": [],
                "detected_language": "unknown",
                "language_probability": 0.0,
                "caption_language": lang,
                "font_name": font_name,
                "fonts_dir": resolved_fonts_dir,
                "caption_line_count": 0,
                "dialogue_count": 0,
                "versions": versions,
                "warnings": [f"Captions audio extraction failed ({version_tag})."],
                "blocked": ext_res["blocked"],
            }

    initial_prompt = load_glossary_prompt(glossary_path) if use_glossary else ""
    cpu_threads = max(1, os.cpu_count() or 2)
    raw_word_timings: list[dict[str, Any]] = []
    try:
        audio_array = load_wav_float32(wav_path, target_sample_rate=16000)
        init_kwargs = _filter_supported_kwargs(
            WhisperModel.__init__,
            {"device": "cpu", "compute_type": "int8", "cpu_threads": cpu_threads},
        )
        model = WhisperModel(model_size, **init_kwargs)
        transcribe_kwargs = _filter_supported_kwargs(
            model.transcribe,
            {
                "language": None,  # Auto-detect Tamil / English / Tanglish
                "beam_size": int(beam_size),
                "vad_filter": True,
                "word_timestamps": True,
                "condition_on_previous_text": False,
                "no_speech_threshold": 0.6,
                "log_prob_threshold": -1.0,
                "compression_ratio_threshold": 2.2,
                "initial_prompt": initial_prompt or None,
            },
        )
        if whisper_chunks:
            segments, flat_words, raw_word_timings, detected_language, language_probability = transcribe_audio_chunks(
                model=model,
                audio_array=audio_array,
                base_transcribe_kwargs=transcribe_kwargs,
                caption_language=lang,
                sample_rate=16000,
            )
        else:
            # Pass 1D float32 NumPy array directly to bypass PyAV av.open(..., metadata_errors=...) crashes
            raw_segments, info = model.transcribe(audio_array, **transcribe_kwargs)
            detected_language = str(getattr(info, "language", None) or "unknown")
            language_probability = round(float(getattr(info, "language_probability", 0.0) or 0.0), 4)
            segments = []
            flat_words = []
            for seg in raw_segments:
                words_list = []
                for w in (getattr(seg, "words", None) or []):
                    raw_w = sanitize_caption_text(str(getattr(w, "word", "")), caption_language=lang)
                    if not raw_w:
                        continue
                    raw_ws = float(getattr(w, "start", seg.start))
                    raw_we = float(getattr(w, "end", seg.end))
                    raw_word_timings.append({"word": raw_w, "start": round(raw_ws, 3), "end": round(raw_we, 3)})
                    ws = round(raw_ws, 3)
                    we = round(min(raw_we, ws + MAX_WORD_DURATION), 3)
                    w_item = {"word": raw_w, "start": ws, "end": max(ws + 0.04, we)}
                    words_list.append(w_item)
                    flat_words.append(w_item)
                seg_dict: dict[str, Any] = {
                    "start": round(float(seg.start), 3),
                    "end": round(float(seg.end), 3),
                    "text": sanitize_caption_text(str(getattr(seg, "text", "")), caption_language=lang),
                    "words": words_list,
                }
                nsp = getattr(seg, "no_speech_prob", None)
                if isinstance(nsp, (int, float)) and not isinstance(nsp, bool):
                    seg_dict["no_speech_prob"] = float(nsp)
                alp = getattr(seg, "avg_logprob", None)
                if isinstance(alp, (int, float)) and not isinstance(alp, bool):
                    seg_dict["avg_logprob"] = float(alp)
                segments.append(seg_dict)
    except Exception as exc:
        err_detail = f"{str(exc)[:240]} ({version_tag})"
        return {
            "ok": False,
            "srt_path": None,
            "ass_path": None,
            "words_path": None,
            "words_data": None,
            "phrases": [],
            "suspect_repeats": [],
            "stuck_word_warnings": [],
            "detected_language": "unknown",
            "language_probability": 0.0,
            "caption_language": lang,
            "font_name": font_name,
            "fonts_dir": resolved_fonts_dir,
            "caption_line_count": 0,
            "dialogue_count": 0,
            "versions": versions,
            "warnings": [f"faster-whisper transcription failed: {err_detail}"],
            "blocked": [
                {"stage": "captions", "reason": "faster-whisper transcription failed", "detail": err_detail}
            ],
        }

    stuck_word_warnings = detect_stuck_word_warnings(raw_word_timings, max_duration=STUCK_WORD_WARN_SECONDS)
    phrases = group_segments_into_phrases(
        segments,
        max_words=max_words,
        max_chars=MAX_LINE_CHARS,
        caption_language=lang,
    )
    suspect_repeats = detect_suspect_repeats(phrases)
    srt_path, ass_path = save_captions_files(
        phrases,
        out_dir=out_dir,
        stem=stem,
        font_name=font_name,
        font_size=font_size,
        active_color=active_color,
        uppercase=uppercase,
        caption_language=lang,
        max_line_chars=MAX_LINE_CHARS,
    )
    words_file_stem = episode_id.strip() if episode_id else stem
    words_payload = {
        "episode_id": words_file_stem,
        "stem": stem,
        "model_size": model_size,
        "beam_size": int(beam_size),
        "cpu_threads": cpu_threads,
        "whisper_chunks": bool(whisper_chunks),
        "detected_language": detected_language,
        "language_probability": language_probability,
        "caption_language": lang,
        "font_name": font_name,
        "fonts_dir": resolved_fonts_dir,
        "versions": versions,
        "segments": segments,
        "words": flat_words,
        "phrases": phrases,
        "suspect_repeats": suspect_repeats,
        "stuck_word_warnings": stuck_word_warnings,
    }
    words_path = save_words_json(words_payload, Path(out_dir) / f"{words_file_stem}_words.json")
    dialogue_count = count_ass_dialogue_lines(ass_path)
    warnings: list[str] = []
    if not phrases:
        warnings.append(f"No speech detected for {stem}; generated empty SRT/ASS captions.")
    if suspect_repeats:
        warnings.append(f"Detected {len(suspect_repeats)} suspect repeated caption segment(s) — logged in report.")
    if stuck_word_warnings:
        warnings.append(
            f"Detected {len(stuck_word_warnings)} raw Whisper word(s) > {STUCK_WORD_WARN_SECONDS:.1f}s (clamped cleanly) — logged in report."
        )

    return {
        "ok": True,
        "srt_path": str(srt_path),
        "ass_path": str(ass_path),
        "words_path": str(words_path),
        "words_data": words_payload,
        "phrases": phrases,
        "suspect_repeats": suspect_repeats,
        "stuck_word_warnings": stuck_word_warnings,
        "detected_language": detected_language,
        "language_probability": language_probability,
        "caption_language": lang,
        "font_name": font_name,
        "fonts_dir": resolved_fonts_dir,
        "caption_line_count": len(phrases),
        "dialogue_count": dialogue_count,
        "versions": versions,
        "warnings": warnings,
        "blocked": [],
    }

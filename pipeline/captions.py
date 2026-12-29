"""Auto-captions engine (faster-whisper CPU int8 + mobile-safe 9:16 ASS & SRT)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any

DEFAULT_GLOSSARY_PATH = "config/trading_glossary.txt"
DEFAULT_MODEL_SIZE = "base"

# Strict mobile-safe 9:16 margins (pixels on 1080x1920 canvas)
SAFE_MARGIN_BOTTOM_MIN = 280
SAFE_MARGIN_TOP_MIN = 180
SAFE_MARGIN_SIDE_MIN = 70

DEFAULT_MARGIN_BOTTOM = 320
DEFAULT_MARGIN_TOP = 190
DEFAULT_MARGIN_SIDE = 75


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
    """Build Whisper initial_prompt string from the trading glossary file."""
    terms = load_glossary_terms(glossary_path)
    if not terms:
        return ""
    return "Educational trading commentary terms: " + ", ".join(terms) + "."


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
    """Clamp caption margins to satisfy strict 9:16 mobile safe zones."""
    return {
        "left": max(SAFE_MARGIN_SIDE_MIN, int(margin_left)),
        "right": max(SAFE_MARGIN_SIDE_MIN, int(margin_right)),
        "top": max(SAFE_MARGIN_TOP_MIN, int(margin_top)),
        "bottom": max(SAFE_MARGIN_BOTTOM_MIN, int(margin_bottom)),
    }


def group_segments_into_phrases(
    segments: list[dict[str, Any]],
    max_words: int = 4,
    max_chars: int = 30,
    max_pause: float = 0.6,
) -> list[dict[str, Any]]:
    """Split Whisper segments (with or without word timestamps) into 3–5 word mobile phrases."""
    word_limit = max(1, min(5, int(max_words)))
    phrases: list[dict[str, Any]] = []

    for seg in segments:
        seg_start = max(0.0, float(seg.get("start", 0.0)))
        seg_end = max(seg_start, float(seg.get("end", seg_start)))
        raw_words = seg.get("words") or []

        normalized_words: list[dict[str, Any]] = []
        if raw_words:
            for w in raw_words:
                token = str(w.get("word", "")).strip()
                if not token:
                    continue
                ws = max(0.0, float(w.get("start", seg_start)))
                we = max(ws, float(w.get("end", ws + 0.05)))
                normalized_words.append({"word": token, "start": ws, "end": we})
        else:
            tokens = str(seg.get("text", "")).strip().split()
            if tokens:
                span = max(0.1, seg_end - seg_start)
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
            if len(bucket) >= word_limit or len(candidate_text) > max_chars or gap > max_pause:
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

    return phrases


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
    font_name: str = "DejaVu Sans",
    font_size: int = 60,
    margin_left: int = DEFAULT_MARGIN_SIDE,
    margin_right: int = DEFAULT_MARGIN_SIDE,
    margin_top: int = DEFAULT_MARGIN_TOP,
    margin_bottom: int = DEFAULT_MARGIN_BOTTOM,
    primary_color: str = "&H00FFFFFF&",
    active_color: str = "&H0000E5FF&",
    box_color: str = "&HB0101010&",
    uppercase: bool = False,
) -> str:
    """Render mobile-safe, high-contrast 9:16 ASS subtitles with active-phrase emphasis."""
    margins = enforce_safe_margins(
        margin_left=margin_left,
        margin_right=margin_right,
        margin_top=margin_top,
        margin_bottom=margin_bottom,
    )
    header = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {play_res_x}",
        f"PlayResY: {play_res_y}",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        f"; SafeZone Top>={margins['top']} Bottom>={margins['bottom']} Left>={margins['left']} Right>={margins['right']}",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: MobileSafe,{font_name},{font_size},{primary_color},{active_color},{box_color},{box_color},"
        f"-1,0,0,0,100,100,1,0,3,8,0,2,{margins['left']},{margins['right']},{margins['bottom']},1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]

    events: list[str] = []
    for phrase in phrases:
        words = phrase.get("words") or []
        p_start = max(0.0, float(phrase["start"]))
        p_end = max(p_start + 0.08, float(phrase["end"]))

        if words:
            for idx, active_word in enumerate(words):
                ev_start = max(p_start, float(active_word["start"]))
                if idx + 1 < len(words):
                    ev_end = max(ev_start + 0.04, float(words[idx + 1]["start"]))
                else:
                    ev_end = max(ev_start + 0.05, p_end)

                rendered_tokens: list[str] = []
                for w_idx, w in enumerate(words):
                    raw_tok = str(w["word"]).strip()
                    if uppercase:
                        raw_tok = raw_tok.upper()
                    token = escape_ass_text(raw_tok)
                    if w_idx == idx:
                        rendered_tokens.append(
                            f"{{\\c{active_color}\\fscx108\\fscy108}}{token}{{\\c{primary_color}\\fscx100\\fscy100}}"
                        )
                    else:
                        rendered_tokens.append(token)
                line_text = " ".join(rendered_tokens)
                events.append(
                    f"Dialogue: 0,{format_ass_timestamp(ev_start)},{format_ass_timestamp(ev_end)},"
                    f"MobileSafe,,0,0,0,,{line_text}"
                )
        else:
            base_raw = str(phrase.get("text", "")).strip()
            if uppercase:
                base_raw = base_raw.upper()
            raw_text = escape_ass_text(base_raw)
            if not raw_text:
                continue
            events.append(
                f"Dialogue: 0,{format_ass_timestamp(p_start)},{format_ass_timestamp(p_end)},"
                f"MobileSafe,,0,0,0,,{{\\c{active_color}}}{raw_text}"
            )

    return "\n".join(header + events) + "\n"


def save_captions_files(
    phrases: list[dict[str, Any]],
    out_dir: str | Path,
    stem: str,
    play_res_x: int = 1080,
    play_res_y: int = 1920,
    font_size: int = 60,
    active_color: str = "&H0000E5FF&",
    uppercase: bool = False,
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
            font_size=font_size,
            active_color=active_color,
            uppercase=uppercase,
        ),
        encoding="utf-8",
    )
    return srt_path, ass_path


def extract_trimmed_audio_wav(media_path: str | Path, wav_path: str | Path) -> dict[str, Any]:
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
    cmd = [
        ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-i",
        str(media_path),
        "-vn",
        "-ar",
        "16000",
        "-ac",
        "1",
        "-c:a",
        "pcm_s16le",
        str(out_wav),
    ]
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


def generate_captions(
    trimmed_media_path: str | Path,
    out_dir: str | Path,
    stem: str,
    glossary_path: str | Path = DEFAULT_GLOSSARY_PATH,
    model_size: str = DEFAULT_MODEL_SIZE,
    tmp_dir: str | Path = "tmp/captions",
    max_words: int = 4,
    use_glossary: bool = True,
    font_size: int = 60,
    active_color: str = "&H0000E5FF&",
    uppercase: bool = False,
) -> dict[str, Any]:
    """Run faster-whisper (CPU int8) on already silence-cut media and write SRT + ASS files."""
    try:
        from faster_whisper import WhisperModel  # type: ignore[import-not-found]
    except ImportError:
        return {
            "ok": False,
            "srt_path": None,
            "ass_path": None,
            "phrases": [],
            "warnings": [],
            "blocked": [
                {
                    "stage": "captions",
                    "reason": "faster-whisper is not installed",
                    "detail": "Install with: pip install faster-whisper (CPU int8 mode)",
                }
            ],
        }

    wav_path = Path(tmp_dir) / f"{stem}_trimmed.wav"
    ext_res = extract_trimmed_audio_wav(trimmed_media_path, wav_path)
    if not ext_res["ok"]:
        return {
            "ok": False,
            "srt_path": None,
            "ass_path": None,
            "phrases": [],
            "warnings": [],
            "blocked": ext_res["blocked"],
        }

    initial_prompt = load_glossary_prompt(glossary_path) if use_glossary else ""
    try:
        model = WhisperModel(model_size, device="cpu", compute_type="int8")
        raw_segments, _info = model.transcribe(
            str(wav_path),
            beam_size=5,
            vad_filter=True,
            word_timestamps=True,
            initial_prompt=initial_prompt or None,
        )
        segments: list[dict[str, Any]] = []
        for seg in raw_segments:
            words_list = []
            for w in (getattr(seg, "words", None) or []):
                words_list.append(
                    {
                        "word": getattr(w, "word", ""),
                        "start": float(getattr(w, "start", seg.start)),
                        "end": float(getattr(w, "end", seg.end)),
                    }
                )
            segments.append(
                {
                    "start": float(seg.start),
                    "end": float(seg.end),
                    "text": getattr(seg, "text", ""),
                    "words": words_list,
                }
            )
    except Exception as exc:
        return {
            "ok": False,
            "srt_path": None,
            "ass_path": None,
            "phrases": [],
            "warnings": [],
            "blocked": [
                {"stage": "captions", "reason": "faster-whisper transcription failed", "detail": str(exc)[:300]}
            ],
        }

    phrases = group_segments_into_phrases(segments, max_words=max_words)
    srt_path, ass_path = save_captions_files(
        phrases,
        out_dir=out_dir,
        stem=stem,
        font_size=font_size,
        active_color=active_color,
        uppercase=uppercase,
    )
    warnings: list[str] = []
    if not phrases:
        warnings.append(f"No speech detected for {stem}; generated empty SRT/ASS captions.")

    return {
        "ok": True,
        "srt_path": str(srt_path),
        "ass_path": str(ass_path),
        "phrases": phrases,
        "warnings": warnings,
        "blocked": [],
    }

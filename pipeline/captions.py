"""Auto-captions engine (faster-whisper small CPU int8 + Tamil/English/Tanglish mobile-safe ASS & SRT)."""

from __future__ import annotations

import importlib.metadata
import json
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
FONT_TAMIL = "Noto Sans Tamil"

VOICE_DENOISE_FILTER = "highpass=f=85,lowpass=f=12000,afftdn=nf=-25"

# Strict mobile-safe 9:16 margins (pixels on 1080x1920 canvas)
SAFE_MARGIN_BOTTOM_MIN = 300
SAFE_MARGIN_TOP_MIN = 180
SAFE_MARGIN_SIDE_MIN = 70

DEFAULT_MARGIN_BOTTOM = 320
DEFAULT_MARGIN_TOP = 190
DEFAULT_MARGIN_SIDE = 75


def normalize_caption_language(caption_language: str | None) -> str:
    """Validate and normalize caption language to tanglish, english, or tamil."""
    lang = (caption_language or DEFAULT_CAPTION_LANGUAGE).strip().lower()
    if lang not in CAPTION_LANGUAGES:
        raise ValueError(f"Unsupported caption_language '{lang}'. Expected one of {list(CAPTION_LANGUAGES)}")
    return lang


def get_font_for_language(caption_language: str | None = DEFAULT_CAPTION_LANGUAGE) -> str:
    """Return the appropriate installed font family for the requested caption language."""
    lang = normalize_caption_language(caption_language)
    return FONT_TAMIL if lang == "tamil" else FONT_LATIN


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
    """Clamp caption margins to satisfy strict 9:16 mobile safe zones (bottom>=300, top>=180, sides>=70)."""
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


def cleaned_captions_to_phrases(
    cleaned_captions: list[dict[str, Any]],
    max_words: int = 4,
    max_chars: int = 32,
) -> list[dict[str, Any]]:
    """Convert AI Director cleaned_captions list into word-timed mobile phrases."""
    segments: list[dict[str, Any]] = []
    for item in cleaned_captions or []:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        start = max(0.0, float(item.get("start", 0.0)))
        end = max(start + 0.08, float(item.get("end", start + 0.8)))
        seg: dict[str, Any] = {"start": start, "end": end, "text": text}
        if isinstance(item.get("words"), list) and item["words"]:
            seg["words"] = item["words"]
        segments.append(seg)
    return group_segments_into_phrases(segments, max_words=max_words, max_chars=max_chars, max_pause=0.8)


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
    font_size: int = 60,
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
) -> str:
    """Render kinetic word-by-word pop-in 9:16 ASS subtitles inside strict mobile safe zones."""
    lang = normalize_caption_language(caption_language)
    resolved_font = (font_name or "").strip() or get_font_for_language(lang)
    apply_upper = bool(uppercase) and lang != "tamil"

    margins = enforce_safe_margins(
        margin_left=margin_left,
        margin_right=margin_right,
        margin_top=margin_top,
        margin_bottom=margin_bottom,
    )
    # BorderStyle=1 gives a bold dark outline + subtle drop shadow for clean mobile readability.
    header = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {play_res_x}",
        f"PlayResY: {play_res_y}",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        f"; CaptionLanguage: {lang} | Font: {resolved_font}",
        f"; SafeZone Top>={margins['top']} Bottom>={margins['bottom']} Left>={margins['left']} Right>={margins['right']}",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: MobileSafe,{resolved_font},{font_size},{primary_color},{active_color},{outline_color},{box_color},"
        f"-1,0,0,0,100,100,1,0,1,6,2,2,{margins['left']},{margins['right']},{margins['bottom']},1",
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
                    if apply_upper:
                        raw_tok = raw_tok.upper()
                    token = escape_ass_text(raw_tok)
                    if w_idx == idx:
                        # Reset via {\r} so \t(\fscx112\fscy112) pop-in applies strictly to the active word.
                        rendered_tokens.append(
                            f"{{\\c{active_color}\\fscx100\\fscy100\\t(\\fscx112\\fscy112)}}{token}{{\\r}}"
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
            if apply_upper:
                base_raw = base_raw.upper()
            raw_text = escape_ass_text(base_raw)
            if not raw_text:
                continue
            events.append(
                f"Dialogue: 0,{format_ass_timestamp(p_start)},{format_ass_timestamp(p_end)},"
                f"MobileSafe,,0,0,0,,{{\\c{active_color}\\t(\\fscx112\\fscy112)}}{raw_text}{{\\r}}"
            )

    return "\n".join(header + events) + "\n"


def save_captions_files(
    phrases: list[dict[str, Any]],
    out_dir: str | Path,
    stem: str,
    play_res_x: int = 1080,
    play_res_y: int = 1920,
    font_name: str | None = None,
    font_size: int = 60,
    active_color: str = "&H0000E5FF&",
    uppercase: bool = False,
    caption_language: str = DEFAULT_CAPTION_LANGUAGE,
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
    caption_language: str = DEFAULT_CAPTION_LANGUAGE,
    episode_id: str | None = None,
    denoise_audio: bool = False,
    wav_input_path: str | Path | None = None,
) -> dict[str, Any]:
    """Run faster-whisper (small, CPU int8, auto-detect) on a float32 NumPy array from denoised WAV."""
    lang = normalize_caption_language(caption_language)
    font_name = get_font_for_language(lang)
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
            "detected_language": "unknown",
            "language_probability": 0.0,
            "caption_language": lang,
            "font_name": font_name,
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
                "detected_language": "unknown",
                "language_probability": 0.0,
                "caption_language": lang,
                "font_name": font_name,
                "caption_line_count": 0,
                "dialogue_count": 0,
                "versions": versions,
                "warnings": [f"Captions audio extraction failed ({version_tag})."],
                "blocked": ext_res["blocked"],
            }

    initial_prompt = load_glossary_prompt(glossary_path) if use_glossary else ""
    try:
        audio_array = load_wav_float32(wav_path, target_sample_rate=16000)
        model = WhisperModel(model_size, device="cpu", compute_type="int8")
        # Pass 1D float32 NumPy array directly to bypass PyAV av.open(..., metadata_errors=...) crashes
        raw_segments, info = model.transcribe(
            audio_array,
            language=None,  # Auto-detect Tamil / English / Tanglish
            beam_size=5,
            vad_filter=True,
            word_timestamps=True,
            initial_prompt=initial_prompt or None,
        )
        detected_language = str(getattr(info, "language", None) or "unknown")
        language_probability = round(float(getattr(info, "language_probability", 0.0) or 0.0), 4)
        segments: list[dict[str, Any]] = []
        flat_words: list[dict[str, Any]] = []
        for seg in raw_segments:
            words_list = []
            for w in (getattr(seg, "words", None) or []):
                w_item = {
                    "word": str(getattr(w, "word", "")).strip(),
                    "start": round(float(getattr(w, "start", seg.start)), 3),
                    "end": round(float(getattr(w, "end", seg.end)), 3),
                }
                if w_item["word"]:
                    words_list.append(w_item)
                    flat_words.append(w_item)
            segments.append(
                {
                    "start": round(float(seg.start), 3),
                    "end": round(float(seg.end), 3),
                    "text": str(getattr(seg, "text", "")).strip(),
                    "words": words_list,
                }
            )
    except Exception as exc:
        err_detail = f"{str(exc)[:240]} ({version_tag})"
        return {
            "ok": False,
            "srt_path": None,
            "ass_path": None,
            "words_path": None,
            "words_data": None,
            "phrases": [],
            "detected_language": "unknown",
            "language_probability": 0.0,
            "caption_language": lang,
            "font_name": font_name,
            "caption_line_count": 0,
            "dialogue_count": 0,
            "versions": versions,
            "warnings": [f"faster-whisper transcription failed: {err_detail}"],
            "blocked": [
                {"stage": "captions", "reason": "faster-whisper transcription failed", "detail": err_detail}
            ],
        }

    phrases = group_segments_into_phrases(segments, max_words=max_words)
    srt_path, ass_path = save_captions_files(
        phrases,
        out_dir=out_dir,
        stem=stem,
        font_name=font_name,
        font_size=font_size,
        active_color=active_color,
        uppercase=uppercase,
        caption_language=lang,
    )
    words_file_stem = episode_id.strip() if episode_id else stem
    words_payload = {
        "episode_id": words_file_stem,
        "stem": stem,
        "model_size": model_size,
        "detected_language": detected_language,
        "language_probability": language_probability,
        "caption_language": lang,
        "font_name": font_name,
        "versions": versions,
        "segments": segments,
        "words": flat_words,
        "phrases": phrases,
    }
    words_path = save_words_json(words_payload, Path(out_dir) / f"{words_file_stem}_words.json")
    dialogue_count = count_ass_dialogue_lines(ass_path)
    warnings: list[str] = []
    if not phrases:
        warnings.append(f"No speech detected for {stem}; generated empty SRT/ASS captions.")

    return {
        "ok": True,
        "srt_path": str(srt_path),
        "ass_path": str(ass_path),
        "words_path": str(words_path),
        "words_data": words_payload,
        "phrases": phrases,
        "detected_language": detected_language,
        "language_probability": language_probability,
        "caption_language": lang,
        "font_name": font_name,
        "caption_line_count": len(phrases),
        "dialogue_count": dialogue_count,
        "versions": versions,
        "warnings": warnings,
        "blocked": [],
    }

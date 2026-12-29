"""Bilingual Tamil/English/Tanglish AI Director Brain (Gemini REST via stdlib + ListModels fallback).

Reads `*_words.json`, active style preset, and `caption_language`, and produces a
Remotion-ready `out/<episode_id>/<episode_id>_edit_plan.json`.
Strictly ₹0 / $0 — uses Python stdlib `urllib.request` with optional `GEMINI_API_KEY`.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from . import captions, styles

DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"
GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"

VALID_LAYOUTS = ("split_top", "pip", "fullscreen")
VALID_SFX_TYPES = ("whoosh", "pop", "riser")
ZOOM_SCALE_MIN = 1.08
ZOOM_SCALE_MAX = 1.15
VIRAL_CLIP_THRESHOLD_SECONDS = 90.0
HOOK_CLEAR_SECONDS = 3.0

_EXCLUDED_MODEL_TOKENS = (
    "preview",
    "embedding",
    "embed",
    "tts",
    "image",
    "thinking",
    "exp",
    "aqa",
    "audio",
    "live",
    "vision",
    "tuning",
    "robotics",
    "computer-use",
)
_MODEL_VERSION_RE = re.compile(r"gemini-(\d+)(?:\.(\d+))?(?:\.(\d+))?", re.IGNORECASE)

SYSTEM_PROMPT = """You are an expert bilingual video editor and AI Director for an educational trading & mindset creator.
IMPORTANT LANGUAGE CONTEXT:
- The speaker speaks Tamil, English, and Tanglish (code-switching naturally mid-sentence).
- Understand the full meaning accurately across ALL THREE languages before making editorial decisions.
- Fix Whisper's Tamil/Tanglish transcription errors, phonetic mistakes, and broken trading terms (XAUUSD, ICT, SMC, FVG, Order Block, Liquidity Sweep, BOS, CHoCH, SL, TP, R:R, Breakeven).

STRICT COMPLIANCE:
- Educational commentary only.
- NEVER invent, imply, or fabricate P&L numbers, win rates, returns, or guaranteed profit claims.

OUTPUT FORMAT:
Return STRICT, VALID JSON ONLY (no markdown fences, no commentary) matching this exact schema:
{
  "hook_text": "punchy 3-6 word opening hook",
  "cleaned_captions": [
    {"start": 0.0, "end": 1.8, "text": "short mobile phrase (3-5 words)"}
  ],
  "retake_cuts": [
    {"start": 10.0, "end": 11.2, "reason": "false start or filler cluster"}
  ],
  "zooms": [
    {"start": 7.5, "end": 10.2, "scale": 1.12, "reason": "key takeaway"}
  ],
  "visual_cues": [
    {"start": 12.0, "end": 15.0, "layout": "split_top", "prompt": "crisp dark-slate charcoal editorial visual matching what was said"}
  ],
  "callouts": [
    {"start": 12.0, "end": 15.0, "title": "SHORT TITLE", "subtitle": "concise educational note"}
  ],
  "sfx_cues": [
    {"time": 7.5, "type": "whoosh"}
  ],
  "viral_clips": [
    {"start": 0.0, "end": 42.0, "hook_reason": "why this 30-60s window hooks viewers"}
  ]
}

RULES:
- hook_text: concise 3-6 word educational hook badge (<= 42 chars) summarizing the opening point.
- cleaned_captions: timestamp-aligned short beats (2-4 words, <= 22 chars per line, <= 2.6s duration, no overlap) strictly inside the audio duration in the requested caption_language:
  * "tanglish": LATIN/ASCII LETTERS ONLY — STRICTLY FORBID ANY TAMIL UNICODE SCRIPT (U+0B80-U+0BFF). Write clean, natural Romanized Tamil + English (e.g., "Market open aagumbothu liquidity sweep paarunga").
  * "english": clean natural English translation/subtitles preserving trading acronyms.
  * "tamil": natural Tamil Unicode script preserving English trading acronyms (ICT, SMC, FVG, XAUUSD, SL, TP).
- zooms: scale MUST be between 1.08 and 1.15. Keep durations 2-4 seconds on key points.
- visual_cues:
  * Keep the first 3.0 seconds (the hook) CLEAR of fullscreen overlays: if start < 3.0, layout MUST be "split_top" or "pip", or start >= 3.0.
  * layout MUST be one of "split_top", "pip", or "fullscreen".
  * Prefer crisp dark-slate/charcoal editorial visuals (#1e293b lighting, clean geometric forms, trading workspace, mindset scenes).
  * DO NOT request pure black #000000 backgrounds or messy AI-drawn candlestick numbers/axes text.
- callouts: concise pop-up cards (title <= 32 chars, subtitle <= 48 chars).
- sfx_cues: type MUST be one of "whoosh", "pop", or "riser". Align with zooms, visual cues, and callouts.
- viral_clips: ONLY populate (1-3 windows of 30-60s each) if total duration > 90 seconds; otherwise return [].
"""


def _strip_code_fences(text: str) -> str:
    cleaned = text.strip()
    match = re.match(r"^```(?:json)?\s*(.*?)\s*```$", cleaned, flags=re.DOTALL | re.IGNORECASE)
    return match.group(1).strip() if match else cleaned


def _redact_secret(text: str, secret: str) -> str:
    if not text:
        return ""
    out = str(text)
    if secret and secret.strip():
        out = out.replace(secret.strip(), "[REDACTED]")
    return out


def _read_http_error_body(exc: urllib.error.HTTPError, api_key: str = "", limit: int = 240) -> str:
    try:
        raw = exc.read()
        decoded = raw.decode("utf-8", errors="replace") if isinstance(raw, (bytes, bytearray)) else str(raw)
    except Exception:
        decoded = str(getattr(exc, "reason", "") or "")
    compact = re.sub(r"\s+", " ", decoded).strip()
    return _redact_secret(compact, api_key)[:limit]


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _clamp_time(value: Any, max_duration: float) -> float:
    t = max(0.0, _safe_float(value, 0.0))
    if max_duration > 0:
        t = min(t, max_duration)
    return round(t, 3)


def _extract_raw_captions(words_data: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not isinstance(words_data, dict):
        return []
    phrases = words_data.get("phrases") or []
    if phrases:
        out: list[dict[str, Any]] = []
        for p in phrases:
            if not isinstance(p, dict):
                continue
            text = str(p.get("text") or "").strip()
            if not text:
                continue
            start = max(0.0, _safe_float(p.get("start"), 0.0))
            end = max(start + 0.08, _safe_float(p.get("end"), start + 0.5))
            item: dict[str, Any] = {"start": round(start, 3), "end": round(end, 3), "text": text}
            if isinstance(p.get("words"), list) and p["words"]:
                item["words"] = p["words"]
            out.append(item)
        return out

    segments = words_data.get("segments") or []
    if segments:
        grouped = captions.group_segments_into_phrases(segments)
        return [
            {
                "start": round(p["start"], 3),
                "end": round(p["end"], 3),
                "text": p["text"],
                "words": p.get("words") or [],
            }
            for p in grouped
        ]
    return []


def _infer_duration(words_data: dict[str, Any] | None, duration: float | None = None) -> float:
    if duration is not None and duration > 0:
        return round(float(duration), 3)
    raw = _extract_raw_captions(words_data)
    if raw:
        return round(max(item["end"] for item in raw), 3)
    return 0.0


def build_local_edit_plan(
    words_data: dict[str, Any] | None,
    episode_id: str = "episode_01",
    style_name: str = "lesson",
    caption_language: str = captions.DEFAULT_CAPTION_LANGUAGE,
    duration: float | None = None,
    note: str = "GEMINI_API_KEY not configured — used deterministic local planner.",
    hook_text: str = "",
) -> dict[str, Any]:
    """Build deterministic ₹0 local edit plan (rhythmic punch-in zooms every ~8s + raw Whisper captions)."""
    lang = captions.normalize_caption_language(caption_language)
    style_cfg = styles.get_style(style_name)
    total_dur = _infer_duration(words_data, duration=duration)
    raw_caps = _extract_raw_captions(words_data)
    detected_lang = str((words_data or {}).get("detected_language") or "unknown")

    zooms: list[dict[str, Any]] = []
    sfx_cues: list[dict[str, Any]] = []
    scale_cycle = (1.10, 1.12, 1.14)

    if total_dur >= 10.0:
        cursor = 8.0
        idx = 0
        while cursor + 1.5 < total_dur:
            z_end = min(total_dur, cursor + 2.8)
            zooms.append(
                {
                    "start": round(cursor, 3),
                    "end": round(z_end, 3),
                    "scale": scale_cycle[idx % len(scale_cycle)],
                    "reason": "rhythmic punch-in (local planner)",
                }
            )
            sfx_cues.append({"time": round(cursor, 3), "type": "whoosh", "gain_db": -14.0})
            cursor += 8.5
            idx += 1
    elif total_dur >= 3.0:
        z_start = round(total_dur * 0.35, 3)
        z_end = round(min(total_dur, z_start + min(2.0, total_dur * 0.40)), 3)
        if z_end - z_start >= 0.4:
            zooms.append(
                {
                    "start": z_start,
                    "end": z_end,
                    "scale": 1.10,
                    "reason": "subtle punch-in (local planner)",
                }
            )
            sfx_cues.append({"time": z_start, "type": "whoosh", "gain_db": -14.0})

    viral_clips: list[dict[str, Any]] = []
    if total_dur > VIRAL_CLIP_THRESHOLD_SECONDS:
        clip_len = min(45.0, max(30.0, total_dur / 3.0))
        starts = [0.0]
        if total_dur > 140.0:
            starts.append(round(total_dur * 0.35, 1))
        if total_dur > 210.0:
            starts.append(round(max(0.0, total_dur - clip_len - 5.0), 1))
        for idx, s in enumerate(starts[:3], start=1):
            e = min(total_dur, s + clip_len)
            if e - s >= 30.0:
                viral_clips.append(
                    {
                        "start": round(s, 3),
                        "end": round(e, 3),
                        "hook_reason": f"Candidate retention window #{idx} (local fallback)",
                    }
                )

    return {
        "schema_version": "1.0",
        "episode_id": episode_id,
        "style": style_cfg["name"],
        "caption_language": lang,
        "detected_language": detected_lang,
        "duration": total_dur,
        "planner": "local_fallback",
        "model": "deterministic-local",
        "note": note,
        "hook_text": str(hook_text or "").strip()[:42],
        "cleaned_captions": raw_caps,
        "retake_cuts": [],
        "zooms": zooms,
        "visual_cues": [],
        "callouts": [],
        "sfx_cues": sfx_cues,
        "viral_clips": viral_clips,
    }


def sanitize_edit_plan(
    raw_plan: dict[str, Any],
    words_data: dict[str, Any] | None,
    episode_id: str,
    style_name: str,
    caption_language: str,
    duration: float,
    model_name: str,
    note: str | None = None,
) -> dict[str, Any]:
    """Validate and clamp Gemini JSON output into a safe Remotion-ready edit_plan dict."""
    lang = captions.normalize_caption_language(caption_language)
    style_cfg = styles.get_style(style_name)
    detected_lang = str((words_data or {}).get("detected_language") or "unknown")
    fallback_caps = _extract_raw_captions(words_data)
    max_dur = max(0.0, float(duration))

    hook_text = str(raw_plan.get("hook_text") or "").strip()[:42]

    cleaned_caps: list[dict[str, Any]] = []
    for item in raw_plan.get("cleaned_captions") or []:
        if not isinstance(item, dict):
            continue
        text = captions.sanitize_caption_text(str(item.get("text") or ""), caption_language=lang)
        if not text:
            continue
        s = _clamp_time(item.get("start"), max_dur)
        e = _clamp_time(item.get("end"), max_dur) if max_dur > 0 else max(s + 0.08, _safe_float(item.get("end"), s + 0.5))
        if e <= s:
            e = min(max_dur, s + 0.4) if max_dur > s else s + 0.4
        cap_entry: dict[str, Any] = {"start": round(s, 3), "end": round(e, 3), "text": text}
        if isinstance(item.get("words"), list) and item["words"]:
            cap_entry["words"] = item["words"]
        cleaned_caps.append(cap_entry)
    cleaned_caps = captions.clamp_and_sanitize_phrases(
        cleaned_caps if cleaned_caps else fallback_caps,
        caption_language=lang,
    )

    retake_cuts: list[dict[str, Any]] = []
    for item in raw_plan.get("retake_cuts") or []:
        if not isinstance(item, dict):
            continue
        s = _clamp_time(item.get("start"), max_dur)
        e = _clamp_time(item.get("end"), max_dur)
        if e > s + 0.05:
            retake_cuts.append(
                {
                    "start": s,
                    "end": e,
                    "reason": str(item.get("reason") or "retake/filler").strip()[:100],
                }
            )

    zooms: list[dict[str, Any]] = []
    for item in raw_plan.get("zooms") or []:
        if not isinstance(item, dict):
            continue
        s = _clamp_time(item.get("start"), max_dur)
        e = _clamp_time(item.get("end"), max_dur)
        if e <= s + 0.2:
            continue
        scale = max(ZOOM_SCALE_MIN, min(ZOOM_SCALE_MAX, _safe_float(item.get("scale"), 1.12)))
        zooms.append(
            {
                "start": s,
                "end": e,
                "scale": round(scale, 3),
                "reason": str(item.get("reason") or "key point").strip()[:80],
            }
        )

    visual_cues: list[dict[str, Any]] = []
    for item in raw_plan.get("visual_cues") or []:
        if not isinstance(item, dict):
            continue
        prompt = str(item.get("prompt") or "").strip()
        if not prompt:
            continue
        s = _clamp_time(item.get("start"), max_dur)
        e = _clamp_time(item.get("end"), max_dur)
        if e <= s + 0.4:
            continue
        layout = str(item.get("layout") or "split_top").strip().lower()
        if layout not in VALID_LAYOUTS:
            layout = "split_top"
        # Enforce hook clarity: never allow fullscreen overlay during the first 3.0s
        if s < HOOK_CLEAR_SECONDS and layout == "fullscreen":
            layout = "split_top"
        visual_cues.append(
            {
                "start": s,
                "end": e,
                "layout": layout,
                "prompt": prompt[:360],
                "query": str(item.get("query") or prompt[:60]).strip(),
            }
        )

    callouts: list[dict[str, Any]] = []
    for item in raw_plan.get("callouts") or []:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        s = _clamp_time(item.get("start"), max_dur)
        e = _clamp_time(item.get("end"), max_dur)
        if e <= s + 0.3:
            continue
        callouts.append(
            {
                "start": s,
                "end": e,
                "title": title[:36],
                "subtitle": str(item.get("subtitle") or "").strip()[:54],
            }
        )

    sfx_cues: list[dict[str, Any]] = []
    for item in raw_plan.get("sfx_cues") or []:
        if not isinstance(item, dict):
            continue
        sfx_type = str(item.get("type") or "").strip().lower()
        if sfx_type not in VALID_SFX_TYPES:
            continue
        t = _clamp_time(item.get("time", item.get("start", 0.0)), max_dur)
        gain_db = _safe_float(item.get("gain_db"), -14.0)
        gain_db = max(-30.0, min(-6.0, gain_db))
        sfx_cues.append({"time": t, "type": sfx_type, "gain_db": round(gain_db, 1)})

    viral_clips: list[dict[str, Any]] = []
    if max_dur > VIRAL_CLIP_THRESHOLD_SECONDS:
        for item in (raw_plan.get("viral_clips") or [])[:3]:
            if not isinstance(item, dict):
                continue
            s = _clamp_time(item.get("start"), max_dur)
            e = _clamp_time(item.get("end"), max_dur)
            span = e - s
            if 25.0 <= span <= 75.0:
                viral_clips.append(
                    {
                        "start": s,
                        "end": e,
                        "hook_reason": str(item.get("hook_reason") or "High-retention moment").strip()[:140],
                    }
                )

    plan_note = note or f"Planned by Gemini ({model_name}) with bilingual Tamil/English/Tanglish understanding."
    return {
        "schema_version": "1.0",
        "episode_id": episode_id,
        "style": style_cfg["name"],
        "caption_language": lang,
        "detected_language": detected_lang,
        "duration": round(max_dur, 3),
        "planner": "gemini",
        "model": model_name,
        "note": plan_note,
        "hook_text": hook_text,
        "cleaned_captions": cleaned_caps,
        "retake_cuts": retake_cuts,
        "zooms": zooms,
        "visual_cues": visual_cues,
        "callouts": callouts,
        "sfx_cues": sfx_cues,
        "viral_clips": viral_clips,
    }


def _build_gemini_user_prompt(
    words_data: dict[str, Any] | None,
    style_name: str,
    caption_language: str,
    duration: float,
) -> str:
    style_cfg = styles.get_style(style_name)
    detected = str((words_data or {}).get("detected_language") or "unknown")
    transcript_items = _extract_raw_captions(words_data)
    compact_lines = [
        {"start": item["start"], "end": item["end"], "text": item["text"]}
        for item in transcript_items
    ]
    payload = {
        "style_preset": style_cfg["name"],
        "style_description": style_cfg["description"],
        "requested_caption_language": caption_language,
        "whisper_detected_language": detected,
        "video_duration_seconds": round(duration, 3),
        "transcript_phrases": compact_lines,
    }
    return (
        "Analyze this timestamped transcript from a Tamil/English/Tanglish code-switching speaker.\n"
        f"Rewrite cleaned_captions strictly in '{caption_language}' while preserving timestamps and fixing errors.\n"
        "Return strict JSON only:\n"
        + json.dumps(payload, ensure_ascii=False, indent=2)
    )


def list_gemini_models(api_key: str, timeout: int = 30) -> list[dict[str, Any]]:
    """Call GET /v1beta/models once to discover available models for the supplied key."""
    req = urllib.request.Request(
        GEMINI_API_BASE,
        headers={
            "x-goog-api-key": api_key.strip(),
            "User-Agent": "Trading-edit-agent/0.5",
        },
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    models = data.get("models") or []
    return [m for m in models if isinstance(m, dict)]


def select_best_flash_model(
    models: list[dict[str, Any]],
    exclude: set[str] | None = None,
) -> str | None:
    """Pick the newest non-preview flash model supporting generateContent."""
    excluded = {m.strip().lower().removeprefix("models/") for m in (exclude or set()) if m}
    candidates: list[tuple[tuple[tuple[int, int, int], int, int], str]] = []

    for item in models or []:
        raw_name = str(item.get("name") or "").strip()
        if not raw_name:
            continue
        model_id = raw_name.removeprefix("models/").strip()
        lower = model_id.lower()
        if lower in excluded:
            continue
        methods = item.get("supportedGenerationMethods") or []
        if "generateContent" not in methods:
            continue
        if "gemini" not in lower or "flash" not in lower:
            continue
        if any(tok in lower for tok in _EXCLUDED_MODEL_TOKENS):
            continue

        vm = _MODEL_VERSION_RE.search(lower)
        version = (
            int(vm.group(1)) if vm and vm.group(1) else 0,
            int(vm.group(2)) if vm and vm.group(2) else 0,
            int(vm.group(3)) if vm and vm.group(3) else 0,
        )
        non_lite = 0 if "lite" in lower else 1
        candidates.append(((version, non_lite, -len(lower)), model_id))

    if not candidates:
        return None
    candidates.sort(key=lambda pair: pair[0], reverse=True)
    return candidates[0][1]


def call_gemini_director(
    words_data: dict[str, Any] | None,
    api_key: str,
    model: str = DEFAULT_GEMINI_MODEL,
    style_name: str = "lesson",
    caption_language: str = captions.DEFAULT_CAPTION_LANGUAGE,
    duration: float = 0.0,
    timeout: int = 90,
) -> dict[str, Any]:
    """Call Gemini REST API via stdlib urllib.request and return parsed JSON dict."""
    chosen_model = (model or DEFAULT_GEMINI_MODEL).strip() or DEFAULT_GEMINI_MODEL
    url = f"{GEMINI_API_BASE}/{chosen_model}:generateContent"
    user_prompt = _build_gemini_user_prompt(words_data, style_name, caption_language, duration)
    body = {
        "system_instruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "temperature": 0.2,
        },
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": api_key.strip(),
            "User-Agent": "Trading-edit-agent/0.5",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    candidates = data.get("candidates") or []
    if not candidates:
        raise ValueError("Gemini response contained no candidates")
    parts = ((candidates[0].get("content") or {}).get("parts")) or []
    raw_text = "".join(str(p.get("text") or "") for p in parts).strip()
    if not raw_text:
        raise ValueError("Gemini response part text was empty")
    parsed = json.loads(_strip_code_fences(raw_text))
    if not isinstance(parsed, dict):
        raise ValueError("Gemini JSON output was not an object")
    return parsed


def save_edit_plan(edit_plan: dict[str, Any], out_dir: str | Path, episode_id: str) -> Path:
    """Save edit_plan JSON to out/<episode_id>/<episode_id>_edit_plan.json."""
    target = Path(out_dir) / f"{episode_id}_edit_plan.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(edit_plan, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return target


def create_edit_plan(
    words_data: dict[str, Any] | None,
    episode_id: str = "episode_01",
    style_name: str = "lesson",
    caption_language: str = captions.DEFAULT_CAPTION_LANGUAGE,
    duration: float | None = None,
    out_dir: str | Path | None = None,
    env: dict[str, str] | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Run Gemini AI Director with ListModels 404 fallback and non-blocking ₹0 local fallback."""
    environ = os.environ if env is None else env
    lang = captions.normalize_caption_language(caption_language)
    total_dur = _infer_duration(words_data, duration=duration)
    api_key = (environ.get("GEMINI_API_KEY") or "").strip()
    # Explicitly guard against empty env var string (e.g. unset GitHub Actions secret passed as "")
    model_name = (environ.get("GEMINI_MODEL") or DEFAULT_GEMINI_MODEL).strip() or DEFAULT_GEMINI_MODEL

    warnings: list[str] = []
    if dry_run:
        note = (
            f"Dry-run mode — local deterministic plan preview (Gemini model `{model_name}` configured)."
            if api_key
            else "Dry-run mode — no GEMINI_API_KEY set; local deterministic planner preview."
        )
        plan = build_local_edit_plan(
            words_data=words_data,
            episode_id=episode_id,
            style_name=style_name,
            caption_language=lang,
            duration=total_dur,
            note=note,
        )
    elif not api_key:
        note = "GEMINI_API_KEY not set — ran deterministic local planner (rhythmic zooms + raw Whisper captions)."
        warnings.append(f"AI Director: {note}")
        plan = build_local_edit_plan(
            words_data=words_data,
            episode_id=episode_id,
            style_name=style_name,
            caption_language=lang,
            duration=total_dur,
            note=note,
        )
    else:
        plan = None
        last_note = ""
        try:
            raw_json = call_gemini_director(
                words_data=words_data,
                api_key=api_key,
                model=model_name,
                style_name=style_name,
                caption_language=lang,
                duration=total_dur,
            )
            plan = sanitize_edit_plan(
                raw_plan=raw_json,
                words_data=words_data,
                episode_id=episode_id,
                style_name=style_name,
                caption_language=lang,
                duration=total_dur,
                model_name=model_name,
            )
        except urllib.error.HTTPError as exc:
            err_body = _read_http_error_body(exc, api_key=api_key)
            if exc.code == 404:
                retry_note = ""
                try:
                    available_models = list_gemini_models(api_key=api_key)
                    discovered = select_best_flash_model(available_models, exclude={model_name})
                except Exception as list_exc:
                    discovered = None
                    retry_note = f"; ListModels failed: {_redact_secret(str(list_exc)[:120], api_key)}"

                if discovered:
                    try:
                        raw_json = call_gemini_director(
                            words_data=words_data,
                            api_key=api_key,
                            model=discovered,
                            style_name=style_name,
                            caption_language=lang,
                            duration=total_dur,
                        )
                        plan = sanitize_edit_plan(
                            raw_plan=raw_json,
                            words_data=words_data,
                            episode_id=episode_id,
                            style_name=style_name,
                            caption_language=lang,
                            duration=total_dur,
                            model_name=discovered,
                            note=(
                                f"Configured model `{model_name}` returned HTTP 404; "
                                f"auto-discovered and succeeded with `{discovered}`."
                            ),
                        )
                        warnings.append(
                            f"AI Director: `{model_name}` returned HTTP 404; retried successfully with `{discovered}`."
                        )
                    except urllib.error.HTTPError as retry_exc:
                        retry_body = _read_http_error_body(retry_exc, api_key=api_key)
                        last_note = (
                            f"Gemini HTTP 404 on `{model_name}` ({err_body or 'no body'}); "
                            f"retry on `{discovered}` returned HTTP {retry_exc.code} ({retry_body or 'no body'}) — "
                            f"fell back to deterministic local planner."
                        )
                    except Exception as retry_exc:
                        last_note = (
                            f"Gemini HTTP 404 on `{model_name}` ({err_body or 'no body'}); "
                            f"retry on `{discovered}` failed ({_redact_secret(str(retry_exc)[:120], api_key)}) — "
                            f"fell back to deterministic local planner."
                        )
                else:
                    last_note = (
                        f"Gemini HTTP 404 on `{model_name}` ({err_body or 'no body'}) and no alternate "
                        f"flash generateContent model discovered{retry_note} — fell back to deterministic local planner."
                    )
            elif exc.code == 429:
                last_note = (
                    f"Gemini API HTTP 429 (rate-limited) on `{model_name}` ({err_body or 'no body'}) — "
                    f"fell back to deterministic local planner."
                )
            else:
                last_note = (
                    f"Gemini API HTTP {exc.code} on `{model_name}` ({err_body or 'no body'}) — "
                    f"fell back to deterministic local planner."
                )
        except (urllib.error.URLError, OSError, ValueError, KeyError, json.JSONDecodeError, TimeoutError) as exc:
            err_msg = _redact_secret(str(exc)[:140], api_key)
            last_note = f"Gemini API unavailable on `{model_name}` ({err_msg}) — fell back to deterministic local planner."

        if plan is None:
            warnings.append(f"AI Director: {last_note}")
            plan = build_local_edit_plan(
                words_data=words_data,
                episode_id=episode_id,
                style_name=style_name,
                caption_language=lang,
                duration=total_dur,
                note=last_note,
            )

    plan_path: str | None = None
    if out_dir is not None:
        plan_path = str(save_edit_plan(plan, out_dir=out_dir, episode_id=episode_id))

    return {
        "ok": True,
        "edit_plan": plan,
        "edit_plan_path": plan_path,
        "warnings": warnings,
        "blocked": [],
    }

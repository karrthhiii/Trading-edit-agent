"""Bilingual Tamil/English/Tanglish AI Director Brain (Gemini REST via stdlib + local fallback).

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
    {"start": 12.0, "end": 15.0, "layout": "split_top", "prompt": "detailed dark-mode visual prompt matching what was said"}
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
- cleaned_captions: timestamp-aligned phrases strictly inside the audio duration in the requested caption_language:
  * "tanglish": clean, natural Romanized Tamil + English (e.g., "Market open aagumbothu liquidity sweep paarunga").
  * "english": clean natural English translation/subtitles preserving trading acronyms.
  * "tamil": natural Tamil Unicode script preserving English trading acronyms (ICT, SMC, FVG, XAUUSD, SL, TP).
- zooms: scale MUST be between 1.08 and 1.15. Keep durations 2-4 seconds on key points.
- visual_cues: layout MUST be one of "split_top", "pip", or "fullscreen". Match prompts directly to what the speaker actually said (e.g., dark-mode candlestick/SMC chart breakdown, cinematic trading studio, emotional mindset visual). No text clutter or profit numbers.
- callouts: concise pop-up cards (title <= 32 chars, subtitle <= 48 chars).
- sfx_cues: type MUST be one of "whoosh", "pop", or "riser". Align with zooms, visual cues, and callouts.
- viral_clips: ONLY populate (1-3 windows of 30-60s each) if total duration > 90 seconds; otherwise return [].
"""


def _strip_code_fences(text: str) -> str:
    cleaned = text.strip()
    match = re.match(r"^```(?:json)?\s*(.*?)\s*```$", cleaned, flags=re.DOTALL | re.IGNORECASE)
    return match.group(1).strip() if match else cleaned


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
) -> dict[str, Any]:
    """Validate and clamp Gemini JSON output into a safe Remotion-ready edit_plan dict."""
    lang = captions.normalize_caption_language(caption_language)
    style_cfg = styles.get_style(style_name)
    detected_lang = str((words_data or {}).get("detected_language") or "unknown")
    fallback_caps = _extract_raw_captions(words_data)
    max_dur = max(0.0, float(duration))

    cleaned_caps: list[dict[str, Any]] = []
    for item in raw_plan.get("cleaned_captions") or []:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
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
    if not cleaned_caps:
        cleaned_caps = fallback_caps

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

    return {
        "schema_version": "1.0",
        "episode_id": episode_id,
        "style": style_cfg["name"],
        "caption_language": lang,
        "detected_language": detected_lang,
        "duration": round(max_dur, 3),
        "planner": "gemini",
        "model": model_name,
        "note": f"Planned by Gemini ({model_name}) with bilingual Tamil/English/Tanglish understanding.",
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
    chosen_model = (model or DEFAULT_GEMINI_MODEL).strip()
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
            "User-Agent": "Trading-edit-agent/0.4",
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
    """Run Gemini AI Director with non-blocking ₹0 deterministic local fallback."""
    environ = os.environ if env is None else env
    lang = captions.normalize_caption_language(caption_language)
    total_dur = _infer_duration(words_data, duration=duration)
    api_key = environ.get("GEMINI_API_KEY", "").strip()
    model_name = environ.get("GEMINI_MODEL", "").strip() or DEFAULT_GEMINI_MODEL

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
            if exc.code == 429:
                note = "Gemini API HTTP 429 (rate-limited) — fell back to deterministic local planner."
            else:
                note = f"Gemini API HTTP {exc.code} — fell back to deterministic local planner."
            warnings.append(f"AI Director: {note}")
            plan = build_local_edit_plan(
                words_data=words_data,
                episode_id=episode_id,
                style_name=style_name,
                caption_language=lang,
                duration=total_dur,
                note=note,
            )
        except (urllib.error.URLError, OSError, ValueError, KeyError, json.JSONDecodeError, TimeoutError) as exc:
            note = f"Gemini API unavailable ({str(exc)[:120]}) — fell back to deterministic local planner."
            warnings.append(f"AI Director: {note}")
            plan = build_local_edit_plan(
                words_data=words_data,
                episode_id=episode_id,
                style_name=style_name,
                caption_language=lang,
                duration=total_dur,
                note=note,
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

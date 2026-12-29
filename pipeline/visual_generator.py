"""AI visual generator (Cloudflare Workers AI FLUX/SDXL via stdlib + 30fps CFR zoompan motion clips).

Generates dark-mode visual aids matched to `edit_plan.json` `visual_cues` (`split_top`, `pip`, `fullscreen`).
Strictly ₹0 / $0 — skips cleanly without blocking the speaker when credentials are absent.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

CACHE_TTL_SECONDS = 24 * 60 * 60
DEFAULT_CF_FLUX_MODEL = "@cf/black-forest-labs/flux-1-schnell"
DEFAULT_CF_SDXL_MODEL = "@cf/stabilityai/stable-diffusion-xl-base-1.0"
VALID_LAYOUTS = ("split_top", "pip", "fullscreen")
MOTIONS = ("push_in", "pan_right", "pan_left")

STYLE_VISUAL_GUIDES: dict[str, str] = {
    "lesson": "dark-mode minimalist institutional candlestick and SMC chart breakdown, slate navy background, crisp cyan and white geometry",
    "motivational": "cinematic dark trading studio desk at night, subtle amber rim lighting, sharp focus, ambitious disciplined atmosphere",
    "emotional": "moody minimalist dark room aesthetic, soft silver light, calm reflective mindset visual, subtle film grain",
    "update": "modern dark-mode financial briefing graphic aesthetic, sleek cool cyan accents, high contrast clean studio lighting",
    "conversation": "warm ambient studio microphone and minimalist desk aesthetic, soft depth of field, calm educational mood",
}


def _cache_key(prefix: str, value: str) -> str:
    digest = hashlib.sha256(f"{prefix}:{value}".encode("utf-8")).hexdigest()[:16]
    return f"{prefix}_{digest}"


def _even(n: float) -> int:
    val = max(2, int(round(n)))
    return val if val % 2 == 0 else val - 1


def get_layout_dimensions(layout: str, canvas_width: int = 1080, canvas_height: int = 1920) -> tuple[int, int]:
    """Return even (width, height) dimensions for a visual cue layout."""
    mode = (layout or "split_top").strip().lower()
    if mode == "split_top":
        return _even(canvas_width), _even(canvas_height * 0.42)
    if mode == "pip":
        side = min(canvas_width * 0.36, canvas_height * 0.36)
        return _even(side), _even(side)
    return _even(canvas_width), _even(canvas_height)


def build_visual_prompt(raw_prompt: str, style_name: str = "lesson") -> str:
    """Enrich an AI Director visual cue prompt with dark-mode aesthetic & compliance guardrails."""
    base = (raw_prompt or "Minimalist dark-mode financial chart structure").strip()
    guide = STYLE_VISUAL_GUIDES.get((style_name or "lesson").strip().lower(), STYLE_VISUAL_GUIDES["lesson"])
    return (
        f"{base}, {guide}, high resolution, clean composition, "
        "no watermarks, no illegible text clutter, no profit numbers, no currency guarantees"
    )


def generate_cloudflare_image(
    prompt: str,
    account_id: str,
    api_token: str,
    model: str = DEFAULT_CF_FLUX_MODEL,
    cache_dir: str | Path = "tmp/cache",
    ttl_seconds: int = CACHE_TTL_SECONDS,
    timeout: int = 60,
) -> Path | None:
    """Generate a free-tier FLUX or SDXL still via Cloudflare Workers AI REST API (stdlib)."""
    if not account_id or not api_token or not prompt.strip():
        return None

    chosen_model = (model or DEFAULT_CF_FLUX_MODEL).strip()
    cdir = Path(cache_dir)
    cdir.mkdir(parents=True, exist_ok=True)
    img_path = cdir / f"{_cache_key('cf_vis', f'{chosen_model}|{prompt}')}.png"
    if img_path.is_file() and (time.time() - img_path.stat().st_mtime <= ttl_seconds) and img_path.stat().st_size > 0:
        return img_path

    url = f"https://api.cloudflare.com/client/v4/accounts/{account_id.strip()}/ai/run/{chosen_model}"
    body = json.dumps({"prompt": prompt.strip()}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "Authorization": f"Bearer {api_token.strip()}",
            "Content-Type": "application/json",
            "User-Agent": "Trading-edit-agent/0.4",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        ctype = (resp.headers.get("Content-Type") or "").lower()

    if "application/json" in ctype or raw.lstrip().startswith(b"{"):
        data = json.loads(raw.decode("utf-8"))
        b64_img = ((data.get("result") or {}).get("image") or "").strip()
        if not b64_img:
            return None
        img_bytes = base64.b64decode(b64_img)
    else:
        img_bytes = raw

    if not img_bytes:
        return None
    img_path.write_bytes(img_bytes)
    return img_path


def build_motion_clip_cmd(
    image_path: str | Path,
    output_mp4: str | Path,
    duration: float = 3.0,
    width: int = 1080,
    height: int = 1920,
    fps: int = 30,
    motion: str = "push_in",
    layout: str = "fullscreen",
) -> list[str]:
    """Convert a generated still into a smooth 30 fps CFR motion clip via FFmpeg zoompan."""
    dur = max(0.5, float(duration))
    frames = max(1, int(round(dur * fps)))
    target_w, target_h = get_layout_dimensions(layout, canvas_width=width, canvas_height=height)
    up_w, up_h = target_w * 2, target_h * 2

    if motion == "pan_right":
        z_expr = "1.12"
        x_expr = f"(iw-iw/zoom)*min(on/{frames},1)"
        y_expr = "ih/2-(ih/zoom/2)"
    elif motion == "pan_left":
        z_expr = "1.12"
        x_expr = f"(iw-iw/zoom)*(1-min(on/{frames},1))"
        y_expr = "ih/2-(ih/zoom/2)"
    else:
        # Smooth push-in zoom
        z_expr = f"min(1.0+0.12*on/{frames},1.14)"
        x_expr = "iw/2-(iw/zoom/2)"
        y_expr = "ih/2-(ih/zoom/2)"

    vf = (
        f"scale={up_w}:{up_h}:force_original_aspect_ratio=increase,"
        f"crop={up_w}:{up_h},"
        f"zoompan=z='{z_expr}':x='{x_expr}':y='{y_expr}':"
        f"d={frames}:s={target_w}x{target_h}:fps={fps},"
        f"setpts=PTS-STARTPTS,format=yuv420p"
    )
    return [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-loop",
        "1",
        "-i",
        str(image_path),
        "-vf",
        vf,
        "-t",
        f"{dur:.3f}",
        "-fps_mode",
        "cfr",
        "-r",
        str(fps),
        "-an",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "22",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(output_mp4),
    ]


def _run_ffmpeg_cmd(cmd: list[str], timeout: int = 180) -> tuple[bool, str]:
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return False, "ffmpeg is not installed in PATH"
    full_cmd = [ffmpeg_bin, *cmd[1:]]
    try:
        proc = subprocess.run(full_cmd, capture_output=True, text=True, timeout=timeout)
    except Exception as exc:
        return False, str(exc)
    if proc.returncode != 0:
        return False, (proc.stderr or proc.stdout or "Unknown ffmpeg error").strip()[-300:]
    return True, ""


def generate_visuals_from_edit_plan(
    edit_plan: dict[str, Any] | None,
    style_name: str = "lesson",
    width: int = 1080,
    height: int = 1920,
    fps: int = 30,
    cache_dir: str | Path = "tmp/cache",
    work_dir: str | Path = "tmp/ai_visuals",
    env: dict[str, str] | None = None,
    dry_run: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Generate 3s CFR motion clips from edit_plan.json visual_cues via Cloudflare Workers AI."""
    environ = os.environ if env is None else env
    cues = (edit_plan or {}).get("visual_cues") or []
    if not cues:
        return [], []

    cf_account = environ.get("CF_ACCOUNT_ID", "").strip()
    cf_token = environ.get("CF_API_TOKEN", "").strip()
    preferred_model = environ.get("CF_IMAGE_MODEL", "").strip() or DEFAULT_CF_FLUX_MODEL

    wdir = Path(work_dir)
    wdir.mkdir(parents=True, exist_ok=True)
    assets: list[dict[str, Any]] = []
    blocked: list[dict[str, str]] = []

    for idx, cue in enumerate(cues):
        if not isinstance(cue, dict):
            continue
        start = max(0.0, float(cue.get("start", 0.0)))
        end = float(cue.get("end", start + 3.0))
        duration = max(0.5, min(6.0, end - start if end > start else 3.0))
        layout = str(cue.get("layout") or "split_top").strip().lower()
        if layout not in VALID_LAYOUTS:
            layout = "split_top"
        raw_prompt = str(cue.get("prompt") or cue.get("query") or "").strip()
        if not raw_prompt:
            continue
        styled_prompt = build_visual_prompt(raw_prompt, style_name=style_name)
        motion = MOTIONS[idx % len(MOTIONS)]

        entry: dict[str, Any] = {
            "index": idx,
            "start": round(start, 3),
            "duration": round(duration, 3),
            "layout": layout,
            "motion": motion,
            "query": raw_prompt[:60],
            "source_type": "skipped",
            "path": "",
            "license": "Skipped — CF_ACCOUNT_ID/CF_API_TOKEN not configured (no full-screen slate card)",
            "attribution": "",
            "url": "",
            "status": "skipped",
        }

        if not (cf_account and cf_token):
            assets.append(entry)
            continue

        if dry_run:
            entry.update(
                {
                    "source_type": "cloudflare_ai_planned",
                    "license": f"Cloudflare Workers AI ({preferred_model})",
                    "attribution": f"Planned visual: {raw_prompt[:60]}",
                    "status": "planned",
                }
            )
            assets.append(entry)
            continue

        still_path: Path | None = None
        used_model = preferred_model
        models_to_try = [preferred_model]
        if preferred_model != DEFAULT_CF_SDXL_MODEL:
            models_to_try.append(DEFAULT_CF_SDXL_MODEL)

        last_err = ""
        for model_id in models_to_try:
            try:
                still_path = generate_cloudflare_image(
                    prompt=styled_prompt,
                    account_id=cf_account,
                    api_token=cf_token,
                    model=model_id,
                    cache_dir=cache_dir,
                )
                if still_path is not None:
                    used_model = model_id
                    break
            except (urllib.error.URLError, OSError, ValueError, KeyError, TimeoutError) as exc:
                last_err = str(exc)[:200]

        if still_path is None:
            if last_err:
                blocked.append({"stage": f"ai_visual:{idx}", "reason": "Cloudflare AI image failed", "detail": last_err})
            entry["license"] = "Skipped — Cloudflare AI generation unavailable (speaker preserved)"
            assets.append(entry)
            continue

        clip_out = wdir / f"ai_vis_{idx:02d}_{layout}.mp4"
        cmd = build_motion_clip_cmd(
            image_path=still_path,
            output_mp4=clip_out,
            duration=duration,
            width=width,
            height=height,
            fps=fps,
            motion=motion,
            layout=layout,
        )
        ok, err = _run_ffmpeg_cmd(cmd)
        if ok:
            entry.update(
                {
                    "source_type": "cloudflare_ai",
                    "path": str(clip_out),
                    "license": f"Cloudflare Workers AI ({used_model}, free tier)",
                    "attribution": f"AI visual ({layout}/{motion}): {raw_prompt[:60]}",
                    "status": "resolved",
                }
            )
        else:
            blocked.append({"stage": f"ai_visual:{idx}", "reason": "AI visual zoompan failed", "detail": err})
            entry["license"] = "Skipped — zoompan clip render failed (speaker preserved)"

        assets.append(entry)

    return assets, blocked

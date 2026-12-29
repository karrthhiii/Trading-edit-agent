"""Zero-cost B-roll resolver & motion fallback chain.

Priority order:
  (a) Local files in inbox/
  (b) Pixabay free API (PIXABAY_API_KEY, 24h disk cache, local download, prefer 9:16 for shorts)
  (c) Coverr free demo API (COVERR_API_KEY, stock video only)
  (d) Cloudflare Workers AI FLUX still (CF_ACCOUNT_ID + CF_API_TOKEN) + FFmpeg Ken Burns zoompan
  (e) Local FFmpeg clean slate card fallback
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

CACHE_TTL_SECONDS = 24 * 60 * 60  # 24 hours
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", text.strip().lower()).strip("_")
    return slug[:60] or "broll"


def _cache_key(prefix: str, value: str) -> str:
    digest = hashlib.sha256(f"{prefix}:{value}".encode("utf-8")).hexdigest()[:16]
    return f"{prefix}_{digest}"


def _escape_drawtext(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace(":", "\\:")
        .replace("'", "\\'")
        .replace("%", "\\%")
    )


def get_cached_json(cache_path: Path, ttl_seconds: int = CACHE_TTL_SECONDS, now: float | None = None) -> dict[str, Any] | None:
    """Return cached JSON dict if file exists and is within TTL."""
    if not cache_path.is_file():
        return None
    ts = time.time() if now is None else now
    try:
        age = ts - cache_path.stat().st_mtime
        if age > ttl_seconds:
            return None
        data = json.loads(cache_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def save_cached_json(cache_path: Path, payload: dict[str, Any]) -> None:
    """Write JSON cache file safely."""
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def _http_get_json(url: str, headers: dict[str, str] | None = None, timeout: int = 30) -> dict[str, Any]:
    req_headers = {"User-Agent": "Trading-edit-agent/0.2"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _download_file(url: str, dest_path: Path, timeout: int = 60) -> Path:
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "Trading-edit-agent/0.2"})
    with urllib.request.urlopen(req, timeout=timeout) as resp, open(dest_path, "wb") as fh:
        shutil.copyfileobj(resp, fh, length=512 * 1024)
    if not dest_path.exists() or dest_path.stat().st_size == 0:
        raise OSError(f"Downloaded empty asset: {dest_path}")
    return dest_path


def find_local_broll(cue: dict[str, Any], inbox_dir: str | Path = "inbox") -> Path | None:
    """Step (a): Look for matching local video or image file inside inbox/."""
    inbox = Path(inbox_dir)
    if not inbox.is_dir():
        return None

    explicit = str(cue.get("local_file") or "").strip()
    if explicit:
        candidate = Path(explicit)
        if not candidate.is_absolute() and not candidate.exists():
            candidate = inbox / explicit
        if candidate.is_file() and candidate.stat().st_size > 0:
            return candidate

    query = str(cue.get("query") or cue.get("note") or "").strip()
    if not query:
        return None
    slug = _slugify(query)
    for entry in sorted(inbox.iterdir()):
        if not entry.is_file():
            continue
        if entry.suffix.lower() not in (VIDEO_EXTS | IMAGE_EXTS):
            continue
        stem_slug = _slugify(entry.stem)
        if slug in stem_slug or stem_slug.startswith(f"broll_{slug}"):
            return entry
    return None


def select_pixabay_video(payload: dict[str, Any], prefer_vertical: bool = True) -> dict[str, Any] | None:
    """Pick the best Pixabay video hit, preferring 9:16 vertical when requested."""
    hits = payload.get("hits") or []
    candidates: list[tuple[tuple[int, int, int], dict[str, Any]]] = []
    for hit in hits:
        videos = hit.get("videos") or {}
        for tier in ("medium", "large", "small", "tiny"):
            info = videos.get(tier) or {}
            url = str(info.get("url") or "").strip()
            if not url:
                continue
            width = int(info.get("width") or 0)
            height = int(info.get("height") or 0)
            is_vertical = height > width
            orient_score = 1 if (is_vertical == prefer_vertical) else 0
            # Prefer HD (720p-1920p) without huge downloads
            max_dim = max(width, height)
            size_score = 2 if 720 <= max_dim <= 1920 else (1 if max_dim > 0 else 0)
            tier_rank = {"medium": 3, "large": 2, "small": 1, "tiny": 0}.get(tier, 0)
            candidates.append(
                (
                    (orient_score, size_score, tier_rank),
                    {
                        "url": url,
                        "width": width,
                        "height": height,
                        "page_url": str(hit.get("pageURL") or ""),
                        "creator": str(hit.get("user") or "Pixabay contributor"),
                        "id": str(hit.get("id") or ""),
                    },
                )
            )
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates[0][1]


def fetch_pixabay_broll(
    query: str,
    api_key: str,
    cache_dir: str | Path = "tmp/cache",
    prefer_vertical: bool = True,
    ttl_seconds: int = CACHE_TTL_SECONDS,
) -> dict[str, Any] | None:
    """Step (b): Search & locally cache a free stock clip from Pixabay API."""
    if not api_key or not query.strip():
        return None

    cdir = Path(cache_dir)
    orient_tag = "vert" if prefer_vertical else "land"
    json_cache = cdir / f"{_cache_key('pixabay', f'{query}|{orient_tag}')}.json"

    payload = get_cached_json(json_cache, ttl_seconds=ttl_seconds)
    if payload is None:
        params = urllib.parse.urlencode(
            {
                "key": api_key,
                "q": query.strip(),
                "per_page": 5,
                "safesearch": "true",
            }
        )
        url = f"https://pixabay.com/api/videos/?{params}"
        payload = _http_get_json(url)
        save_cached_json(json_cache, payload)

    chosen = select_pixabay_video(payload, prefer_vertical=prefer_vertical)
    if not chosen:
        return None

    video_cache = cdir / f"{_cache_key('pixabay_mp4', chosen['url'])}.mp4"
    if not video_cache.is_file() or (time.time() - video_cache.stat().st_mtime > ttl_seconds):
        _download_file(chosen["url"], video_cache)

    return {
        "source_type": "pixabay",
        "path": str(video_cache),
        "license": "Pixabay Content License (free stock video, downloaded locally)",
        "attribution": f"Pixabay #{chosen['id']} by {chosen['creator']}",
        "url": chosen["page_url"],
    }


def select_coverr_video(payload: dict[str, Any], prefer_vertical: bool = True) -> dict[str, Any] | None:
    """Pick a stock MP4 hit from Coverr free demo API response."""
    hits = payload.get("hits") or payload.get("videos") or []
    best: dict[str, Any] | None = None
    best_score = -1
    for hit in hits:
        urls = hit.get("urls") or {}
        mp4_url = str(urls.get("mp4_download") or urls.get("mp4") or hit.get("url") or "").strip()
        if not mp4_url:
            continue
        width = int(hit.get("width") or 0)
        height = int(hit.get("height") or 0)
        is_vertical = height > width
        score = 1 if (width and height and is_vertical == prefer_vertical) else 0
        if score > best_score:
            best_score = score
            best = {
                "url": mp4_url,
                "id": str(hit.get("id") or ""),
                "title": str(hit.get("title") or "Coverr stock clip"),
                "page_url": str(hit.get("permalink") or "https://coverr.co"),
            }
    return best


def fetch_coverr_broll(
    query: str,
    api_key: str,
    cache_dir: str | Path = "tmp/cache",
    prefer_vertical: bool = True,
    ttl_seconds: int = CACHE_TTL_SECONDS,
) -> dict[str, Any] | None:
    """Step (c): Search & locally cache a free stock clip from Coverr API (never AI endpoints)."""
    if not api_key or not query.strip():
        return None

    cdir = Path(cache_dir)
    json_cache = cdir / f"{_cache_key('coverr', query)}.json"
    payload = get_cached_json(json_cache, ttl_seconds=ttl_seconds)
    if payload is None:
        params = urllib.parse.urlencode({"query": query.strip(), "page_size": 5, "api_key": api_key})
        url = f"https://api.coverr.co/videos?{params}"
        payload = _http_get_json(url, headers={"Authorization": f"Bearer {api_key}"})
        save_cached_json(json_cache, payload)

    chosen = select_coverr_video(payload, prefer_vertical=prefer_vertical)
    if not chosen:
        return None

    video_cache = cdir / f"{_cache_key('coverr_mp4', chosen['url'])}.mp4"
    if not video_cache.is_file() or (time.time() - video_cache.stat().st_mtime > ttl_seconds):
        _download_file(chosen["url"], video_cache)

    return {
        "source_type": "coverr",
        "path": str(video_cache),
        "license": "Coverr Free License (stock video, downloaded locally)",
        "attribution": f"Coverr #{chosen['id']} ({chosen['title']})",
        "url": chosen["page_url"],
    }


def fetch_cloudflare_flux_still(
    prompt: str,
    account_id: str,
    api_token: str,
    cache_dir: str | Path = "tmp/cache",
    ttl_seconds: int = CACHE_TTL_SECONDS,
) -> Path | None:
    """Step (d): Generate a free-tier FLUX.1 still via Cloudflare Workers AI."""
    if not account_id or not api_token or not prompt.strip():
        return None

    cdir = Path(cache_dir)
    cdir.mkdir(parents=True, exist_ok=True)
    img_path = cdir / f"{_cache_key('cf_flux', prompt)}.png"
    if img_path.is_file() and (time.time() - img_path.stat().st_mtime <= ttl_seconds) and img_path.stat().st_size > 0:
        return img_path

    url = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/@cf/black-forest-labs/flux-1-schnell"
    body = json.dumps({"prompt": prompt.strip()}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "Authorization": f"Bearer {api_token}",
            "Content-Type": "application/json",
            "User-Agent": "Trading-edit-agent/0.2",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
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


def build_ken_burns_cmd(
    image_path: str | Path,
    output_mp4: str | Path,
    duration: float = 3.0,
    width: int = 1080,
    height: int = 1920,
    fps: int = 30,
) -> list[str]:
    """Build FFmpeg zoompan command (slow Ken Burns push-in) to animate a still into MP4."""
    dur = max(0.5, float(duration))
    frames = max(1, int(round(dur * fps)))
    vf = (
        f"scale={width * 2}:{height * 2}:force_original_aspect_ratio=increase,"
        f"crop={width * 2}:{height * 2},"
        f"zoompan=z='min(zoom+0.0015,1.15)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
        f"d={frames}:s={width}x{height}:fps={fps},format=yuv420p"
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


def build_slate_card_cmd(
    output_mp4: str | Path,
    label: str,
    duration: float = 3.0,
    width: int = 1080,
    height: int = 1920,
    fps: int = 30,
    font_path: str | None = None,
) -> list[str]:
    """Step (e): Build local FFmpeg clean slate card fallback MP4."""
    dur = max(0.5, float(duration))
    clean_label = (label.strip()[:48] or "EDUCATIONAL CONTEXT").upper()
    filters = [
        f"drawbox=x=iw*0.08:y=ih*0.38:w=iw*0.84:h=ih*0.24:color=0x1e293b@0.92:t=fill",
        f"drawbox=x=iw*0.08:y=ih*0.38:w=iw*0.84:h=6:color=0x38bdf8@0.95:t=fill",
    ]
    if font_path:
        font_esc = _escape_drawtext(font_path)
        text_esc = _escape_drawtext(clean_label)
        filters.append(
            f"drawtext=fontfile='{font_esc}':text='{text_esc}':"
            f"fontcolor=white:fontsize=44:x=(w-text_w)/2:y=(h-text_h)/2"
        )
    return [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-f",
        "lavfi",
        "-i",
        f"color=c=0x0f172a:s={width}x{height}:d={dur:.3f}:r={fps}",
        "-vf",
        ",".join(filters),
        "-an",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "23",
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


def resolve_cue(
    cue: dict[str, Any],
    index: int = 0,
    inbox_dir: str | Path = "inbox",
    cache_dir: str | Path = "tmp/cache",
    work_dir: str | Path = "tmp/broll",
    prefer_vertical: bool = True,
    width: int = 1080,
    height: int = 1920,
    font_path: str | None = None,
    env: dict[str, str] | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Resolve a single broll_cue through the strict zero-cost fallback chain (a)->(e)."""
    environ = os.environ if env is None else env
    start = max(0.0, float(cue.get("start", 0.0)))
    duration = max(0.5, float(cue.get("duration", 3.0)))
    query = str(cue.get("query") or cue.get("note") or "market context").strip()
    prompt = str(cue.get("prompt") or f"Minimal editorial visual of {query}, dark clean background").strip()
    wdir = Path(work_dir)
    wdir.mkdir(parents=True, exist_ok=True)
    blocked: list[dict[str, str]] = []

    base_entry: dict[str, Any] = {
        "index": index,
        "start": start,
        "duration": duration,
        "query": query,
        "source_type": "none",
        "path": "",
        "license": "",
        "attribution": "",
        "url": "",
        "status": "planned" if dry_run else "blocked",
        "blocked": blocked,
    }

    # (a) Local file in inbox/
    local_asset = find_local_broll(cue, inbox_dir=inbox_dir)
    if local_asset is not None:
        if local_asset.suffix.lower() in IMAGE_EXTS and not dry_run:
            clip_out = wdir / f"cue_{index:02d}_local_kb.mp4"
            ok, err = _run_ffmpeg_cmd(build_ken_burns_cmd(local_asset, clip_out, duration, width, height))
            if ok:
                base_entry.update(
                    {
                        "source_type": "local_image_kenburns",
                        "path": str(clip_out),
                        "license": "User-supplied local asset",
                        "attribution": local_asset.name,
                        "status": "resolved",
                    }
                )
                return base_entry
            blocked.append({"stage": f"broll:{index}", "reason": "Local image zoompan failed", "detail": err})
        else:
            base_entry.update(
                {
                    "source_type": "local",
                    "path": str(local_asset),
                    "license": "User-supplied local asset",
                    "attribution": local_asset.name,
                    "status": "planned" if dry_run else "resolved",
                }
            )
            return base_entry

    pixabay_key = environ.get("PIXABAY_API_KEY", "").strip()
    coverr_key = environ.get("COVERR_API_KEY", "").strip()
    cf_account = environ.get("CF_ACCOUNT_ID", "").strip()
    cf_token = environ.get("CF_API_TOKEN", "").strip()

    if dry_run:
        if pixabay_key:
            base_entry.update({"source_type": "pixabay_planned", "license": "Pixabay Content License"})
        elif coverr_key:
            base_entry.update({"source_type": "coverr_planned", "license": "Coverr Free License"})
        elif cf_account and cf_token:
            base_entry.update({"source_type": "cloudflare_flux_planned", "license": "Cloudflare Workers AI FLUX"})
        else:
            base_entry.update({"source_type": "slate_card_planned", "license": "Local FFmpeg slate card"})
        return base_entry

    # (b) Pixabay free API
    if pixabay_key:
        try:
            res = fetch_pixabay_broll(query, pixabay_key, cache_dir=cache_dir, prefer_vertical=prefer_vertical)
            if res:
                base_entry.update(res)
                base_entry["status"] = "resolved"
                return base_entry
        except (urllib.error.URLError, OSError, ValueError, KeyError, TimeoutError) as exc:
            blocked.append({"stage": f"broll:{index}", "reason": "Pixabay fetch failed", "detail": str(exc)[:200]})

    # (c) Coverr free demo API (stock video only)
    if coverr_key:
        try:
            res = fetch_coverr_broll(query, coverr_key, cache_dir=cache_dir, prefer_vertical=prefer_vertical)
            if res:
                base_entry.update(res)
                base_entry["status"] = "resolved"
                return base_entry
        except (urllib.error.URLError, OSError, ValueError, KeyError, TimeoutError) as exc:
            blocked.append({"stage": f"broll:{index}", "reason": "Coverr fetch failed", "detail": str(exc)[:200]})

    # (d) Cloudflare Workers AI FLUX still + Ken Burns zoompan
    if cf_account and cf_token:
        try:
            still_path = fetch_cloudflare_flux_still(prompt, cf_account, cf_token, cache_dir=cache_dir)
            if still_path is not None:
                clip_out = wdir / f"cue_{index:02d}_flux_kb.mp4"
                ok, err = _run_ffmpeg_cmd(build_ken_burns_cmd(still_path, clip_out, duration, width, height))
                if ok:
                    base_entry.update(
                        {
                            "source_type": "cloudflare_flux",
                            "path": str(clip_out),
                            "license": "Cloudflare Workers AI FLUX.1 schnell (free tier)",
                            "attribution": f"Generated still: {prompt[:60]}",
                            "status": "resolved",
                        }
                    )
                    return base_entry
                blocked.append({"stage": f"broll:{index}", "reason": "FLUX zoompan failed", "detail": err})
        except (urllib.error.URLError, OSError, ValueError, KeyError, TimeoutError) as exc:
            blocked.append({"stage": f"broll:{index}", "reason": "Cloudflare FLUX failed", "detail": str(exc)[:200]})

    # (e) Local FFmpeg clean slate card fallback
    slate_out = wdir / f"cue_{index:02d}_slate.mp4"
    ok, err = _run_ffmpeg_cmd(
        build_slate_card_cmd(slate_out, label=query, duration=duration, width=width, height=height, font_path=font_path)
    )
    if ok:
        base_entry.update(
            {
                "source_type": "slate_card",
                "path": str(slate_out),
                "license": "Local FFmpeg generated slate card (fallback)",
                "attribution": "Self-generated fallback card",
                "status": "resolved",
            }
        )
        return base_entry

    blocked.append({"stage": f"broll:{index}", "reason": "Slate card fallback failed", "detail": err})
    return base_entry


def resolve_broll_cues(
    broll_cues: list[dict[str, Any]],
    inbox_dir: str | Path = "inbox",
    cache_dir: str | Path = "tmp/cache",
    work_dir: str | Path = "tmp/broll",
    prefer_vertical: bool = True,
    width: int = 1080,
    height: int = 1920,
    font_path: str | None = None,
    env: dict[str, str] | None = None,
    dry_run: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Resolve all broll_cues and collect non-blocking BLOCKED entries."""
    resolved: list[dict[str, Any]] = []
    all_blocked: list[dict[str, str]] = []
    for idx, cue in enumerate(broll_cues or []):
        if not isinstance(cue, dict):
            continue
        item = resolve_cue(
            cue,
            index=idx,
            inbox_dir=inbox_dir,
            cache_dir=cache_dir,
            work_dir=work_dir,
            prefer_vertical=prefer_vertical,
            width=width,
            height=height,
            font_path=font_path,
            env=env,
            dry_run=dry_run,
        )
        all_blocked.extend(item.pop("blocked", []))
        resolved.append(item)
    return resolved, all_blocked

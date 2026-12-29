"""Media ingestion (local path, Google Drive via gdown, direct URL) and ffprobe inspection."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

DRIVE_FILE_ID_PATTERNS = [
    re.compile(r"/file/d/([a-zA-Z0-9_-]{10,})"),
    re.compile(r"[?&]id=([a-zA-Z0-9_-]{10,})"),
    re.compile(r"/d/([a-zA-Z0-9_-]{10,})"),
]


def is_drive_url(url: str) -> bool:
    """Return True if the URL points to Google Drive."""
    if not url:
        return False
    parsed = urllib.parse.urlparse(url.strip())
    host = parsed.netloc.lower()
    return "drive.google.com" in host or "drive.usercontent.google.com" in host


def extract_drive_file_id(url: str) -> str | None:
    """Extract a Google Drive file ID from common share/download URL formats."""
    if not url or not is_drive_url(url):
        return None
    text = url.strip()
    for pattern in DRIVE_FILE_ID_PATTERNS:
        match = pattern.search(text)
        if match:
            return match.group(1)
    return None


def make_blocked_entry(stage: str, reason: str, detail: str = "") -> dict[str, str]:
    """Create a structured BLOCKED report entry."""
    return {"stage": stage, "reason": reason, "detail": detail}


def _guess_extension(url: str, default: str = ".mp4") -> str:
    parsed = urllib.parse.urlparse(url)
    ext = Path(parsed.path).suffix.lower()
    if ext in {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}:
        return ext
    return default


def download_with_gdown(url: str, output_path: Path) -> dict[str, Any]:
    """Download a Google Drive link using gdown CLI."""
    gdown_bin = shutil.which("gdown")
    if not gdown_bin:
        return {
            "ok": False,
            "path": None,
            "source_type": "gdrive",
            "blocked": [
                make_blocked_entry(
                    "ingest",
                    "gdown is not installed in PATH",
                    "Install with: pip install gdown",
                )
            ],
        }

    file_id = extract_drive_file_id(url)
    target = file_id if file_id else url
    cmd = [gdown_bin, target, "-O", str(output_path)]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    except Exception as exc:
        return {
            "ok": False,
            "path": None,
            "source_type": "gdrive",
            "blocked": [make_blocked_entry("ingest", "gdown execution failed", str(exc))],
        }

    if proc.returncode != 0 or not output_path.exists() or output_path.stat().st_size == 0:
        err = (proc.stderr or proc.stdout or "Empty or missing output file").strip()
        return {
            "ok": False,
            "path": None,
            "source_type": "gdrive",
            "blocked": [make_blocked_entry("ingest", "gdown download failed", err[-400:])],
        }

    try:
        with open(output_path, "rb") as fh:
            head = fh.read(256).lstrip().lower()
    except OSError as exc:
        return {
            "ok": False,
            "path": None,
            "source_type": "gdrive",
            "blocked": [make_blocked_entry("ingest", "Failed to verify downloaded file", str(exc))],
        }

    if head.startswith(b"<html") or head.startswith(b"<!doctype html"):
        output_path.unlink(missing_ok=True)
        return {
            "ok": False,
            "path": None,
            "source_type": "gdrive",
            "blocked": [
                make_blocked_entry(
                    "ingest",
                    "Google Drive link is private—set sharing to 'Anyone with the link (Viewer)' and re-run.",
                    url,
                )
            ],
        }

    return {"ok": True, "path": str(output_path), "source_type": "gdrive", "blocked": []}


def download_direct_url(url: str, output_path: Path) -> dict[str, Any]:
    """Stream a direct HTTP/HTTPS URL into output_path using stdlib urllib."""
    parsed = urllib.parse.urlparse(url.strip())
    if parsed.scheme not in {"http", "https"}:
        return {
            "ok": False,
            "path": None,
            "source_type": "url",
            "blocked": [
                make_blocked_entry("ingest", "Unsupported URL scheme", f"Got scheme '{parsed.scheme}'")
            ],
        }

    req = urllib.request.Request(url.strip(), headers={"User-Agent": "Trading-edit-agent/0.1"})
    try:
        with urllib.request.urlopen(req, timeout=120) as resp, open(output_path, "wb") as fh:
            shutil.copyfileobj(resp, fh, length=1024 * 1024)
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        if output_path.exists():
            output_path.unlink(missing_ok=True)
        return {
            "ok": False,
            "path": None,
            "source_type": "url",
            "blocked": [make_blocked_entry("ingest", "Direct URL download failed", str(exc))],
        }

    if not output_path.exists() or output_path.stat().st_size == 0:
        return {
            "ok": False,
            "path": None,
            "source_type": "url",
            "blocked": [make_blocked_entry("ingest", "Downloaded file is empty", str(output_path))],
        }

    return {"ok": True, "path": str(output_path), "source_type": "url", "blocked": []}


def download_source(video_url: str, tmp_dir: str | Path = "tmp", episode_id: str = "episode") -> dict[str, Any]:
    """Download video_url (Google Drive or direct HTTP/HTTPS) into tmp_dir."""
    dest_dir = Path(tmp_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)

    if is_drive_url(video_url):
        out_path = dest_dir / f"{episode_id}_raw.mp4"
        return download_with_gdown(video_url, out_path)

    ext = _guess_extension(video_url)
    out_path = dest_dir / f"{episode_id}_raw{ext}"
    return download_direct_url(video_url, out_path)


def resolve_input(
    local_path: str = "",
    video_url: str = "",
    tmp_dir: str | Path = "tmp",
    episode_id: str = "episode",
) -> dict[str, Any]:
    """Resolve input media from video_url (preferred) or local_path."""
    if video_url and video_url.strip():
        return download_source(video_url.strip(), tmp_dir=tmp_dir, episode_id=episode_id)

    if local_path and local_path.strip():
        candidate = Path(local_path.strip())
        if candidate.exists() and candidate.is_file() and candidate.stat().st_size > 0:
            return {"ok": True, "path": str(candidate), "source_type": "local", "blocked": []}
        reason = "Local source file missing" if not candidate.exists() else "Local source file empty or invalid"
        return {
            "ok": False,
            "path": None,
            "source_type": "local",
            "blocked": [make_blocked_entry("ingest", reason, str(candidate))],
        }

    return {
        "ok": False,
        "path": None,
        "source_type": "none",
        "blocked": [
            make_blocked_entry("ingest", "No video source provided", "Provide --video-url or --local-path")
        ],
    }


def _parse_fps(rate_str: str | None) -> float:
    if not rate_str or rate_str in {"0/0", "N/A"}:
        return 0.0
    if "/" in rate_str:
        num_s, den_s = rate_str.split("/", 1)
        try:
            num, den = float(num_s), float(den_s)
            return round(num / den, 3) if den else 0.0
        except ValueError:
            return 0.0
    try:
        return round(float(rate_str), 3)
    except ValueError:
        return 0.0


def _extract_rotation(video_stream: dict[str, Any]) -> int:
    tags = video_stream.get("tags") or {}
    if "rotate" in tags:
        try:
            return int(float(tags["rotate"])) % 360
        except ValueError:
            pass
    for item in video_stream.get("side_data_list") or []:
        if "rotation" in item:
            try:
                return int(float(item["rotation"])) % 360
            except ValueError:
                pass
    return 0


def parse_ffprobe_json(data: dict[str, Any]) -> dict[str, Any]:
    """Extract normalized media metadata from parsed ffprobe JSON output."""
    streams = data.get("streams") or []
    fmt = data.get("format") or {}

    video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    if not video_stream:
        return {
            "ok": False,
            "metadata": None,
            "blocked": [make_blocked_entry("probe", "No video stream found in media file")],
        }

    width = int(video_stream.get("width") or 0)
    height = int(video_stream.get("height") or 0)
    fps = _parse_fps(video_stream.get("avg_frame_rate") or video_stream.get("r_frame_rate"))
    rotation = _extract_rotation(video_stream)

    raw_duration = fmt.get("duration") or video_stream.get("duration") or 0
    try:
        duration = round(float(raw_duration), 3)
    except (TypeError, ValueError):
        duration = 0.0

    raw_sr = (audio_stream or {}).get("sample_rate")
    try:
        audio_sample_rate = int(raw_sr) if raw_sr else 0
    except (TypeError, ValueError):
        audio_sample_rate = 0

    metadata = {
        "width": width,
        "height": height,
        "fps": fps,
        "duration": duration,
        "has_audio": audio_stream is not None,
        "rotation": rotation,
        "video_codec": video_stream.get("codec_name", ""),
        "audio_codec": (audio_stream or {}).get("codec_name", ""),
        "audio_sample_rate": audio_sample_rate,
    }
    return {"ok": True, "metadata": metadata, "blocked": []}


def probe_media(media_path: str | Path) -> dict[str, Any]:
    """Run ffprobe on media_path and return resolution, fps, duration, audio presence, rotation."""
    path = Path(media_path)
    if not path.exists():
        return {
            "ok": False,
            "metadata": None,
            "blocked": [make_blocked_entry("probe", "Media file does not exist", str(path))],
        }

    ffprobe_bin = shutil.which("ffprobe")
    if not ffprobe_bin:
        return {
            "ok": False,
            "metadata": None,
            "blocked": [
                make_blocked_entry(
                    "probe",
                    "ffprobe is not installed in PATH",
                    "Install ffmpeg/ffprobe to inspect media metadata",
                )
            ],
        }

    cmd = [
        ffprobe_bin,
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        os.fspath(path),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except Exception as exc:
        return {
            "ok": False,
            "metadata": None,
            "blocked": [make_blocked_entry("probe", "ffprobe execution failed", str(exc))],
        }

    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "Unknown ffprobe error").strip()
        return {
            "ok": False,
            "metadata": None,
            "blocked": [make_blocked_entry("probe", "ffprobe returned non-zero status", err[-300:])],
        }

    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        return {
            "ok": False,
            "metadata": None,
            "blocked": [make_blocked_entry("probe", "Invalid JSON from ffprobe", str(exc))],
        }

    return parse_ffprobe_json(payload)

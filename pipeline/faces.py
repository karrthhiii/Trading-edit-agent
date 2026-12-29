"""Hair-safe 2 fps OpenCV Haar face tracking and crop helpers (graceful fallback without cv2)."""

from __future__ import annotations

import statistics
from pathlib import Path
from typing import Any

HALF_RES_W = 540
HALF_RES_H = 960
SAMPLE_FPS = 2.0
OUTLIER_TOLERANCE = 0.2
HAIR_PAD = 0.09
HAIR_MIN = 0.05
DEFAULT_FACE_CENTER: tuple[float, float] = (0.5, 0.45)


def _even(n: float) -> int:
    val = max(2, int(round(n)))
    return val if val % 2 == 0 else val - 1


def pad_face_box(
    x: float,
    y: float,
    w: float,
    h: float,
    frame_w: float,
    frame_h: float,
    top_pad_ratio: float = 0.12,
    height_scale: float = 1.25,
) -> dict[str, float]:
    """Pad raw Haar face box by 0.12*h on top and 1.25*h total height in normalized [0..1] coords."""
    fw = max(1.0, float(frame_w))
    fh = max(1.0, float(frame_h))
    px = max(0.0, float(x))
    py = max(0.0, float(y) - float(top_pad_ratio) * float(h))
    ph = min(fh - py, float(h) * float(height_scale))
    pw = min(fw - px, float(w))
    return {
        "x": round(px / fw, 4),
        "y": round(py / fh, 4),
        "w": round(pw / fw, 4),
        "h": round(ph / fh, 4),
        "cx": round((px + pw * 0.5) / fw, 4),
        "cy": round((py + ph * 0.5) / fh, 4),
    }


def filter_face_outliers(
    boxes: list[dict[str, float]],
    tolerance: float = OUTLIER_TOLERANCE,
) -> list[dict[str, float]]:
    """Reject detections whose normalized center drifts more than tolerance from the median."""
    if not boxes:
        return []
    med_cx = statistics.median(b["cx"] for b in boxes)
    med_cy = statistics.median(b["cy"] for b in boxes)
    tol = max(0.01, float(tolerance))
    return [
        b
        for b in boxes
        if abs(b["cx"] - med_cx) <= tol and abs(b["cy"] - med_cy) <= tol
    ]


def aggregate_face_boxes(
    found_boxes: list[dict[str, float]],
    tolerance: float = OUTLIER_TOLERANCE,
) -> dict[str, Any]:
    """Aggregate raw per-frame detections using median outlier rejection and >= max(2, n//5) hits."""
    total_found = len(found_boxes)
    if total_found == 0:
        return {
            "ok": False,
            "face_box": None,
            "center": DEFAULT_FACE_CENTER,
            "hits": 0,
            "kept_hits": 0,
            "reason": "no_face_detected",
        }

    kept = filter_face_outliers(found_boxes, tolerance=tolerance)
    min_required = max(2, total_found // 5)
    if len(kept) < min_required:
        return {
            "ok": False,
            "face_box": None,
            "center": DEFAULT_FACE_CENTER,
            "hits": total_found,
            "kept_hits": len(kept),
            "reason": f"insufficient_consistent_hits ({len(kept)}/{min_required})",
        }

    agg = {
        "x": round(statistics.median(b["x"] for b in kept), 4),
        "y": round(statistics.median(b["y"] for b in kept), 4),
        "w": round(statistics.median(b["w"] for b in kept), 4),
        "h": round(statistics.median(b["h"] for b in kept), 4),
        "cx": round(statistics.median(b["cx"] for b in kept), 4),
        "cy": round(statistics.median(b["cy"] for b in kept), 4),
    }
    return {
        "ok": True,
        "face_box": agg,
        "center": (agg["cx"], agg["cy"]),
        "hits": total_found,
        "kept_hits": len(kept),
        "reason": "ok",
    }


def compute_hair_safe_crop_offsets(
    scale: float,
    face_box: dict[str, float] | None = None,
    hair_pad: float = HAIR_PAD,
    hair_min: float = HAIR_MIN,
) -> tuple[float, float]:
    """Return normalized crop anchor ratios (anchor_x, anchor_y in [0..1]) protecting hair headroom."""
    sc = max(1.0, float(scale))
    crop_frac = 1.0 / sc
    slack = max(0.0, 1.0 - crop_frac)
    if slack <= 1e-6 or not face_box:
        return (0.5, 0.45)

    cx = float(face_box.get("cx", 0.5))
    top_y = float(face_box.get("y", 0.2))

    # Horizontal crop top-left normalized in [0, slack]
    crop_x = max(0.0, min(slack, cx - crop_frac * 0.5))

    # Desired vertical top places hair_pad of the zoomed crop height above face_box top_y
    desired_top = top_y - float(hair_pad) * crop_frac
    # Never let headroom above top_y shrink below hair_min * crop_frac when source frame has room
    max_top_for_hair = top_y - float(hair_min) * crop_frac
    crop_y = min(desired_top, max_top_for_hair)
    crop_y = max(0.0, min(slack, crop_y))

    anchor_x = max(0.0, min(1.0, crop_x / slack))
    anchor_y = max(0.0, min(1.0, crop_y / slack))
    return (round(anchor_x, 4), round(anchor_y, 4))


def compute_hair_safe_crop_pixels(
    src_w: int,
    src_h: int,
    scale: float,
    face_box: dict[str, float] | None = None,
    hair_pad: float = HAIR_PAD,
    hair_min: float = HAIR_MIN,
) -> tuple[int, int, int, int]:
    """Compute even-pixel (crop_w, crop_h, crop_x, crop_y) protecting speaker headroom."""
    sc = max(1.0, float(scale))
    cw = min(_even(src_w), _even(src_w / sc))
    ch = min(_even(src_h), _even(src_h / sc))
    ax, ay = compute_hair_safe_crop_offsets(sc, face_box=face_box, hair_pad=hair_pad, hair_min=hair_min)
    cx = int(round((src_w - cw) * ax))
    cy = int(round((src_h - ch) * ay))
    cx = max(0, min(src_w - cw, cx))
    cy = max(0, min(src_h - ch, cy))
    return (cw, ch, cx, cy)


def detect_speaker_face(
    video_path: str | Path,
    sample_fps: float = SAMPLE_FPS,
    half_w: int = HALF_RES_W,
    half_h: int = HALF_RES_H,
) -> dict[str, Any]:
    """Detect median speaker face box at 2 fps half-res via OpenCV Haar cascade (non-blocking)."""
    try:
        import cv2  # type: ignore[import-not-found]
    except ImportError:
        return {
            "ok": False,
            "face_box": None,
            "center": DEFAULT_FACE_CENTER,
            "hits": 0,
            "kept_hits": 0,
            "reason": "opencv_not_installed",
        }

    path = Path(video_path)
    if not path.is_file():
        return {
            "ok": False,
            "face_box": None,
            "center": DEFAULT_FACE_CENTER,
            "hits": 0,
            "kept_hits": 0,
            "reason": "video_missing",
        }

    try:
        cascade_path = str(Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml")
        cascade = cv2.CascadeClassifier(cascade_path)
        if cascade.empty():
            return {
                "ok": False,
                "face_box": None,
                "center": DEFAULT_FACE_CENTER,
                "hits": 0,
                "kept_hits": 0,
                "reason": "haar_cascade_unavailable",
            }

        cap = cv2.VideoCapture(str(path))
        if not cap.isOpened():
            return {
                "ok": False,
                "face_box": None,
                "center": DEFAULT_FACE_CENTER,
                "hits": 0,
                "kept_hits": 0,
                "reason": "capture_open_failed",
            }

        src_fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
        if src_fps <= 0.0:
            src_fps = 30.0
        step = max(1, int(round(src_fps / max(0.5, float(sample_fps)))))

        found_boxes: list[dict[str, float]] = []
        frame_idx = 0
        try:
            while True:
                ok, frame = cap.read()
                if not ok:
                    break
                if frame_idx % step == 0:
                    resized = cv2.resize(frame, (int(half_w), int(half_h)))
                    gray = cv2.cvtColor(resized, cv2.COLOR_BGR2GRAY)
                    dets = cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(48, 48))
                    if len(dets) > 0:
                        # Largest detected face
                        lx, ly, lw, lh = max(dets, key=lambda d: int(d[2]) * int(d[3]))
                        found_boxes.append(pad_face_box(lx, ly, lw, lh, half_w, half_h))
                frame_idx += 1
        finally:
            cap.release()
    except Exception as exc:
        return {
            "ok": False,
            "face_box": None,
            "center": DEFAULT_FACE_CENTER,
            "hits": 0,
            "kept_hits": 0,
            "reason": f"face_track_error:{str(exc)[:100]}",
        }

    return aggregate_face_boxes(found_boxes, tolerance=OUTLIER_TOLERANCE)

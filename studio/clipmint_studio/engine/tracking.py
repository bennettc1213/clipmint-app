"""Face tracking, two-speaker active tracking, webcam-box auto-detection, and gameplay action-zoom finder."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

import cv2
import numpy as np

from ..models import NormalizedBox, TrackPoint, ZoomKeyframe


def _haar_cascade() -> Optional[cv2.CascadeClassifier]:
    try:
        path = cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
        clf = cv2.CascadeClassifier(path)
        return None if clf.empty() else clf
    except Exception:
        return None


def track_faces(
    media_path: str | Path,
    start: float,
    end: float,
    sample_fps: float = 2.0,
    max_samples: int = 120,
) -> list[TrackPoint]:
    """Sample frames in [start, end] and track primary/secondary face positions with mouth-activity heuristic."""
    cap = cv2.VideoCapture(str(media_path))
    if not cap.isOpened():
        return [TrackPoint(t=start, x=0.5, y=0.45, faces=0)]

    clf = _haar_cascade()
    if clf is None:
        cap.release()
        return [TrackPoint(t=start, x=0.5, y=0.45, faces=0)]

    src_fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    duration = max(0.2, end - start)
    step_s = max(1.0 / max(0.25, sample_fps), duration / max(1, max_samples))

    points: list[TrackPoint] = []
    prev_mouth: dict[int, np.ndarray] = {}
    t = start
    last_x, last_y = 0.5, 0.45

    while t <= end:
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(t * src_fps))
        ok, frame = cap.read()
        if not ok or frame is None:
            t += step_s
            continue

        h, w = frame.shape[:2]
        scale = min(1.0, 480.0 / max(1, w))
        small = cv2.resize(frame, (max(1, int(w * scale)), max(1, int(h * scale))))
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        sh, sw = gray.shape

        faces = clf.detectMultiScale(gray, scaleFactor=1.15, minNeighbors=4, minSize=(28, 28))
        face_list = sorted(faces, key=lambda r: r[2] * r[3], reverse=True) if len(faces) > 0 else []

        if not face_list:
            points.append(TrackPoint(t=round(t, 3), x=round(last_x, 4), y=round(last_y, 4), faces=0))
        elif len(face_list) == 1:
            fx, fy, fw, fh = face_list[0]
            cx = (fx + fw * 0.5) / sw
            cy = (fy + fh * 0.46) / sh
            last_x, last_y = 0.65 * last_x + 0.35 * cx, 0.65 * last_y + 0.35 * cy
            points.append(TrackPoint(t=round(t, 3), x=round(last_x, 4), y=round(last_y, 4), faces=1, mouth_active=0))
        else:
            f0, f1 = sorted(face_list[:2], key=lambda r: r[0])
            mouth_scores = []
            for idx, (fx, fy, fw, fh) in enumerate((f0, f1)):
                my1 = min(sh - 1, int(fy + fh * 0.60))
                my2 = min(sh, int(fy + fh * 0.96))
                mx1 = max(0, int(fx + fw * 0.18))
                mx2 = min(sw, int(fx + fw * 0.82))
                roi = cv2.resize(gray[my1:my2, mx1:mx2], (32, 16)) if (my2 > my1 and mx2 > mx1) else np.zeros((16, 32), dtype=np.uint8)
                diff = float(np.mean(np.abs(roi.astype(np.float32) - prev_mouth[idx].astype(np.float32)))) if idx in prev_mouth else 0.0
                prev_mouth[idx] = roi
                mouth_scores.append(diff)
            active = 0 if mouth_scores[0] >= mouth_scores[1] else 1
            x0, y0 = (f0[0] + f0[2] * 0.5) / sw, (f0[1] + f0[3] * 0.46) / sh
            x1, y1 = (f1[0] + f1[2] * 0.5) / sw, (f1[1] + f1[3] * 0.46) / sh
            last_x, last_y = (x0, y0) if active == 0 else (x1, y1)
            points.append(
                TrackPoint(
                    t=round(t, 3),
                    x=round(x0, 4),
                    y=round(y0, 4),
                    x2=round(x1, 4),
                    y2=round(y1, 4),
                    faces=len(face_list),
                    mouth_active=active,
                )
            )
        t += step_s

    cap.release()
    return points or [TrackPoint(t=start, x=0.5, y=0.45, faces=0)]


def detect_webcam_box(media_path: str | Path, start: float, end: float) -> Optional[NormalizedBox]:
    """Detect a persistent corner webcam overlay on gaming/stream videos."""
    cap = cv2.VideoCapture(str(media_path))
    if not cap.isOpened():
        return None
    clf = _haar_cascade()
    if clf is None:
        cap.release()
        return None

    src_fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    hits: list[tuple[float, float, float, float]] = []
    for frac in (0.1, 0.25, 0.45, 0.65, 0.85):
        t = start + (end - start) * frac
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(t * src_fps))
        ok, frame = cap.read()
        if not ok or frame is None:
            continue
        small = cv2.resize(frame, (640, 360))
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        faces = clf.detectMultiScale(gray, scaleFactor=1.15, minNeighbors=4, minSize=(20, 20))
        for fx, fy, fw, fh in faces:
            cx, cy = (fx + fw * 0.5) / 640.0, (fy + fh * 0.5) / 360.0
            # Gaming webcams sit in outer margins and are typically small
            if fw / 640.0 < 0.20 and (cx < 0.30 or cx > 0.70 or cy < 0.30 or cy > 0.70):
                hits.append((cx, cy, fw / 640.0, fh / 360.0))
    cap.release()

    if len(hits) < 2:
        return None
    xs = np.array([h[0] for h in hits])
    ys = np.array([h[1] for h in hits])
    if float(np.std(xs)) > 0.08 or float(np.std(ys)) > 0.08:
        return None
    cx, cy = float(np.median(xs)), float(np.median(ys))
    fw, fh = float(np.median([h[2] for h in hits])), float(np.median([h[3] for h in hits]))
    bw = min(0.36, max(0.18, fw * 2.9))
    bh = min(0.38, max(0.20, fh * 2.4))
    bx = max(0.0, min(1.0 - bw, cx - bw * 0.5))
    by = max(0.0, min(1.0 - bh, cy - bh * 0.45))
    return NormalizedBox(x=round(bx, 4), y=round(by, 4), w=round(bw, 4), h=round(bh, 4))


def find_action_zooms(
    media_path: str | Path,
    start: float,
    end: float,
    cooldown_s: float = 7.0,
    factor: float = 1.28,
    max_zooms: int = 8,
) -> list[ZoomKeyframe]:
    """Find localized high-motion regions (fights/goals/events) ignoring full-frame camera pans and HUD bands."""
    cap = cv2.VideoCapture(str(media_path))
    if not cap.isOpened():
        return []
    src_fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    step_s = 0.25
    prev_gray: Optional[np.ndarray] = None
    candidates: list[tuple[float, float, float, float]] = []

    t = start
    while t <= end:
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(t * src_fps))
        ok, frame = cap.read()
        if not ok or frame is None:
            t += step_s
            continue
        gray = cv2.cvtColor(cv2.resize(frame, (160, 90)), cv2.COLOR_BGR2GRAY).astype(np.float32)
        if prev_gray is not None:
            diff = np.abs(gray - prev_gray)
            global_med = float(np.median(diff))
            # Ignore cuts/flashes/whip-pans where the entire frame jumps
            if global_med < 22.0:
                # Mask HUD top 12% and bottom 16%
                roi = diff[11:76, :]
                local = cv2.GaussianBlur(roi, (15, 15), 0)
                _, max_val, _, max_loc = cv2.minMaxLoc(local)
                concentration = max_val / max(1.0, global_med + 2.0)
                if max_val > 24.0 and concentration > 2.2:
                    ax = max(0.18, min(0.82, max_loc[0] / 160.0))
                    ay = max(0.20, min(0.75, (max_loc[1] + 11) / 90.0))
                    candidates.append((t - start, max_val * concentration, ax, ay))
        prev_gray = gray
        t += step_s
    cap.release()

    candidates.sort(key=lambda c: c[1], reverse=True)
    chosen: list[ZoomKeyframe] = []
    for rel_t, _, ax, ay in candidates:
        if len(chosen) >= max_zooms:
            break
        if any(abs(rel_t - z.start) < cooldown_s for z in chosen):
            continue
        zs = round(max(0.0, rel_t - 0.25), 3)
        ze = round(min(end - start, zs + 2.4), 3)
        if ze > zs + 0.8:
            chosen.append(
                ZoomKeyframe(
                    start=zs,
                    end=ze,
                    factor=factor,
                    aim_x=round(ax, 3),
                    aim_y=round(ay, 3),
                    easing="smooth",
                    source="auto_action",
                )
            )
    return sorted(chosen, key=lambda z: z.start)


def pick_sharpest_frame_time(media_path: str | Path, start: float, end: float, samples: int = 8) -> float:
    """Return timestamp inside [start, end] with highest Laplacian sharpness (good for cover JPG)."""
    cap = cv2.VideoCapture(str(media_path))
    if not cap.isOpened():
        return start + (end - start) * 0.25
    src_fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    best_t = start + (end - start) * 0.25
    best_score = -1.0
    for i in range(samples):
        frac = 0.08 + 0.84 * (i / max(1, samples - 1))
        t = start + (end - start) * frac
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(t * src_fps))
        ok, frame = cap.read()
        if not ok or frame is None:
            continue
        gray = cv2.cvtColor(cv2.resize(frame, (320, 180)), cv2.COLOR_BGR2GRAY)
        score = float(cv2.Laplacian(gray, cv2.CV_64F).var())
        if score > best_score:
            best_score = score
            best_t = t
    cap.release()
    return round(best_t, 3)

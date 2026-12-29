"""Style Matcher: analyze a reference Short/Reel/TikTok for cut cadence, pacing, and color grading."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import cv2
import numpy as np

from .media import analyze_audio_energy, probe_media


def analyze_reference_style(media_path: str | Path) -> dict[str, Any]:
    info = probe_media(media_path)
    cap = cv2.VideoCapture(str(media_path))
    if not cap.isOpened():
        raise RuntimeError(f"Could not open reference video: {media_path}")

    src_fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    sample_step = max(1, int(src_fps * 0.25))

    prev_hist: np.ndarray | None = None
    cuts = 0
    lumas: list[float] = []
    sats: list[float] = []
    contrasts: list[float] = []
    warmths: list[float] = []

    idx = 0
    while idx < min(total_frames or 3600, int(src_fps * 90)):
        cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
        ok, frame = cap.read()
        if not ok or frame is None:
            break
        small = cv2.resize(frame, (160, 90))
        hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
        hist = cv2.calcHist([hsv], [0, 1], None, [16, 16], [0, 180, 0, 256])
        cv2.normalize(hist, hist)
        if prev_hist is not None:
            corr = float(cv2.compareHist(prev_hist, hist, cv2.HISTCMP_CORREL))
            if corr < 0.72:
                cuts += 1
        prev_hist = hist

        luma = hsv[:, :, 2].astype(np.float32) / 255.0
        sat = hsv[:, :, 1].astype(np.float32) / 255.0
        lumas.append(float(np.mean(luma)))
        contrasts.append(float(np.std(luma)))
        sats.append(float(np.mean(sat)))
        b, g, r = cv2.split(small.astype(np.float32))
        warmths.append(float((np.mean(r) - np.mean(b)) / 255.0))
        idx += sample_step
    cap.release()

    dur = max(1.0, min(90.0, info.duration or 15.0))
    cuts_per_min = cuts * (60.0 / dur)
    avg_cut_s = dur / max(1, cuts + 1)

    _, silences = analyze_audio_energy(media_path)
    silence_ratio = sum(b - a for a, b in silences) / max(1.0, info.duration or 1.0)

    mean_luma = float(np.mean(lumas)) if lumas else 0.5
    mean_sat = float(np.mean(sats)) if sats else 0.3
    mean_con = float(np.mean(contrasts)) if contrasts else 0.22
    mean_warm = float(np.mean(warmths)) if warmths else 0.0

    # Derive clean LookOptions patch
    preset = "original"
    if mean_sat < 0.08:
        preset = "noir"
    elif mean_sat > 0.42:
        preset = "vivid"
    elif mean_warm > 0.09:
        preset = "warm"
    elif mean_con > 0.28 and mean_luma < 0.42:
        preset = "moody"
    elif mean_con > 0.25:
        preset = "crisp"

    suggested_patch = {
        "smart_edit": {
            "cut_pauses": silence_ratio < 0.14,
            "auto_punch_ins": avg_cut_s < 4.5,
            "punch_cooldown_s": round(max(3.5, min(10.0, avg_cut_s * 1.6)), 1),
        },
        "look": {
            "preset": preset,
            "brightness": round(max(0.85, min(1.20, 0.90 + mean_luma * 0.22)), 2),
            "contrast": round(max(0.90, min(1.28, 0.90 + mean_con * 0.75)), 2),
            "saturation": round(max(0.75, min(1.45, 0.80 + mean_sat * 1.15)), 2),
            "temperature": round(max(-0.4, min(0.4, mean_warm * 1.8)), 2),
        },
        "target_duration_s": round(info.duration, 1),
    }

    return {
        "metrics": {
            "duration_s": round(info.duration, 1),
            "cuts_detected": cuts,
            "cuts_per_min": round(cuts_per_min, 1),
            "avg_shot_s": round(avg_cut_s, 2),
            "silence_ratio_pct": round(silence_ratio * 100.0, 1),
            "brightness": round(mean_luma, 3),
            "contrast": round(mean_con, 3),
            "saturation": round(mean_sat, 3),
            "warmth": round(mean_warm, 3),
        },
        "suggested_patch": suggested_patch,
        "summary": (
            f"Fast-cut pace ({avg_cut_s:.1f}s/shot)" if avg_cut_s < 3.5 else f"Steady pace ({avg_cut_s:.1f}s/shot)"
        ) + f" · {'Tight audio' if silence_ratio < 0.12 else 'Natural pauses'} · Look: {preset}",
    }

"""Media probing, URL downloads, audio energy/silence analysis, frame extraction, and SRT/VTT import."""
from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Callable, Optional

import numpy as np

from ..models import MediaInfo, TranscriptSegment, WordTiming


def probe_media(path: str | Path) -> MediaInfo:
    p = Path(path)
    info = MediaInfo(path=str(p), filename=p.name, title=p.stem)
    if not p.exists():
        return info
    info.size_bytes = p.stat().st_size
    cmd = [
        "ffprobe", "-v", "error", "-print_format", "json",
        "-show_format", "-show_streams", str(p),
    ]
    try:
        raw = subprocess.check_output(cmd, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, text=True, timeout=20)
        data = json.loads(raw)
    except Exception:
        return info

    fmt = data.get("format", {})
    try:
        info.duration = float(fmt.get("duration") or 0.0)
    except (TypeError, ValueError):
        info.duration = 0.0

    for st in data.get("streams", []):
        ctype = st.get("codec_type")
        if ctype == "video" and not info.codec:
            info.width = int(st.get("width") or 1280)
            info.height = int(st.get("height") or 720)
            info.codec = str(st.get("codec_name") or "")
            fr = st.get("avg_frame_rate") or st.get("r_frame_rate") or "30/1"
            if "/" in fr:
                a, b = fr.split("/", 1)
                try:
                    info.fps = round(float(a) / max(1.0, float(b)), 3)
                except ValueError:
                    info.fps = 30.0
        elif ctype == "audio":
            info.has_audio = True
            info.audio_channels = int(st.get("channels") or 2)
    return info


def resolve_url_metadata(url: str) -> dict[str, Any]:
    ytdlp = shutil.which("yt-dlp")
    if not ytdlp:
        raise RuntimeError("yt-dlp is not installed on this machine.")
    cmd = [ytdlp, "--dump-json", "--no-playlist", "--no-warnings", url]
    raw = subprocess.check_output(cmd, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, text=True, timeout=45)
    j = json.loads(raw.splitlines()[0])
    return {
        "id": j.get("id", ""),
        "title": j.get("title", "Video"),
        "duration": float(j.get("duration") or 0.0),
        "uploader": j.get("uploader", ""),
        "thumbnail": j.get("thumbnail", ""),
        "description": (j.get("description") or "")[:1200],
        "webpage_url": j.get("webpage_url", url),
        "is_live": bool(j.get("is_live")),
        "formats": len(j.get("formats") or []),
    }


def download_audio_first(url: str, out_dir: Path, progress_cb: Optional[Callable[[str, float], None]] = None) -> Path:
    """Fetch only audio stream first so transcription overlaps with full video download."""
    ytdlp = shutil.which("yt-dlp")
    if not ytdlp:
        raise RuntimeError("yt-dlp is not installed.")
    out_dir.mkdir(parents=True, exist_ok=True)
    tmpl = str(out_dir / "source_audio.%(ext)s")
    if progress_cb:
        progress_cb("Fetching audio stream first…", 0.05)
    cmd = [
        ytdlp, "--no-playlist", "-f", "bestaudio/best",
        "-o", tmpl, "--newline", "--no-warnings", url,
    ]
    subprocess.run(cmd, check=True, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=600)
    matches = sorted(out_dir.glob("source_audio.*"))
    if not matches:
        raise RuntimeError("Audio download produced no file.")
    return matches[0]


def download_video(
    url: str,
    out_dir: Path,
    quality: str = "best",
    progress_cb: Optional[Callable[[str, float], None]] = None,
) -> Path:
    ytdlp = shutil.which("yt-dlp")
    if not ytdlp:
        raise RuntimeError("yt-dlp is not installed.")
    out_dir.mkdir(parents=True, exist_ok=True)
    fmt_map = {
        "best": "bv*[vcodec^=avc1][height<=1080]+ba[ext=m4a]/bv*[vcodec^=vp9][height<=1080]+ba/bv*[ext=mp4][height<=1080]+ba[ext=m4a]/bv*+ba/b",
        "1440p": "bv*[vcodec^=avc1][height<=1440]+ba/b[height<=1440]/bv*[height<=1440]+ba/b[height<=1440]/b",
        "720p": "bv*[vcodec^=avc1][height<=720]+ba/b[height<=720]/bv*[height<=720]+ba/b[height<=720]/b",
        "source": "bv*+ba/b",
    }
    fmt = fmt_map.get(quality, fmt_map["best"])
    tmpl = str(out_dir / "%(title).80s [%(id)s].%(ext)s")
    cmd = [
        ytdlp, "--no-playlist", "-f", fmt, "--merge-output-format", "mp4",
        "-o", tmpl, "--newline", "--no-warnings", url,
    ]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=True)
    pct_re = re.compile(r"(\d+(?:\.\d+)?)%")
    assert proc.stdout is not None
    last_pct = -10.0
    for line in proc.stdout:
        if progress_cb:
            m = pct_re.search(line)
            if m:
                val = float(m.group(1))
                if val - last_pct >= 5.0 or val >= 100.0:
                    last_pct = val
                    progress_cb(line.strip()[:120], min(1.0, val / 100.0))
    rc = proc.wait(timeout=1800)
    if rc != 0:
        raise RuntimeError(f"yt-dlp exited with code {rc}")
    mp4s = sorted(out_dir.glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)
    if mp4s:
        return mp4s[0]
    files = sorted([p for p in out_dir.iterdir() if p.is_file() and not p.name.startswith("source_audio")], key=lambda p: p.stat().st_mtime, reverse=True)
    if not files:
        raise RuntimeError("Video download produced no file.")
    return files[0]


def analyze_audio_energy(
    media_path: str | Path,
    sample_rate: int = 16000,
    window_s: float = 0.1,
    silence_db: float = -32.0,
    min_silence_s: float = 0.35,
) -> tuple[list[float], list[tuple[float, float]]]:
    """Decode audio to PCM mono and return normalized RMS curve (0..1) and silence spans."""
    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error",
        "-i", str(media_path),
        "-vn", "-ac", "1", "-ar", str(sample_rate),
        "-f", "s16le", "-",
    ]
    try:
        raw = subprocess.check_output(cmd, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, timeout=300)
    except Exception:
        return [], []
    if not raw:
        return [], []
    samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    win = max(1, int(sample_rate * window_s))
    n = len(samples) // win
    if n == 0:
        return [], []
    frames = samples[: n * win].reshape(n, win)
    rms = np.sqrt(np.mean(frames * frames, axis=1) + 1e-12)
    db = 20.0 * np.log10(np.maximum(rms, 1e-6))

    peak = float(np.percentile(rms, 98)) if n > 10 else float(np.max(rms))
    peak = max(peak, 1e-5)
    norm = np.clip(rms / peak, 0.0, 1.0)

    # Adaptive silence threshold relative to speaking loudness
    speech_db = float(np.percentile(db, 80)) if n > 10 else -18.0
    eff_thresh = min(silence_db, speech_db - 14.0) if speech_db > -50 else silence_db

    silences: list[tuple[float, float]] = []
    start_idx: Optional[int] = None
    for i, val in enumerate(db):
        if val < eff_thresh:
            if start_idx is None:
                start_idx = i
        else:
            if start_idx is not None:
                dur = (i - start_idx) * window_s
                if dur >= min_silence_s:
                    silences.append((round(start_idx * window_s, 3), round(i * window_s, 3)))
                start_idx = None
    if start_idx is not None:
        dur = (n - start_idx) * window_s
        if dur >= min_silence_s:
            silences.append((round(start_idx * window_s, 3), round(n * window_s, 3)))

    # Downsample energy curve to <= 600 points for UI rendering
    step = max(1, len(norm) // 600)
    curve = [round(float(x), 3) for x in norm[::step]]
    return curve, silences


def extract_frame(media_path: str | Path, timestamp: float, out_path: Path, width: int = 640) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-ss", f"{max(0.0, timestamp):.3f}",
        "-i", str(media_path),
        "-frames:v", "1",
        "-vf", f"scale={width}:-2",
        "-q:v", "3",
        str(out_path),
    ]
    subprocess.run(cmd, check=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
    return out_path


def _ts_to_sec(txt: str) -> float:
    clean = txt.strip().replace(",", ".").split()[0]
    parts = [float(x) for x in clean.split(":")]
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    return parts[0]


def spread_words(text: str, s: float, e: float) -> list[WordTiming]:
    tokens = [t for t in text.split() if t.strip()]
    if not tokens:
        return []
    weights = [max(2, len(t) + 1) for t in tokens]
    total = float(sum(weights))
    dur = max(0.05, e - s)
    t = s
    out: list[WordTiming] = []
    for tok, w in zip(tokens, weights):
        wd = dur * (w / total)
        out.append(WordTiming(w=tok, s=round(t, 3), e=round(t + wd, 3)))
        t += wd
    return out


def parse_subtitles(content: str) -> list[TranscriptSegment]:
    """Parse SRT or VTT text into timestamped TranscriptSegments with proportional word timings."""
    out: list[TranscriptSegment] = []
    blocks = re.split(r"\n\s*\n", content.replace("\r\n", "\n").replace("\r", "\n"))
    idx = 0
    for block in blocks:
        lines = [l.strip() for l in block.splitlines() if l.strip()]
        arrow_i = next((i for i, l in enumerate(lines) if "-->" in l), -1)
        if arrow_i < 0:
            continue
        left, right = lines[arrow_i].split("-->", 1)
        text = " ".join(lines[arrow_i + 1 :])
        text = re.sub(r"<[^>]+>", "", text).strip()
        if not text:
            continue
        try:
            s = _ts_to_sec(left)
            e = _ts_to_sec(right)
        except Exception:
            continue
        if e <= s:
            e = s + max(0.5, len(text) * 0.06)
        out.append(TranscriptSegment(id=idx, s=round(s, 3), e=round(e, 3), text=text, words=spread_words(text, s, e)))
        idx += 1
    return out


def export_srt(words: list[WordTiming], max_words: int = 6) -> str:
    if not words:
        return ""
    lines: list[str] = []
    idx = 1
    for i in range(0, len(words), max_words):
        chunk = words[i : i + max_words]
        s = _fmt_srt_time(chunk[0].s)
        e = _fmt_srt_time(max(chunk[-1].e, chunk[0].s + 0.25))
        lines.append(f"{idx}\n{s} --> {e}\n{' '.join(w.w for w in chunk)}\n")
        idx += 1
    return "\n".join(lines)


def export_vtt(words: list[WordTiming], max_words: int = 6) -> str:
    return "WEBVTT\n\n" + export_srt(words, max_words).replace(",", ".")


def _fmt_srt_time(sec: float) -> str:
    sec = max(0.0, sec)
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    ms = int(round((sec - math.floor(sec)) * 1000))
    if ms >= 1000:
        s += 1
        ms -= 1000
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

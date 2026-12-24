"""Audio mastering: voice boost (mid/side game ducking + EQ), music sidechain ducking, SFX synthesizer, 2-pass loudnorm."""
from __future__ import annotations

import json
import re
import subprocess
import wave
from pathlib import Path
from typing import Any, Optional

import numpy as np

from ..models import AudioOptions, LoudnessTarget

LOUDNESS_LUFS: dict[LoudnessTarget, Optional[float]] = {
    "off": None,
    "social_14": -14.0,
    "podcast_16": -16.0,
    "gaming_11": -11.0,
}


def build_voice_filter(level: str, channels: int = 2) -> str:
    """Enhance vocal clarity and optionally pull stereo sides down (games/music sit wide, mic sits center)."""
    if level == "off":
        return "anull"
    chain: list[str] = ["highpass=f=85"]
    if level == "light":
        if channels >= 2:
            # Gentle mid-boost matrix
            chain.append("pan=stereo|c0=0.72*c0+0.28*c1|c1=0.28*c0+0.72*c1")
        chain.append("equalizer=f=2800:t=q:w=1.2:g=2.5")
        chain.append("acompressor=threshold=-20dB:ratio=3:attack=8:release=140:makeup=2")
    elif level == "strong":
        if channels >= 2:
            chain.append("pan=stereo|c0=0.85*c0+0.45*c1|c1=0.45*c0+0.85*c1")
        chain.append("equalizer=f=260:t=q:w=1.0:g=-2.5")
        chain.append("equalizer=f=3000:t=q:w=1.1:g=4.5")
        chain.append("equalizer=f=5500:t=q:w=1.4:g=2.0")
        chain.append("acompressor=threshold=-24dB:ratio=4.5:attack=5:release=120:makeup=4")
    return ",".join(chain)


def measure_loudnorm_stats(audio_path: Path, target_lufs: float = -14.0) -> Optional[dict[str, str]]:
    """First pass of EBU R128 2-pass loudnorm measurement."""
    cmd = [
        "ffmpeg", "-hide_banner", "-nostats",
        "-i", str(audio_path),
        "-af", f"loudnorm=I={target_lufs}:TP=-1.5:LRA=11:print_format=json",
        "-f", "null", "-",
    ]
    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=True, timeout=120)
        out = proc.stdout or ""
        m = re.search(r"\{[\s\S]*?\"input_i\"[\s\S]*?\}", out)
        if not m:
            return None
        return json.loads(m.group(0))
    except Exception:
        return None


def build_loudnorm_filter(target: LoudnessTarget, stats: Optional[dict[str, str]] = None) -> str:
    lufs = LOUDNESS_LUFS.get(target)
    if lufs is None:
        return "anull"
    if stats and all(k in stats for k in ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")):
        return (
            f"loudnorm=I={lufs}:TP=-1.5:LRA=11:"
            f"measured_I={stats['input_i']}:measured_TP={stats['input_tp']}:"
            f"measured_LRA={stats['input_lra']}:measured_thresh={stats['input_thresh']}:"
            f"offset={stats['target_offset']}:linear=true"
        )
    return f"loudnorm=I={lufs}:TP=-1.5:LRA=11"


def synthesize_sfx_wav(kind: str, out_path: Path, sample_rate: int = 44100) -> Path:
    """Synthesize clean, royalty-free sound effects (whoosh, pop, boom, impact, ding) locally with NumPy."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if kind == "whoosh":
        dur = 0.34
        t = np.linspace(0, dur, int(sample_rate * dur), False)
        noise = np.random.default_rng(42).normal(0, 1, len(t))
        # Sweeping simple low-pass envelope
        env = np.sin(np.pi * (t / dur)) ** 1.6
        smooth = np.convolve(noise, np.ones(18) / 18.0, mode="same")
        sig = smooth * env * 0.55
    elif kind == "pop":
        dur = 0.14
        t = np.linspace(0, dur, int(sample_rate * dur), False)
        freq = np.linspace(520, 180, len(t))
        phase = 2 * np.pi * np.cumsum(freq) / sample_rate
        sig = np.sin(phase) * np.exp(-t * 28.0) * 0.65
    elif kind == "boom":
        dur = 0.65
        t = np.linspace(0, dur, int(sample_rate * dur), False)
        freq = 115 * np.exp(-t * 4.2) + 38
        phase = 2 * np.pi * np.cumsum(freq) / sample_rate
        sig = np.sin(phase) * np.exp(-t * 4.5) * 0.80
    elif kind == "impact":
        dur = 0.42
        t = np.linspace(0, dur, int(sample_rate * dur), False)
        rng = np.random.default_rng(7)
        noise = rng.normal(0, 1, len(t)) * np.exp(-t * 14.0) * 0.35
        thump = np.sin(2 * np.pi * (95 * np.exp(-t * 6.0) + 32) * t) * np.exp(-t * 6.5) * 0.65
        sig = noise + thump
    else:  # ding
        dur = 0.45
        t = np.linspace(0, dur, int(sample_rate * dur), False)
        sig = (np.sin(2 * np.pi * 1046 * t) + 0.4 * np.sin(2 * np.pi * 2093 * t)) * np.exp(-t * 7.0) * 0.40

    sig = np.clip(sig, -0.98, 0.98)
    pcm = (sig * 32767.0).astype(np.int16)
    with wave.open(str(out_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return out_path


def find_custom_trigger_sfx(words: list[dict[str, Any]], sounds_dir: Optional[Path]) -> list[dict[str, Any]]:
    """Match spoken words against user audio files inside sounds_dir (e.g. bruh.mp3 -> plays on 'bruh')."""
    if not sounds_dir or not sounds_dir.exists():
        return []
    supported = {".mp3", ".wav", ".m4a", ".ogg", ".flac"}
    library: dict[str, Path] = {}
    for p in sounds_dir.iterdir():
        if p.is_file() and p.suffix.lower() in supported:
            key = re.sub(r"[^a-z0-9 ]", "", p.stem.lower()).strip()
            if key and key not in ("whoosh", "pop", "boom", "impact", "ding"):
                library[key] = p
    if not library:
        return []

    hits: list[dict[str, Any]] = []
    last_t = -999.0
    clean_words = [re.sub(r"[^a-z0-9']", "", str(w.get("w", "")).lower()) for w in words]
    for i, w in enumerate(words):
        t = float(w.get("s", 0.0))
        if t - last_t < 1.2:
            continue
        one = clean_words[i]
        two = f"{one} {clean_words[i+1]}" if i + 1 < len(clean_words) else ""
        matched = library.get(two) or library.get(one)
        if matched:
            hits.append({"kind": "custom", "path": str(matched), "t": round(t, 3)})
            last_t = t
            if len(hits) >= 6:
                break
    return hits


def ensure_sfx_pack(work_dir: Path, cues: list[dict[str, Any]], sfx_mode: str) -> list[dict[str, Any]]:
    if sfx_mode == "off" or not cues:
        return []
    gain = 0.28 if sfx_mode == "subtle" else 0.52
    out: list[dict[str, Any]] = []
    sfx_dir = work_dir / "_sfx"
    for cue in cues:
        if cue.get("kind") == "custom" and cue.get("path"):
            out.append({"path": cue["path"], "t": cue["t"], "gain": gain * 1.1})
        else:
            kind = str(cue.get("kind", "whoosh"))
            wav_p = sfx_dir / f"{kind}.wav"
            if not wav_p.exists():
                synthesize_sfx_wav(kind, wav_p)
            out.append({"path": str(wav_p), "t": cue["t"], "gain": gain})
    return out


def pick_music_track(audio: AudioOptions, music_dir: Optional[Path], seed_t: float) -> Optional[Path]:
    if not audio.music_enabled:
        return None
    if audio.music_path and Path(audio.music_path).exists():
        return Path(audio.music_path)
    if not music_dir or not music_dir.exists():
        return None
    supported = {".mp3", ".wav", ".m4a", ".ogg", ".flac"}
    tracks = sorted([p for p in music_dir.iterdir() if p.is_file() and p.suffix.lower() in supported])
    if not tracks:
        return None
    return tracks[int(abs(seed_t)) % len(tracks)]

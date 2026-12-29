"""Transcription powered by faster-whisper (CUDA fp16 on Colab T4, int8 on CPU) with language lock."""
from __future__ import annotations

import ctypes
import os
import subprocess
from pathlib import Path
from typing import Callable, Optional

import numpy as np

from ..models import TranscriptSegment, WordTiming
from .probe import detect_capabilities

_MODEL_CACHE: dict[tuple[str, str, str], object] = {}
_CUDA_LIBS_PRELOADED = False


def _ensure_cuda_libs_on_path() -> None:
    """Load pip-installed NVIDIA cuBLAS/cuDNN shared libraries into the current process.

    glibc ignores runtime updates to LD_LIBRARY_PATH, so we preload with ctypes.RTLD_GLOBAL
    (essential inside persistent Colab/Jupyter kernels).
    """
    global _CUDA_LIBS_PRELOADED
    if _CUDA_LIBS_PRELOADED:
        return
    dirs: list[Path] = []
    for mod_name in ("nvidia.cublas.lib", "nvidia.cudnn.lib", "nvidia.cuda_runtime.lib"):
        try:
            mod = __import__(mod_name, fromlist=["__path__", "__file__"])
            if getattr(mod, "__file__", None):
                dirs.append(Path(mod.__file__).parent)
            for mp in list(getattr(mod, "__path__", []) or []):
                p = Path(mp)
                if p.exists() and p not in dirs:
                    dirs.append(p)
        except Exception:
            pass
    if dirs:
        cur = os.environ.get("LD_LIBRARY_PATH", "")
        extra = ":".join(str(p) for p in dirs if str(p) not in cur)
        if extra:
            os.environ["LD_LIBRARY_PATH"] = f"{extra}:{cur}" if cur else extra
        # On Colab/root Linux, register with ldconfig so C++ dlopen("libcublas.so.12") always resolves
        try:
            conf = Path("/etc/ld.so.conf.d/clipmint_cuda.conf")
            conf.write_text("\n".join(str(p) for p in dirs) + "\n", encoding="utf-8")
            subprocess.run(["ldconfig"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
        except Exception:
            pass
        for d in dirs:
            if not d.exists():
                continue
            for pattern in ("libcudart.so*", "libcublasLt.so*", "libcublas.so*", "libcudnn*.so*"):
                for so in sorted(d.glob(pattern)):
                    if so.is_file():
                        try:
                            ctypes.CDLL(str(so), mode=ctypes.RTLD_GLOBAL)
                        except OSError:
                            pass
    _CUDA_LIBS_PRELOADED = True


def _decode_audio_ffmpeg(media_path: str | Path, sample_rate: int = 16000) -> np.ndarray:
    """Decode any audio/video container to 16 kHz mono float32 PCM via ffmpeg.

    Bypasses faster-whisper's PyAV `av.open(..., metadata_errors='ignore')` call,
    which crashes on newer PyAV wheels (e.g. Python 3.13 Colab runtimes).
    """
    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error",
        "-i", str(media_path),
        "-vn", "-ac", "1", "-ar", str(sample_rate),
        "-f", "s16le", "-",
    ]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, timeout=600)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg audio decode failed: {(proc.stderr or b'').decode('utf-8', 'ignore')[-300:]}")
    if not proc.stdout:
        return np.zeros(0, dtype=np.float32)
    return np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0





def transcribe_media(
    media_path: str | Path,
    language: str = "en",
    model_size: str = "large-v3-turbo",
    device: str = "auto",
    progress_cb: Optional[Callable[[str, float], None]] = None,
) -> tuple[list[TranscriptSegment], str]:
    """Transcribe audio/video into word-timestamped segments.

    Returns (segments, detected_language).
    Locks language to user choice unless `language == "auto"`.
    """
    _ensure_cuda_libs_on_path()
    from faster_whisper import WhisperModel  # type: ignore

    caps = detect_capabilities()
    if device == "auto":
        use_cuda = bool(caps.get("cuda_whisper"))
        dev = "cuda" if use_cuda else "cpu"
    else:
        dev = device
    compute = "float16" if dev == "cuda" else "int8"

    # Friendly default model sizing on CPU vs GPU
    effective_model = model_size
    if dev == "cpu" and model_size in ("large-v3-turbo", "large-v3", "distil-large-v3"):
        effective_model = "small"

    key = (effective_model, dev, compute)
    if key not in _MODEL_CACHE:
        if progress_cb:
            progress_cb(f"Loading Whisper {effective_model} on {dev} ({compute})…", 0.05)
        _MODEL_CACHE[key] = WhisperModel(effective_model, device=dev, compute_type=compute)
    model = _MODEL_CACHE[key]

    lang_arg = None if (not language or language == "auto") else language
    beam = 5 if dev == "cuda" else 1
    if progress_cb:
        progress_cb(f"Decoding audio stream via FFmpeg (16 kHz mono)…", 0.08)
    audio_np = _decode_audio_ffmpeg(media_path, sample_rate=16000)
    if audio_np.size == 0:
        return [], lang_arg or "en"

    if progress_cb:
        progress_cb(f"Transcribing ({effective_model} · {dev} · lang={lang_arg or 'auto'})…", 0.1)

    seg_iter, info = model.transcribe(  # type: ignore[attr-defined]
        audio_np,
        language=lang_arg,
        word_timestamps=True,
        vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 400, "speech_pad_ms": 180},
        beam_size=beam,
    )
    total_dur = max(1.0, float(getattr(info, "duration", 1.0) or 1.0))
    detected_lang = str(getattr(info, "language", lang_arg or "en") or "en")

    segments: list[TranscriptSegment] = []
    for idx, sg in enumerate(seg_iter):
        words = [
            WordTiming(
                w=str(w.word).strip(),
                s=round(float(w.start), 3),
                e=round(max(float(w.end), float(w.start) + 0.02), 3),
                prob=round(float(getattr(w, "probability", 1.0) or 1.0), 3),
            )
            for w in (getattr(sg, "words", None) or [])
            if str(w.word).strip()
        ]
        txt = str(sg.text).strip()
        if not txt:
            continue
        segments.append(
            TranscriptSegment(
                id=idx,
                s=round(float(sg.start), 3),
                e=round(max(float(sg.end), float(sg.start) + 0.05), 3),
                text=txt,
                words=words,
            )
        )
        if progress_cb:
            progress_cb(f"Transcribed {sg.end:.0f}s / {total_dur:.0f}s", min(0.99, 0.1 + 0.89 * (float(sg.end) / total_dur)))
    return segments, detected_lang

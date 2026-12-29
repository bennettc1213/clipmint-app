"""Hardware, FFmpeg, encoder, filter, and accelerator capability detection."""
from __future__ import annotations

import shutil
import subprocess
from functools import lru_cache
from typing import Any


def _run_text(cmd: list[str], timeout: float = 8.0) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            text=True,
            timeout=timeout,
            check=False,
        )
        return proc.returncode, proc.stdout or ""
    except Exception:
        return -1, ""


def _test_nvenc_runtime(codec: str = "h264_nvenc") -> bool:
    """Verify NVENC actually initializes on hardware, not merely compiled into ffmpeg."""
    if not shutil.which("ffmpeg"):
        return False
    code, _ = _run_text(
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "color=c=black:s=256x256:d=0.1",
            "-frames:v", "1", "-c:v", codec, "-f", "null", "-",
        ],
        timeout=10.0,
    )
    return code == 0


@lru_cache(maxsize=1)
def detect_capabilities(force_refresh: bool = False) -> dict[str, Any]:
    if force_refresh:
        detect_capabilities.cache_clear()
    ffmpeg_bin = shutil.which("ffmpeg")
    ffprobe_bin = shutil.which("ffprobe")
    ytdlp_bin = shutil.which("yt-dlp")

    encoders: set[str] = set()
    filters: set[str] = set()
    hwaccels: set[str] = set()
    ffmpeg_version = ""

    if ffmpeg_bin:
        _, ver = _run_text([ffmpeg_bin, "-version"])
        ffmpeg_version = ver.splitlines()[0] if ver else ""
        _, enc = _run_text([ffmpeg_bin, "-hide_banner", "-encoders"])
        for line in enc.splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[0].startswith(("V", "A")):
                encoders.add(parts[1])
        _, flt = _run_text([ffmpeg_bin, "-hide_banner", "-filters"])
        for line in flt.splitlines():
            parts = line.split()
            if len(parts) >= 2 and "->" in (parts[2] if len(parts) > 2 else ""):
                filters.add(parts[1])
        _, hw = _run_text([ffmpeg_bin, "-hide_banner", "-hwaccels"])
        for line in hw.splitlines()[1:]:
            val = line.strip()
            if val:
                hwaccels.add(val)

    gpu_name = ""
    gpu_vram_mb = 0
    if shutil.which("nvidia-smi"):
        code, out = _run_text(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            timeout=6.0,
        )
        if code == 0 and out.strip():
            first = out.strip().splitlines()[0].split(",")
            gpu_name = first[0].strip()
            if len(first) > 1:
                try:
                    gpu_vram_mb = int(float(first[1].strip()))
                except ValueError:
                    gpu_vram_mb = 0

    h264_nvenc_ok = bool(gpu_name) and ("h264_nvenc" in encoders) and _test_nvenc_runtime("h264_nvenc")
    hevc_nvenc_ok = bool(gpu_name) and ("hevc_nvenc" in encoders) and _test_nvenc_runtime("hevc_nvenc")

    has_faster_whisper = False
    try:
        import faster_whisper  # noqa: F401
        has_faster_whisper = True
    except Exception:
        pass

    has_ytdlp_py = False
    try:
        import yt_dlp  # noqa: F401
        has_ytdlp_py = True
    except Exception:
        pass

    has_cuda_whisper = False
    if gpu_name and has_faster_whisper:
        try:
            import ctranslate2
            has_cuda_whisper = ctranslate2.get_cuda_device_count() > 0
        except Exception:
            has_cuda_whisper = False

    return {
        "ffmpeg": bool(ffmpeg_bin),
        "ffmpeg_version": ffmpeg_version,
        "ffprobe": bool(ffprobe_bin),
        "yt_dlp": bool(ytdlp_bin or has_ytdlp_py),
        "faster_whisper": has_faster_whisper,
        "cuda_whisper": has_cuda_whisper,
        "gpu_name": gpu_name,
        "gpu_vram_mb": gpu_vram_mb,
        "h264_nvenc": h264_nvenc_ok,
        "hevc_nvenc": hevc_nvenc_ok,
        "libx264": "libx264" in encoders,
        "libx265": "libx265" in encoders,
        "cuda_hwaccel": bool(gpu_name) and ("cuda" in hwaccels),
        "libass": "ass" in filters or "subtitles" in filters,
        "drawtext": "drawtext" in filters,
        "loudnorm": "loudnorm" in filters,
        "sidechaincompress": "sidechaincompress" in filters,
    }


def refresh_capabilities() -> dict[str, Any]:
    detect_capabilities.cache_clear()
    return detect_capabilities()

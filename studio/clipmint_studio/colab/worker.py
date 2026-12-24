"""Self-contained Google Colab T4 / L4 / A100 GPU Worker executed inside `/content/clipmint_work/`.

Emits structured `@@CLIPMINT@@{...}` JSON progress lines consumed live by ColabManager -> FastAPI SSE.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import traceback
import zipfile
from pathlib import Path
from typing import Any

MARKER = "@@CLIPMINT@@"
WORK_DIR = Path("/content/clipmint_work")
OUT_DIR = WORK_DIR / "outputs"
CODE_DIR = WORK_DIR / "code"


def emit(message: str, progress: float = 0.0, stage: str = "colab", evt_type: str = "progress", data: dict[str, Any] | None = None) -> None:
    payload = {
        "type": evt_type,
        "stage": stage,
        "progress": round(float(progress), 4),
        "message": message,
        "data": data or {},
    }
    print(f"{MARKER}{json.dumps(payload)}", flush=True)


def _install_deps_once(need_whisper: bool, need_ytdlp: bool) -> None:
    sentinel = WORK_DIR / ".deps_ready_v1"
    pkgs: list[str] = []
    if not sentinel.exists():
        pkgs += ["pydantic>=2.7", "pillow>=10.0", "numpy", "opencv-python-headless", "scipy"]
    if need_ytdlp and not shutil.which("yt-dlp"):
        pkgs.append("yt-dlp")
    if need_whisper:
        try:
            import faster_whisper  # noqa: F401
        except Exception:
            pkgs += ["faster-whisper>=1.1", "nvidia-cublas-cu12", "nvidia-cudnn-cu12"]

    if pkgs:
        emit(f"Installing GPU packages on Colab VM: {', '.join(pkgs)}…", 0.08, stage="setup")
        pip_cmd = ["uv", "pip", "install", "--system", *pkgs] if shutil.which("uv") else [sys.executable, "-m", "pip", "install", "-q", *pkgs]
        subprocess.run(pip_cmd, check=True)
        sentinel.parent.mkdir(parents=True, exist_ok=True)
        sentinel.write_text("ok", encoding="utf-8")


def _zip_outputs(target_zip: Path) -> Path:
    if target_zip.exists():
        target_zip.unlink()
    with zipfile.ZipFile(target_zip, "w", compression=zipfile.ZIP_STORED) as zf:
        for p in OUT_DIR.rglob("*"):
            if p.is_file() and ".work_" not in p.parts:
                zf.write(p, arcname=str(p.relative_to(OUT_DIR)))
    return target_zip


def run_job(spec_path: str) -> None:
    try:
        WORK_DIR.mkdir(parents=True, exist_ok=True)
        if OUT_DIR.exists():
            shutil.rmtree(OUT_DIR)
        OUT_DIR.mkdir(parents=True, exist_ok=True)

        spec = json.loads(Path(spec_path).read_text(encoding="utf-8"))
        action = spec.get("action", "render")
        need_whisper = action in ("analyze", "transcribe")
        need_ytdlp = bool(spec.get("source_url"))

        _install_deps_once(need_whisper=need_whisper, need_ytdlp=need_ytdlp)

        if str(CODE_DIR) not in sys.path:
            sys.path.insert(0, str(CODE_DIR))

        from clipmint_studio.engine.media import analyze_audio_energy, download_video, probe_media
        from clipmint_studio.engine.probe import detect_capabilities
        from clipmint_studio.engine.renderer import render_clip
        from clipmint_studio.engine.tracking import detect_webcam_box, find_action_zooms, track_faces
        from clipmint_studio.engine.transcribe import transcribe_media
        from clipmint_studio.models import ClipRecipe, NvencConfig, WordTiming

        caps = detect_capabilities(force_refresh=True)
        emit(
            f"GPU Ready: {caps.get('gpu_name') or 'CPU'} ({caps.get('gpu_vram_mb', 0)} MB VRAM) · NVENC H.264={caps.get('h264_nvenc')} HEVC={caps.get('hevc_nvenc')}",
            0.14,
            stage="probe",
            data={"caps": caps},
        )

        # Acquire source media (datacenter yt-dlp download with warm-VM cache, OR uploaded file)
        src_path: Path
        if spec.get("source_url"):
            dl_dir = WORK_DIR / "downloads"
            dl_dir.mkdir(parents=True, exist_ok=True)
            url_map_file = dl_dir / ".url_cache.json"
            url_cache: dict[str, str] = {}
            if url_map_file.exists():
                try:
                    url_cache = json.loads(url_map_file.read_text(encoding="utf-8"))
                except Exception:
                    url_cache = {}
            cached = url_cache.get(spec["source_url"])
            if cached and Path(cached).exists():
                src_path = Path(cached)
                emit(f"Reusing cached source on Colab VM: {src_path.name}", 0.25, stage="download")
            else:
                emit(f"Downloading source on Colab datacenter network ({spec['source_url'][:60]}…)…", 0.18, stage="download")
                src_path = download_video(
                    spec["source_url"],
                    dl_dir,
                    quality=spec.get("download_quality", "best"),
                    progress_cb=lambda m, p: emit(m, 0.18 + p * 0.22, stage="download"),
                )
                url_cache[spec["source_url"]] = str(src_path)
                url_map_file.write_text(json.dumps(url_cache), encoding="utf-8")
        else:
            fname = str(spec["source_filename"])
            src_path = Path("/content") / fname
            if not src_path.exists():
                src_path = WORK_DIR / fname
            if not src_path.exists():
                raise FileNotFoundError(f"Uploaded source file missing on Colab VM: {fname}")

        info = probe_media(src_path)
        result_payload: dict[str, Any] = {"caps": caps, "media": info.model_dump()}

        if action in ("analyze", "transcribe"):
            emit("Analyzing audio energy & silences…", 0.42, stage="audio")
            energy_curve, silences = analyze_audio_energy(src_path)
            nv_model = spec.get("nvenc", {}).get("whisper_model", "large-v3-turbo")
            segs, det_lang = transcribe_media(
                src_path,
                language=spec.get("language", "en"),
                model_size=nv_model,
                device="cuda" if caps.get("cuda_whisper") else "cpu",
                progress_cb=lambda m, p: emit(m, 0.48 + p * 0.42, stage="transcribe"),
            )
            result_payload["transcript"] = [s.model_dump() for s in segs]
            result_payload["detected_language"] = det_lang
            result_payload["energy_curve"] = energy_curve
            result_payload["silences"] = silences
            (OUT_DIR / "result.json").write_text(json.dumps(result_payload), encoding="utf-8")

        elif action == "render":
            nvenc = NvencConfig.model_validate(spec.get("nvenc") or {})
            quality = spec.get("quality", "t4_ultra")
            all_words = [WordTiming.model_validate(w) for w in (spec.get("all_words") or [])]
            silences = [tuple(x) for x in (spec.get("silences") or [])]
            energy_curve = spec.get("energy_curve") or []
            clips_raw = spec.get("clips") or []
            rendered: list[dict[str, Any]] = []

            for i, c_raw in enumerate(clips_raw):
                clip = ClipRecipe.model_validate(c_raw)
                base_p = 0.25 + 0.68 * (i / max(1, len(clips_raw)))
                span_p = 0.68 / max(1, len(clips_raw))

                # On T4 GPU, refresh face tracking / webcam / action zooms if requested
                if spec.get("run_tracking", True) and not clip.track_points:
                    emit(f"[{i+1}/{len(clips_raw)}] Tracking faces/speakers for '{clip.title}'…", base_p, stage="track")
                    clip.track_points = track_faces(src_path, clip.start, clip.end)
                    if clip.frame.layout in ("auto", "stacked") and clip.frame.webcam_box is None:
                        clip.frame.webcam_box = detect_webcam_box(src_path, clip.start, clip.end)
                if clip.smart_edit.action_zooms and not any(z.source == "auto_action" for z in clip.zooms):
                    clip.zooms.extend(find_action_zooms(src_path, clip.start, clip.end))

                emit(f"[{i+1}/{len(clips_raw)}] Rendering '{clip.title}' with NVENC {nvenc.preset}…", base_p + span_p * 0.1, stage="render")
                res = render_clip(
                    source_path=src_path,
                    clip=clip,
                    all_words=all_words,
                    output_dir=OUT_DIR,
                    silences=silences,
                    energy_curve=energy_curve,
                    nvenc=nvenc,
                    quality=quality,
                    prefer_gpu=bool(caps.get("h264_nvenc")),
                    progress_cb=lambda m, p, bp=base_p, sp=span_p: emit(m, bp + sp * (0.1 + 0.88 * p), stage="render"),
                )
                rendered.append({
                    "clip_id": clip.id,
                    "mp4_name": Path(res["output_mp4"]).name,
                    "cover_name": Path(res["cover_jpg"]).name if res.get("cover_jpg") else None,
                    "srt_name": Path(res["srt_path"]).name,
                    "ass_name": Path(res["ass_path"]).name,
                    "stats": res["stats"],
                    "track_points": [tp.model_dump() for tp in clip.track_points],
                    "webcam_box": clip.frame.webcam_box.model_dump() if clip.frame.webcam_box else None,
                })

            result_payload["rendered"] = rendered
            (OUT_DIR / "result.json").write_text(json.dumps(result_payload), encoding="utf-8")

        out_zip = _zip_outputs(WORK_DIR / "outputs.zip")
        result_payload["output_zip"] = str(out_zip)
        emit("Colab GPU job complete!", 1.0, stage="done", evt_type="result", data={"output_zip": str(out_zip), "count": len(result_payload.get("rendered", []))})

    except Exception as exc:
        emit(f"Worker error: {exc}\n{traceback.format_exc()[-600:]}", 0.0, stage="error", evt_type="error")
        raise


if __name__ == "__main__":
    if len(sys.argv) > 1:
        run_job(sys.argv[1])

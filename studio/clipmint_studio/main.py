"""ClipMint Studio FastAPI server: REST API, SSE live events, media streaming, and Studio UI host."""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import time
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .ai.coach_seo import review_clip_with_ai, translate_clip_words
from .ai.prompt_parser import parse_plain_prompt
from .ai.providers import (
    PROVIDER_META,
    active_ai_summary,
    classify_api_key,
    detect_antigravity_status,
    extract_json_payload,
    list_provider_models,
)
from .ai.ranker import build_handoff_prompt, compute_grade, find_viral_clips, weighted_score
from .colab.manager import COLAB
from .config import (
    ASSETS_DIR,
    DOWNLOADS_DIR,
    ROOT_DIR,
    UPLOADS_DIR,
    load_settings,
    profile_assets_dir,
    public_settings_dict,
    save_settings,
)
from .engine.captions import CAPTION_PRESETS, build_ass_subtitles
from .engine.edit_plan import build_edit_plan, extract_clip_words
from .engine.media import (
    analyze_audio_energy,
    download_video,
    export_srt,
    export_vtt,
    parse_subtitles,
    probe_media,
    resolve_url_metadata,
)
from .engine.probe import detect_capabilities, refresh_capabilities
from .engine.renderer import LOOK_PRESETS, render_clip
from .engine.style_match import analyze_reference_style
from .engine.tracking import detect_webcam_box, find_action_zooms, track_faces
from .engine.transcribe import transcribe_media
from .integrations.stock_broll import download_broll_asset, search_stock_broll
from .jobs import JOBS, JobController
from .models import (
    BrandKit,
    ChannelProfile,
    ClipRecipe,
    NormalizedBox,
    PostPlanItem,
    Project,
    QualityPreset,
    Scorecard,
    TranscriptSegment,
    VideoPiece,
    WordTiming,
)
from .storage import (
    delete_project,
    disk_usage_summary,
    flatten_words,
    list_profile_assets,
    list_projects,
    load_post_plan,
    load_project,
    project_outputs_dir,
    save_post_plan,
    save_project,
)

WEB_DIR = Path(__file__).parent / "web"


@asynccontextmanager
async def lifespan(app: FastAPI):
    JOBS.bind_loop(asyncio.get_running_loop())
    yield


app = FastAPI(title="ClipMint Studio", version="2.0.0", lifespan=lifespan)


# --- Health, System, Settings -------------------------------------------------

@app.get("/api/system")
async def get_system(refresh: bool = False) -> dict[str, Any]:
    caps = refresh_capabilities() if refresh else detect_capabilities()
    return {
        "local": caps,
        "ai": active_ai_summary(),
        "colab": COLAB.probe_status(),
        "disk": disk_usage_summary(),
        "providers_meta": PROVIDER_META,
        "caption_presets": CAPTION_PRESETS,
        "look_presets": LOOK_PRESETS,
        "mcp_command": str(ROOT_DIR / ".venv/bin/python"),
        "mcp_args": ["-m", "clipmint_studio.integrations.mcp_server"],
        "skill_path": str(ROOT_DIR / ".agents/skills/clipmint-studio/SKILL.md"),
    }


@app.get("/api/settings")
async def get_settings() -> dict[str, Any]:
    return public_settings_dict(load_settings())


@app.put("/api/settings")
async def update_settings(payload: dict[str, Any]) -> dict[str, Any]:
    s = load_settings()
    # Preserve masked/omitted secret values
    for k in ("theme", "ui_language", "default_render_target", "default_quality", "active_profile_id", "ai_order", "strict_provider", "chunk_chars"):
        if k in payload and payload[k] is not None:
            setattr(s, k, payload[k])
    if "antigravity" in payload and isinstance(payload["antigravity"], dict):
        s.antigravity = s.antigravity.model_copy(update=payload["antigravity"])
    if "colab" in payload and isinstance(payload["colab"], dict):
        s.colab = s.colab.model_copy(update=payload["colab"])
    if "nvenc" in payload and isinstance(payload["nvenc"], dict):
        s.nvenc = s.nvenc.model_copy(update=payload["nvenc"])
    if "pexels_key" in payload and payload["pexels_key"] and "…" not in payload["pexels_key"] and not set(payload["pexels_key"]) == {"*"}:
        s.pexels_key = str(payload["pexels_key"]).strip()
    if "pixabay_key" in payload and payload["pixabay_key"] and "…" not in payload["pixabay_key"] and not set(payload["pixabay_key"]) == {"*"}:
        s.pixabay_key = str(payload["pixabay_key"]).strip()
    if "providers" in payload and isinstance(payload["providers"], dict):
        for pname, pval in payload["providers"].items():
            if pname not in s.providers or not isinstance(pval, dict):
                continue
            cur = s.providers[pname]
            upd = dict(pval)
            # Only overwrite API key if user pasted a fresh unmasked value
            new_key = upd.pop("api_key", None)
            if isinstance(new_key, str) and new_key and "…" not in new_key and set(new_key) != {"*"}:
                cur.api_key = new_key.strip()
            new_extra = upd.pop("extra_keys", None)
            if isinstance(new_extra, list):
                cleaned = [str(x).strip() for x in new_extra if str(x).strip() and "…" not in str(x) and set(str(x)) != {"*"}]
                if cleaned or not new_extra:
                    cur.extra_keys = cleaned
            for fk in ("enabled", "model", "base_url", "daily_limit"):
                if fk in upd:
                    setattr(cur, fk, upd[fk])
    save_settings(s)
    return public_settings_dict(s)


class QuickKeyReq(BaseModel):
    api_key: str


@app.post("/api/ai/quick-key")
async def quick_add_key(req: QuickKeyReq) -> dict[str, Any]:
    """Auto-detect provider from key prefix and file it (or append as spare Gemini key)."""
    prov = classify_api_key(req.api_key)
    s = load_settings()
    if prov in s.providers:
        pcfg = s.providers[prov]
        if prov == "gemini" and pcfg.api_key:
            if req.api_key.strip() not in pcfg.extra_keys:
                pcfg.extra_keys.append(req.api_key.strip())
        else:
            pcfg.api_key = req.api_key.strip()
        pcfg.enabled = True
        save_settings(s)
    return {"provider": prov, "settings": public_settings_dict(s)}


class TestProviderReq(BaseModel):
    provider: str
    api_key: str = ""
    base_url: str = ""


@app.post("/api/ai/models")
async def fetch_provider_models(req: TestProviderReq) -> dict[str, Any]:
    s = load_settings()
    key = req.api_key.strip()
    if (not key or "…" in key) and req.provider in s.providers:
        key = s.providers[req.provider].api_key
    base = req.base_url.strip() or (s.providers[req.provider].base_url if req.provider in s.providers else "")
    try:
        models = list_provider_models(req.provider, key, base)
        return {"ok": True, "models": models}
    except Exception as e:
        return {"ok": False, "models": [], "error": str(e)}


# --- Google Colab CLI T4 Controls --------------------------------------------

@app.get("/api/colab/status")
async def colab_status() -> dict[str, Any]:
    return COLAB.probe_status()


@app.post("/api/colab/start")
async def colab_start() -> dict[str, Any]:
    try:
        return COLAB.start_session()
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/colab/stop")
async def colab_stop(session_name: Optional[str] = None) -> dict[str, Any]:
    return COLAB.stop_session(session_name)


@app.get("/api/colab/url")
async def colab_url(session_name: Optional[str] = None) -> dict[str, str]:
    return {"url": COLAB.get_session_url(session_name)}


# --- Prompt Parser & URL Metadata --------------------------------------------

class PromptPreviewReq(BaseModel):
    prompt: str


@app.post("/api/prompt/parse")
async def prompt_parse(req: PromptPreviewReq) -> dict[str, Any]:
    return parse_plain_prompt(req.prompt).model_dump()


class ResolveUrlReq(BaseModel):
    url: str


@app.post("/api/resolve-url")
async def resolve_url(req: ResolveUrlReq) -> dict[str, Any]:
    try:
        return resolve_url_metadata(req.url.strip())
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


# --- Profiles, Brands & Assets -----------------------------------------------

@app.post("/api/profiles")
async def save_profile(profile: ChannelProfile) -> dict[str, Any]:
    s = load_settings()
    idx = next((i for i, p in enumerate(s.profiles) if p.id == profile.id), None)
    if idx is None:
        s.profiles.append(profile)
    else:
        s.profiles[idx] = profile
    save_settings(s)
    return {"profiles": [p.model_dump() for p in s.profiles]}


@app.post("/api/brands")
async def save_brand(kit: BrandKit) -> dict[str, Any]:
    s = load_settings()
    idx = next((i for i, b in enumerate(s.brands) if b.id == kit.id), None)
    if idx is None:
        s.brands.append(kit)
    else:
        s.brands[idx] = kit
    save_settings(s)
    return {"brands": [b.model_dump() for b in s.brands]}


@app.get("/api/assets")
async def get_assets(profile_id: str = "default") -> dict[str, Any]:
    return list_profile_assets(profile_id)


@app.post("/api/assets/upload")
async def upload_asset(
    category: str = Query(...),
    profile_id: str = Query("default"),
    mood: str = Query("funny"),
    file: UploadFile = File(...),
) -> dict[str, Any]:
    base = profile_assets_dir(profile_id)
    if category == "reactions":
        dest_dir = base / "reactions" / re.sub(r"[^a-z0-9_-]", "", mood.lower() or "funny")
    elif category in ("music", "sounds", "logos", "broll"):
        dest_dir = base / category
    else:
        raise HTTPException(status_code=400, detail="Invalid asset category")
    dest_dir.mkdir(parents=True, exist_ok=True)
    safe_name = re.sub(r"[^a-zA-Z0-9._ -]", "_", file.filename or "asset.bin")
    dest = dest_dir / safe_name
    with dest.open("wb") as f:
        shutil.copyfileobj(file.file, f)
    return {"name": safe_name, "path": str(dest), "category": category}


@app.get("/api/broll/search")
async def broll_search(q: str = Query(...)) -> dict[str, Any]:
    return {"items": search_stock_broll(q)}


class BrollDownloadReq(BaseModel):
    url: str
    filename: str


@app.post("/api/broll/download")
async def broll_download(req: BrollDownloadReq) -> dict[str, str]:
    p = download_broll_asset(req.url, req.filename)
    return {"path": str(p), "name": p.name}


# --- Projects & Creation -----------------------------------------------------

@app.get("/api/projects")
async def api_list_projects() -> list[dict[str, Any]]:
    return [
        {
            "id": p.id,
            "name": p.name,
            "profile_id": p.profile_id,
            "created_at": p.created_at,
            "updated_at": p.updated_at,
            "status": p.status,
            "duration": p.media.duration,
            "width": p.media.width,
            "height": p.media.height,
            "url": p.media.url,
            "filename": p.media.filename,
            "detected_kind": p.detected_kind,
            "detected_language": p.detected_language,
            "clip_count": len(p.clips),
            "rendered_count": sum(1 for c in p.clips if c.output_mp4),
        }
        for p in list_projects()
    ]


@app.get("/api/projects/{project_id}")
async def api_get_project(project_id: str) -> dict[str, Any]:
    p = load_project(project_id)
    if not p:
        raise HTTPException(status_code=404, detail="Project not found")
    return p.model_dump()


@app.delete("/api/projects/{project_id}")
async def api_delete_project(project_id: str) -> dict[str, bool]:
    ok = delete_project(project_id)
    return {"deleted": ok}


@app.post("/api/upload-media")
async def api_upload_media(file: UploadFile = File(...)) -> dict[str, Any]:
    safe_name = f"{int(time.time())}_{re.sub(r'[^a-zA-Z0-9._-]', '_', file.filename or 'video.mp4')}"
    dest = UPLOADS_DIR / safe_name
    with dest.open("wb") as f:
        shutil.copyfileobj(file.file, f)
    info = probe_media(dest)
    return info.model_dump()


class CreateProjectReq(BaseModel):
    name: str = ""
    media_path: str = ""
    url: str = ""
    prompt: str = ""
    language: str = "en"
    content_kind: str = "auto"
    profile_id: str = "default"
    captions_only: bool = False
    render_target: str = "colab_t4"
    quality: QualityPreset = "t4_ultra"
    aspect: str = "9:16"
    layout: str = "auto"
    caption_style: str = "hustle"
    subtitle_text: str = ""
    auto_clips: bool = True
    num_clips: Optional[int] = None
    min_duration: Optional[float] = None
    max_duration: Optional[float] = None


def _apply_defaults_to_clip(clip: ClipRecipe, req: CreateProjectReq, s) -> None:
    spec = parse_plain_prompt(req.prompt)
    prof = next((pf for pf in s.profiles if pf.id == req.profile_id), s.profiles[0] if s.profiles else None)
    clip.frame.aspect = spec.aspect or req.aspect  # type: ignore[assignment]
    clip.frame.layout = spec.layout or req.layout  # type: ignore[assignment]
    if spec.resolution:
        clip.frame.resolution = spec.resolution
    clip.captions.style = spec.caption_style or req.caption_style  # type: ignore[assignment]
    if spec.caption_font:
        clip.captions.font = spec.caption_font
    if spec.caption_color:
        clip.captions.hi_color = spec.caption_color
    if spec.caption_position:
        clip.captions.position = spec.caption_position
    if spec.caption_size_pct:
        clip.captions.size_pct = spec.caption_size_pct
    if spec.caption_box is not None:
        clip.captions.box_enabled = spec.caption_box
    if req.language == "hi":
        clip.captions.hinglish = True
    if spec.cut_pauses is not None:
        clip.smart_edit.cut_pauses = spec.cut_pauses
    if spec.punch_ins is not None:
        clip.smart_edit.auto_punch_ins = spec.punch_ins
    if spec.action_zooms is not None:
        clip.smart_edit.action_zooms = spec.action_zooms
    if spec.hook_line_enabled is not None:
        clip.smart_edit.hook_line_enabled = spec.hook_line_enabled
    if spec.persistent_title is not None:
        clip.smart_edit.persistent_title = spec.persistent_title
    if spec.cold_open_replay is not None:
        clip.smart_edit.cold_open_replay = spec.cold_open_replay
    if spec.emoji is not None:
        clip.captions.ai_emojis = spec.emoji
    if spec.music_enabled is not None:
        clip.audio.music_enabled = spec.music_enabled
    if spec.sfx_mode is not None:
        clip.audio.sfx_mode = spec.sfx_mode
    if spec.voice_boost is not None:
        clip.audio.voice_boost = spec.voice_boost
    if prof:
        clip.brand = prof.brand.model_copy()


@app.post("/api/projects/analyze")
async def api_create_and_analyze(req: CreateProjectReq) -> dict[str, Any]:
    """Create project and start background pipeline: acquire media -> audio energy -> transcribe -> rank -> track."""
    s = load_settings()
    spec = parse_plain_prompt(req.prompt)
    if req.num_clips and not spec.num_clips:
        spec.num_clips = req.num_clips
        spec.auto_clips = False
    if req.min_duration:
        spec.min_duration = req.min_duration
    if req.max_duration:
        spec.max_duration = req.max_duration

    proj = Project(
        name=req.name or (Path(req.media_path).stem if req.media_path else "New Video"),
        profile_id=req.profile_id,
        language=req.language,
        content_kind=req.content_kind,  # type: ignore[arg-type]
        prompt=req.prompt,
        parsed_spec=spec,
        captions_only=req.captions_only,
    )
    if req.media_path and Path(req.media_path).exists():
        proj.media = probe_media(req.media_path)
    if req.url:
        proj.media.url = req.url.strip()
    if req.subtitle_text.strip():
        proj.transcript = parse_subtitles(req.subtitle_text)
    save_project(proj)

    def _run_pipeline(ctrl: JobController, emit) -> dict[str, Any]:
        nonlocal proj
        use_colab = req.render_target.startswith("colab_")
        prof = next((pf for pf in s.profiles if pf.id == req.profile_id), s.profiles[0] if s.profiles else None)
        weights = prof.score_weights if prof else None

        # Step 1: Acquire video locally if URL and not running Colab download
        if proj.media.url and not (use_colab and s.colab.download_on_colab):
            emit("Downloading video via yt-dlp…", 0.08, stage="download")
            dl = download_video(proj.media.url, DOWNLOADS_DIR / proj.id, req.quality if req.quality != "t4_ultra" else "best", lambda m, p: emit(m, 0.08 + p * 0.22, stage="download"))
            proj.media = probe_media(dl)
            proj.media.url = req.url.strip()
            if not req.name:
                proj.name = proj.media.title
            save_project(proj)

        # Step 2: Transcribe + audio analysis (Colab T4 GPU or local)
        if not proj.transcript:
            if use_colab:
                emit(f"Dispatching Whisper {s.nvenc.whisper_model} analysis to Google Colab {req.render_target.replace('colab_','').upper()}…", 0.14, stage="transcribe")
                cfg = s.colab.model_copy(update={"accelerator": req.render_target.replace("colab_", "").upper()})
                remote_res = COLAB.execute_remote_job(
                    job_spec={
                        "action": "analyze",
                        "source_url": proj.media.url if cfg.download_on_colab else None,
                        "source_filename": Path(proj.media.path).name if proj.media.path else "",
                        "download_quality": "best",
                        "language": proj.language,
                        "nvenc": s.nvenc.model_dump(),
                    },
                    local_source_path=Path(proj.media.path) if proj.media.path else None,
                    local_out_dir=project_outputs_dir(proj.id),
                    cfg=cfg,
                    progress_cb=lambda m, p, e: emit(m, p if p >= 0 else -1.0, stage=str(e.get("stage", "transcribe"))),
                )
                proj.transcript = [TranscriptSegment.model_validate(x) for x in remote_res.get("transcript", [])]
                proj.detected_language = remote_res.get("detected_language")
                proj.energy_curve = remote_res.get("energy_curve", [])
                proj.silences = [tuple(x) for x in remote_res.get("silences", [])]
                if remote_res.get("media"):
                    rm = remote_res["media"]
                    if not proj.media.duration:
                        proj.media.duration = rm.get("duration", 0.0)
                    proj.media.width = rm.get("width", proj.media.width)
                    proj.media.height = rm.get("height", proj.media.height)
                    if (not req.name or proj.name == "New Video") and rm.get("title"):
                        proj.name = rm["title"]
                        proj.media.title = rm["title"]
                        proj.media.filename = rm.get("filename", proj.media.filename)
            else:
                if not proj.media.path or not Path(proj.media.path).exists():
                    raise RuntimeError("No local video file or URL available.")
                emit("Analyzing audio loudness & silences…", 0.30, stage="audio")
                proj.energy_curve, proj.silences = analyze_audio_energy(proj.media.path)
                try:
                    emit("Running local faster-whisper transcription…", 0.42, stage="transcribe")
                    proj.transcript, proj.detected_language = transcribe_media(
                        proj.media.path,
                        language=proj.language,
                        model_size=s.nvenc.whisper_model,
                        progress_cb=lambda m, p: emit(m, 0.42 + p * 0.30, stage="transcribe"),
                    )
                except ImportError:
                    emit("faster-whisper not installed locally — import SRT/VTT or run on Colab T4 GPU for full transcription.", 0.65, stage="transcribe", level="warn")
        elif proj.media.path and Path(proj.media.path).exists():
            emit("Analyzing audio loudness & silences…", 0.32, stage="audio")
            proj.energy_curve, proj.silences = analyze_audio_energy(proj.media.path)
        save_project(proj)

        # Step 3: Clips picking (Captions-only OR Viral Ranker)
        if req.captions_only:
            dur = proj.media.duration or (proj.transcript[-1].e if proj.transcript else 30.0)
            full_clip = ClipRecipe(
                project_id=proj.id,
                title=proj.name,
                hook_title="",
                start=0.0,
                end=round(dur, 2),
                pieces=[VideoPiece(start=0.0, end=round(dur, 2))],
                scorecard=Scorecard(total=100, grade="Full video", hook=0, moment=0, why="Captions-only full video export."),
            )
            full_clip.smart_edit.cut_pauses = False
            full_clip.smart_edit.auto_punch_ins = False
            _apply_defaults_to_clip(full_clip, req, s)
            proj.clips = [full_clip]
            proj.detected_kind = "talking_head"
            engine_used = "captions_only"
        else:
            emit("Ranking viral moments…", 0.78, stage="rank")
            clips, eff_kind, engine_used = find_viral_clips(
                proj.id, proj.name, proj.transcript, proj.energy_curve, proj.media.duration, proj.parsed_spec, proj.content_kind, weights, s
            )
            for c in clips:
                _apply_defaults_to_clip(c, req, s)
            proj.clips = clips
            proj.detected_kind = eff_kind
        save_project(proj)

        # Step 4: Quick face/webcam tracking locally when file exists
        if proj.media.path and Path(proj.media.path).exists():
            for idx, c in enumerate(proj.clips):
                ctrl.checkpoint()
                emit(f"Tracking speaker/webcam ({idx+1}/{len(proj.clips)})…", 0.86 + 0.12 * (idx / max(1, len(proj.clips))), stage="track")
                c.track_points = track_faces(proj.media.path, c.start, c.end, sample_fps=1.2, max_samples=48)
                if c.frame.layout in ("auto", "stacked") and c.frame.webcam_box is None:
                    wb = detect_webcam_box(proj.media.path, c.start, c.end)
                    if wb:
                        c.frame.webcam_box = wb
        proj.status = "clips_ready"
        save_project(proj)
        emit(f"Ready: {len(proj.clips)} clip(s) found ({engine_used})", 1.0, stage="done", level="ok")
        return {"project_id": proj.id, "clip_count": len(proj.clips), "engine": engine_used}

    job = JOBS.submit("analyze", req.render_target, _run_pipeline, project_id=proj.id)
    return {"project": proj.model_dump(), "job": job.model_dump()}


# --- Antigravity Handoff Bundle ----------------------------------------------

@app.get("/api/projects/{project_id}/handoff-prompt")
async def get_handoff_prompt(project_id: str) -> dict[str, str]:
    p = load_project(project_id)
    if not p:
        raise HTTPException(status_code=404, detail="Project not found")
    return {"prompt": build_handoff_prompt(p.name, p.transcript, p.parsed_spec, p.detected_kind)}


class HandoffImportReq(BaseModel):
    json_text: str


@app.post("/api/projects/{project_id}/handoff-import")
async def import_handoff_json(project_id: str, req: HandoffImportReq) -> dict[str, Any]:
    p = load_project(project_id)
    if not p:
        raise HTTPException(status_code=404, detail="Project not found")
    data = extract_json_payload(req.json_text)
    raw_clips = data.get("clips", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
    new_clips: list[ClipRecipe] = []
    for rc in raw_clips:
        s_t = float(rc.get("start", 0))
        e_t = float(rc.get("end", s_t + 30))
        hs = int(rc.get("hook", 80))
        ms = int(rc.get("moment", 80))
        tot = weighted_score(hs, ms)
        new_clips.append(
            ClipRecipe(
                project_id=p.id,
                title=str(rc.get("title") or "Antigravity Clip")[:80],
                hook_title=str(rc.get("hook_title") or "")[:48],
                start=s_t,
                end=e_t,
                pieces=[VideoPiece(start=s_t, end=e_t)],
                scorecard=Scorecard(total=tot, grade=compute_grade(tot), hook=hs, moment=ms, why=str(rc.get("why") or ""), notes=[str(x) for x in rc.get("notes") or []]),
            )
        )
    if not new_clips:
        raise HTTPException(status_code=400, detail="No clips found in JSON.")
    p.clips = new_clips
    p.status = "clips_ready"
    save_project(p)
    return {"imported": len(new_clips), "project": p.model_dump()}


# --- Clips Editing, Find/Replace, Transcript Studio, Action Zooms ------------

@app.put("/api/projects/{project_id}/clips/{clip_id}")
async def update_clip(project_id: str, clip_id: str, clip: ClipRecipe) -> dict[str, Any]:
    p = load_project(project_id)
    if not p:
        raise HTTPException(status_code=404, detail="Project not found")
    idx = next((i for i, c in enumerate(p.clips) if c.id == clip_id), None)
    if idx is None:
        raise HTTPException(status_code=404, detail="Clip not found")
    clip.id = clip_id
    clip.project_id = project_id
    p.clips[idx] = clip
    save_project(p)
    return clip.model_dump()


@app.post("/api/projects/{project_id}/clips/custom")
async def add_custom_clip(project_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    p = load_project(project_id)
    if not p:
        raise HTTPException(status_code=404, detail="Project not found")
    s_t = max(0.0, float(payload.get("start", 0.0)))
    e_t = max(s_t + 1.0, float(payload.get("end", s_t + 20.0)))
    clip = ClipRecipe(
        project_id=p.id,
        title=str(payload.get("title") or "Custom Clip")[:80],
        hook_title=str(payload.get("hook_title") or "")[:48],
        start=round(s_t, 2),
        end=round(e_t, 2),
        custom_span=True,
        pieces=[VideoPiece(start=round(s_t, 2), end=round(e_t, 2))],
        scorecard=Scorecard(total=0, grade="Custom", hook=0, moment=0, why="Created from Transcript Studio."),
    )
    p.clips.append(clip)
    save_project(p)
    return clip.model_dump()


class ApplyAllReq(BaseModel):
    source_clip_id: str
    fields: list[str] = ["captions", "look", "smart_edit", "audio", "frame", "brand"]


@app.post("/api/projects/{project_id}/apply-style-all")
async def apply_style_all(project_id: str, req: ApplyAllReq) -> dict[str, Any]:
    p = load_project(project_id)
    if not p:
        raise HTTPException(status_code=404, detail="Project not found")
    src = next((c for c in p.clips if c.id == req.source_clip_id), None)
    if not src:
        raise HTTPException(status_code=404, detail="Source clip not found")
    for c in p.clips:
        if c.id == src.id:
            continue
        for f in req.fields:
            if hasattr(src, f) and f in ("captions", "look", "smart_edit", "audio", "frame", "brand", "overlays"):
                setattr(c, f, getattr(src, f).model_copy(deep=True) if hasattr(getattr(src, f), "model_copy") else list(getattr(src, f)))
    save_project(p)
    return {"updated": len(p.clips) - 1}


class ApplyWebcamReq(BaseModel):
    webcam_box: NormalizedBox


@app.post("/api/projects/{project_id}/apply-webcam-all")
async def apply_webcam_all(project_id: str, req: ApplyWebcamReq) -> dict[str, Any]:
    p = load_project(project_id)
    if not p:
        raise HTTPException(status_code=404, detail="Project not found")
    for c in p.clips:
        c.frame.webcam_box = req.webcam_box.model_copy()
        c.frame.layout = "stacked"
    save_project(p)
    return {"updated": len(p.clips)}


class FindReplaceReq(BaseModel):
    find: str
    replace: str


@app.post("/api/projects/{project_id}/find-replace")
async def find_replace_words(project_id: str, req: FindReplaceReq) -> dict[str, Any]:
    p = load_project(project_id)
    if not p:
        raise HTTPException(status_code=404, detail="Project not found")
    needle = req.find.strip()
    if not needle:
        raise HTTPException(status_code=400, detail="Search term cannot be empty.")
    pat = re.compile(re.escape(needle), re.IGNORECASE)
    count = 0
    for sg in p.transcript:
        sg.text, n = pat.subn(req.replace, sg.text)
        count += n
        for w in sg.words:
            w.w, _ = pat.subn(req.replace, w.w)
    for c in p.clips:
        if c.words_override:
            for w in c.words_override:
                w.w, _ = pat.subn(req.replace, w.w)
    save_project(p)
    return {"replacements": count, "project": p.model_dump()}


@app.post("/api/projects/{project_id}/clips/{clip_id}/action-zooms")
async def detect_clip_action_zooms(project_id: str, clip_id: str) -> dict[str, Any]:
    p = load_project(project_id)
    if not p:
        raise HTTPException(status_code=404, detail="Project not found")
    clip = next((c for c in p.clips if c.id == clip_id), None)
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found")
    if not p.media.path or not Path(p.media.path).exists():
        raise HTTPException(status_code=400, detail="Local source video required for action-zoom scan.")
    zooms = find_action_zooms(p.media.path, clip.start, clip.end)
    return {"zooms": [z.model_dump() for z in zooms]}


@app.post("/api/projects/{project_id}/clips/{clip_id}/plan")
async def preview_edit_plan(project_id: str, clip_id: str) -> dict[str, Any]:
    p = load_project(project_id)
    if not p:
        raise HTTPException(status_code=404, detail="Project not found")
    clip = next((c for c in p.clips if c.id == clip_id), None)
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found")
    return build_edit_plan(clip, flatten_words(p), p.silences, p.energy_curve, p.media.duration)


@app.post("/api/projects/{project_id}/clips/{clip_id}/coach")
async def clip_coach(project_id: str, clip_id: str) -> dict[str, Any]:
    p = load_project(project_id)
    if not p:
        raise HTTPException(status_code=404, detail="Project not found")
    clip = next((c for c in p.clips if c.id == clip_id), None)
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found")
    seo, used = review_clip_with_ai(clip, p.transcript)
    clip.seo = seo
    save_project(p)
    return {"engine": used, "seo": seo.model_dump()}


class TranslateReq(BaseModel):
    target_language: str


@app.post("/api/projects/{project_id}/clips/{clip_id}/translate")
async def clip_translate(project_id: str, clip_id: str, req: TranslateReq) -> dict[str, Any]:
    p = load_project(project_id)
    if not p:
        raise HTTPException(status_code=404, detail="Project not found")
    clip = next((c for c in p.clips if c.id == clip_id), None)
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found")
    words = extract_clip_words(clip, flatten_words(p))
    new_words, used = translate_clip_words(words, req.target_language)
    clip.words_override = new_words
    clip.captions.translate_to = req.target_language
    clip.captions.rtl = req.target_language.lower() in ("arabic", "hebrew", "urdu")
    save_project(p)
    return {"engine": used, "words": [w.model_dump() for w in new_words]}


@app.get("/api/projects/{project_id}/clips/{clip_id}/captions.{ext}")
async def export_clip_captions(project_id: str, clip_id: str, ext: str):
    p = load_project(project_id)
    if not p:
        raise HTTPException(status_code=404, detail="Project not found")
    clip = next((c for c in p.clips if c.id == clip_id), None)
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found")
    plan = build_edit_plan(clip, flatten_words(p), p.silences, p.energy_curve, p.media.duration)
    out_words = [WordTiming.model_validate(w) for w in plan["words"]]
    if ext == "srt":
        return PlainTextResponse(export_srt(out_words), headers={"Content-Disposition": f'attachment; filename="{clip.id}.srt"'})
    if ext == "vtt":
        return PlainTextResponse(export_vtt(out_words), headers={"Content-Disposition": f'attachment; filename="{clip.id}.vtt"'})
    if ext == "ass":
        txt = build_ass_subtitles(clip, out_words, 1080, 1920, plan["total_duration"], clip.frame.layout)
        return PlainTextResponse(txt, headers={"Content-Disposition": f'attachment; filename="{clip.id}.ass"'})
    raise HTTPException(status_code=400, detail="Unsupported format")


# --- Style Match -------------------------------------------------------------

class StyleMatchReq(BaseModel):
    url: str = ""
    media_path: str = ""


@app.post("/api/style-match")
async def api_style_match(req: StyleMatchReq) -> dict[str, Any]:
    target_path = Path(req.media_path) if req.media_path else None
    if req.url and (not target_path or not target_path.exists()):
        target_path = download_video(req.url.strip(), DOWNLOADS_DIR / "_style_refs", "720p")
    if not target_path or not target_path.exists():
        raise HTTPException(status_code=400, detail="Provide a valid reference URL or local video path.")
    return analyze_reference_style(target_path)


# --- Rendering (Single + Batch, Local or Colab T4 GPU!) ---------------------

class RenderReq(BaseModel):
    clip_ids: list[str] = []
    target: str = ""
    quality: QualityPreset = "t4_ultra"


@app.post("/api/projects/{project_id}/render")
async def api_render(project_id: str, req: RenderReq) -> dict[str, Any]:
    p = load_project(project_id)
    if not p:
        raise HTTPException(status_code=404, detail="Project not found")
    s = load_settings()
    target = req.target or s.default_render_target
    targets = [c for c in p.clips if (c.id in req.clip_ids if req.clip_ids else c.selected)]
    if not targets:
        raise HTTPException(status_code=400, detail="No clips selected to render.")

    out_dir = project_outputs_dir(p.id)
    assets = profile_assets_dir(p.profile_id)

    def _run_render(ctrl: JobController, emit) -> dict[str, Any]:
        proj = load_project(p.id)
        assert proj is not None
        all_words = flatten_words(proj)
        batch_clips = [c for c in proj.clips if c.id in {t.id for t in targets}]

        if target.startswith("colab_"):
            acc = target.replace("colab_", "").upper()
            cfg = s.colab.model_copy(update={"accelerator": acc})
            emit(f"Submitting {len(batch_clips)} clip(s) to Google Colab {acc} GPU ({s.nvenc.codec} {s.nvenc.preset} cq={s.nvenc.cq})…", 0.04, stage="colab")
            res = COLAB.execute_remote_job(
                job_spec={
                    "action": "render",
                    "source_url": proj.media.url if cfg.download_on_colab else None,
                    "source_filename": Path(proj.media.path).name if proj.media.path else "",
                    "nvenc": s.nvenc.model_dump(),
                    "quality": req.quality,
                    "all_words": [w.model_dump() for w in all_words],
                    "silences": proj.silences,
                    "energy_curve": proj.energy_curve,
                    "clips": [c.model_dump() for c in batch_clips],
                },
                local_source_path=Path(proj.media.path) if proj.media.path else None,
                local_out_dir=out_dir,
                cfg=cfg,
                progress_cb=lambda m, prog, e: emit(m, prog if prog >= 0 else -1.0, stage=str(e.get("stage", "render"))),
            )
            by_id = {c.id: c for c in proj.clips}
            for item in res.get("rendered", []):
                c = by_id.get(item["clip_id"])
                if not c:
                    continue
                c.output_mp4 = str(out_dir / item["mp4_name"])
                c.cover_jpg = str(out_dir / item["cover_name"]) if item.get("cover_name") else None
                c.srt_path = str(out_dir / item["srt_name"])
                c.ass_path = str(out_dir / item["ass_name"])
                c.rendered_at = time.time()
                c.rendered_by = target
                c.render_stats = item.get("stats", {})
            save_project(proj)
            emit(f"Colab {acc} batch complete ({len(res.get('rendered', []))} clips)!", 1.0, stage="done", level="ok")
            return {"rendered": len(res.get("rendered", [])), "target": target}

        # Local CPU or local NVENC render
        if not proj.media.path or not Path(proj.media.path).exists():
            raise RuntimeError("Local source media file missing.")
        prefer_gpu = (target == "local_gpu")
        done = 0
        for i, c in enumerate(batch_clips):
            ctrl.checkpoint()
            bp = i / max(1, len(batch_clips))
            sp = 1.0 / max(1, len(batch_clips))
            emit(f"[{i+1}/{len(batch_clips)}] Rendering '{c.title}' ({target})…", bp + 0.02, stage="render")
            r = render_clip(
                source_path=proj.media.path,
                clip=c,
                all_words=all_words,
                output_dir=out_dir,
                silences=proj.silences,
                energy_curve=proj.energy_curve,
                nvenc=s.nvenc,
                quality=req.quality,
                prefer_gpu=prefer_gpu,
                music_dir=assets / "music",
                sounds_dir=assets / "sounds",
                progress_cb=lambda m, prog, bp=bp, sp=sp: emit(m, bp + sp * prog, stage="render"),
            )
            c.output_mp4 = r["output_mp4"]
            c.cover_jpg = r["cover_jpg"]
            c.srt_path = r["srt_path"]
            c.ass_path = r["ass_path"]
            c.rendered_at = time.time()
            c.rendered_by = target
            c.render_stats = r["stats"]
            save_project(proj)
            done += 1
        emit(f"Rendered {done} clip(s) locally!", 1.0, stage="done", level="ok")
        return {"rendered": done, "target": target}

    job = JOBS.submit("render", target, _run_render, project_id=p.id, clip_id=req.clip_ids[0] if len(req.clip_ids) == 1 else None)
    return job.model_dump()


@app.get("/api/projects/{project_id}/export-zip")
async def export_project_zip(project_id: str):
    p = load_project(project_id)
    if not p:
        raise HTTPException(status_code=404, detail="Project not found")
    out_dir = project_outputs_dir(p.id)
    zip_path = out_dir / f"{p.id}_clips.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_STORED) as zf:
        for c in p.clips:
            if c.output_mp4 and Path(c.output_mp4).exists():
                safe = re.sub(r"[^a-zA-Z0-9_-]", "_", c.title)[:40] or c.id
                zf.write(c.output_mp4, arcname=f"{safe}_{c.id}.mp4")
            if c.srt_path and Path(c.srt_path).exists():
                zf.write(c.srt_path, arcname=f"{c.id}.srt")
            if c.cover_jpg and Path(c.cover_jpg).exists():
                zf.write(c.cover_jpg, arcname=f"{c.id}_cover.jpg")
    return FileResponse(zip_path, filename=f"{re.sub(r'[^a-zA-Z0-9_-]', '_', p.name)[:40]}_clips.zip")


# --- Media Serving (local source, rendered MP4, cover JPG) -------------------

@app.get("/api/media")
async def serve_media(path: str = Query(...)):
    p = Path(path).resolve()
    allowed_roots = [ROOT_DIR.resolve(), (Path.home()).resolve()]
    if not any(str(p).startswith(str(r)) for r in allowed_roots) or not p.is_file():
        raise HTTPException(status_code=404, detail="Media file not found")
    return FileResponse(p)


# --- Jobs & SSE Stream -------------------------------------------------------

@app.get("/api/jobs")
async def list_jobs() -> list[dict[str, Any]]:
    return [j.model_dump() for j in JOBS.list_jobs()]


@app.post("/api/jobs/{job_id}/pause")
async def pause_job(job_id: str) -> dict[str, bool]:
    return {"ok": JOBS.pause(job_id)}


@app.post("/api/jobs/{job_id}/resume")
async def resume_job(job_id: str) -> dict[str, bool]:
    return {"ok": JOBS.resume(job_id)}


@app.post("/api/jobs/{job_id}/cancel")
async def cancel_job(job_id: str) -> dict[str, bool]:
    return {"ok": JOBS.cancel(job_id)}


@app.get("/api/events")
async def sse_events(request: Request):
    q = JOBS.subscribe()

    async def gen():
        try:
            yield "event: hello\ndata: {}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    st = await asyncio.wait_for(q.get(), timeout=15.0)
                    yield f"event: job\ndata: {st.model_dump_json()}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            JOBS.unsubscribe(q)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# --- Post Plan Calendar ------------------------------------------------------

@app.get("/api/post-plan")
async def get_post_plan() -> list[dict[str, Any]]:
    return [x.model_dump() for x in load_post_plan()]


@app.post("/api/post-plan")
async def upsert_post_plan(item: PostPlanItem) -> dict[str, Any]:
    items = load_post_plan()
    idx = next((i for i, x in enumerate(items) if x.id == item.id), None)
    if idx is None:
        items.append(item)
    else:
        items[idx] = item
    save_post_plan(items)
    return {"items": [x.model_dump() for x in items]}


@app.delete("/api/post-plan/{item_id}")
async def delete_post_plan(item_id: str) -> dict[str, bool]:
    items = [x for x in load_post_plan() if x.id != item_id]
    save_post_plan(items)
    return {"deleted": True}


# --- Static Web App ----------------------------------------------------------

app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")


def cli() -> None:
    import uvicorn
    port = int(os.environ.get("CLIPMINT_PORT", "8787"))
    host = os.environ.get("CLIPMINT_HOST", "127.0.0.1")
    uvicorn.run("clipmint_studio.main:app", host=host, port=port, reload=False)

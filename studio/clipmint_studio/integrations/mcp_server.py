"""FastMCP Server exposing ClipMint Studio directly to Google Antigravity agents.

Add to your Antigravity MCP config (`~/.gemini/antigravity/mcp_config.json` or plugin):
  command: "<repo>/.venv/bin/python"
  args: ["-m", "clipmint_studio.integrations.mcp_server"]
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from fastmcp import FastMCP

from ..ai.coach_seo import review_clip_with_ai
from ..ai.prompt_parser import parse_plain_prompt
from ..ai.providers import active_ai_summary
from ..ai.ranker import find_viral_clips
from ..colab.manager import COLAB
from ..config import load_settings
from ..engine.media import analyze_audio_energy, download_video, probe_media
from ..engine.probe import detect_capabilities
from ..engine.renderer import render_clip
from ..models import Project
from ..storage import flatten_words, list_projects, load_project, project_outputs_dir, save_project

mcp = FastMCP("clipmint-studio")


@mcp.tool()
def get_system_status() -> dict[str, Any]:
    """Check local FFmpeg/NVENC/Whisper capabilities, AI/Antigravity status, and Google Colab T4 CLI auth."""
    return {
        "local": detect_capabilities(),
        "ai": active_ai_summary(),
        "colab": COLAB.probe_status(),
    }


@mcp.tool()
def list_clipmint_projects() -> list[dict[str, Any]]:
    """List saved ClipMint Studio projects and their clip counts."""
    return [
        {
            "id": p.id,
            "name": p.name,
            "status": p.status,
            "kind": p.detected_kind,
            "duration_s": round(p.media.duration, 1),
            "clip_count": len(p.clips),
        }
        for p in list_projects()
    ]


@mcp.tool()
def get_project_clips(project_id: str) -> dict[str, Any]:
    """Return all clips, scorecards, and transcript segment count for a project."""
    p = load_project(project_id)
    if not p:
        return {"error": f"Project {project_id} not found"}
    return {
        "project_id": p.id,
        "name": p.name,
        "segments": len(p.transcript),
        "clips": [
            {
                "id": c.id,
                "title": c.title,
                "hook_title": c.hook_title,
                "start": c.start,
                "end": c.end,
                "score": c.scorecard.total,
                "grade": c.scorecard.grade,
                "why": c.scorecard.why,
                "caption_style": c.captions.style,
                "layout": c.frame.layout,
                "output_mp4": c.output_mp4,
            }
            for c in p.clips
        ],
    }


@mcp.tool()
def create_project_from_source(source: str, prompt: str = "", language: str = "en", name: str = "") -> dict[str, Any]:
    """Create a new ClipMint Studio project from a local video file path or YouTube/Twitch URL."""
    spec = parse_plain_prompt(prompt)
    is_url = source.startswith(("http://", "https://"))
    p = Project(name=name or (source if not is_url else "URL Video"), language=language, prompt=prompt, parsed_spec=spec)
    if is_url:
        p.media.url = source
        p.media.title = name or source
    else:
        path = Path(source).expanduser()
        if not path.exists():
            return {"error": f"File not found: {source}"}
        p.media = probe_media(path)
        p.name = name or p.media.title
    save_project(p)
    return {"project_id": p.id, "parsed_spec": spec.model_dump(), "media": p.media.model_dump()}


@mcp.tool()
def find_clips_for_project(project_id: str, prompt: Optional[str] = None) -> dict[str, Any]:
    """Run viral moment ranking (Antigravity / AI provider / offline heuristic) on an already-transcribed project."""
    p = load_project(project_id)
    if not p:
        return {"error": f"Project {project_id} not found"}
    if prompt is not None:
        p.prompt = prompt
        p.parsed_spec = parse_plain_prompt(prompt)
    clips, kind, used = find_viral_clips(
        p.id, p.name, p.transcript, p.energy_curve, p.media.duration, p.parsed_spec, p.content_kind
    )
    p.clips = clips
    p.detected_kind = kind
    p.status = "clips_ready"
    save_project(p)
    return {"engine": used, "kind": kind, "clip_count": len(clips), "clips": [{"id": c.id, "title": c.title, "score": c.scorecard.total, "start": c.start, "end": c.end} for c in clips]}


@mcp.tool()
def render_clip_now(project_id: str, clip_id: str, target: str = "local_cpu", quality: str = "balanced") -> dict[str, Any]:
    """Render one clip to MP4 locally (CPU/NVENC) or on Google Colab T4 GPU (`target='colab_t4'`)."""
    p = load_project(project_id)
    if not p:
        return {"error": f"Project {project_id} not found"}
    clip = next((c for c in p.clips if c.id == clip_id), None)
    if not clip:
        return {"error": f"Clip {clip_id} not found"}
    s = load_settings()
    out_dir = project_outputs_dir(p.id)
    if target.startswith("colab_"):
        cfg = s.colab.model_copy(update={"accelerator": target.replace("colab_", "").upper()})
        res = COLAB.execute_remote_job(
            job_spec={
                "action": "render",
                "source_url": p.media.url if cfg.download_on_colab else None,
                "source_filename": Path(p.media.path).name if p.media.path else "",
                "nvenc": s.nvenc.model_dump(),
                "quality": quality,
                "all_words": [w.model_dump() for w in flatten_words(p)],
                "silences": p.silences,
                "energy_curve": p.energy_curve,
                "clips": [clip.model_dump()],
            },
            local_source_path=Path(p.media.path) if p.media.path else None,
            local_out_dir=out_dir,
            cfg=cfg,
        )
        return res
    if not p.media.path or not Path(p.media.path).exists():
        return {"error": "Local source media file missing."}
    res = render_clip(
        source_path=p.media.path,
        clip=clip,
        all_words=flatten_words(p),
        output_dir=out_dir,
        silences=p.silences,
        energy_curve=p.energy_curve,
        nvenc=s.nvenc,
        quality=quality,  # type: ignore[arg-type]
        prefer_gpu=(target == "local_gpu"),
    )
    clip.output_mp4 = res["output_mp4"]
    clip.cover_jpg = res["cover_jpg"]
    clip.srt_path = res["srt_path"]
    clip.ass_path = res["ass_path"]
    clip.render_stats = res["stats"]
    save_project(p)
    return res["stats"] | {"output_mp4": res["output_mp4"]}


@mcp.tool()
def generate_clip_coach_seo(project_id: str, clip_id: str) -> dict[str, Any]:
    """Generate AI coaching tips, 3 hook variants, and Shorts/TikTok/Reels/LinkedIn/X copy for a clip."""
    p = load_project(project_id)
    if not p:
        return {"error": f"Project {project_id} not found"}
    clip = next((c for c in p.clips if c.id == clip_id), None)
    if not clip:
        return {"error": f"Clip {clip_id} not found"}
    seo, used = review_clip_with_ai(clip, p.transcript)
    clip.seo = seo
    save_project(p)
    return {"engine": used, "seo": seo.model_dump()}


@mcp.tool()
def stop_colab_gpu(session_name: str = "") -> dict[str, Any]:
    """Stop and release the active Google Colab GPU session to stop compute unit usage."""
    return COLAB.stop_session(session_name or None)


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()

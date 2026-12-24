---
name: clipmint-studio
description: Control ClipMint Studio to turn long videos (local files or YouTube/Twitch URLs) into viral vertical Shorts, Reels, and TikToks with precision captions, reframing, zooms, AI coaching, and Google Colab T4 GPU NVENC rendering.
---

# ClipMint Studio Skill for Google Antigravity

Use the `clipmint-studio` MCP server tools to inspect, analyze, edit, and render short-form videos:

1. Call `get_system_status` first to verify FFmpeg, local NVENC/Whisper availability, AI status, and Google Colab CLI auth.
2. Call `create_project_from_source(source, prompt, language)` with either a local path or URL and natural-language instructions (e.g. `"5 funny clips around 35s, webcam on top, bounce captions in yellow, cut dead air"`).
3. Call `find_clips_for_project(project_id)` to rank moments (or review the handoff JSON bundle from the UI).
4. Call `generate_clip_coach_seo(project_id, clip_id)` for A/B hooks, tips, and platform copy.
5. Call `render_clip_now(project_id, clip_id, target="colab_t4", quality="t4_ultra")` for maximum-quality T4 GPU NVENC P7 rendering (or `local_cpu` / `local_gpu` fallback).
6. Call `stop_colab_gpu()` when done so idle Colab compute units are released!

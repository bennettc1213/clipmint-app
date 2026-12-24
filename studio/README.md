# ClipMint Studio

A clean-room, upgraded AI video clipper combining the modern Studio aesthetic of `clipmint-app` with the full creator powerhouse features, **first-class Google Antigravity integration**, and **best-potential Google Colab T4 GPU NVENC rendering** via `colab` CLI.

## Launch

```bash
cd clipmint-studio
chmod +x start.sh
./start.sh
```

Open `http://127.0.0.1:8787`.

## Key Features

- **Unified Modern Studio UI**: Dark/light/system theme, Create, Library & Channel Profiles, Ranked Clips Grid with 6-factor scorecards (`Hook`, `Moment`, `Look`, `Energy`, `Pace`, `Chat`), Transcript Studio, **8-tab Precision NLE Editor** with CapCut-style multi-track timeline (`Split`, `Delete`, `Speed 0.5×–3×`, `Volume 0–200%`, `Undo/Redo`, waveform, zoom keyframes), Brand & Asset Libraries, AI & Antigravity Hub, Export & Publish Calendar, and Colab T4 GPU Studio.
- **Google Antigravity Support (3 ways)**:
  1. **Antigravity CLI (`agy -p --output-format json`)** & **`google-antigravity` Python SDK** as provider #1 in the fallback ladder.
  2. **Interactive Handoff Bundle** — zero API keys needed: export prompt JSON, paste Antigravity's response back to import ranked clips.
  3. **FastMCP Server + `SKILL.md`** (`.agents/skills/clipmint-studio/SKILL.md` and `.agents/mcp_config.example.json`) so Antigravity agents can inspect, rank, coach, and render clips directly.
- **Google Colab T4 GPU Rendering (`colab` CLI 0.8.1)**:
  - Non-blocking auth probe (never hangs on OAuth stdin prompts).
  - Warm reusable T4 session (keeps Whisper `large-v3-turbo` fp16 + CUDA libs hot!) with idle auto-stop & one-click Stop.
  - Datacenter `yt-dlp` download on Colab (zero home upload bottleneck for URLs).
  - Best-potential Turing T4 NVENC flags: `h264_nvenc` / `hevc_nvenc`, preset `p7`, `tune hq`, VBR CQ, Spatial + Temporal AQ, Lookahead 32, B-frames, optional 10-bit HEVC, CUDA decode, and **2-pass EBU R128 `loudnorm`**.
  - Automatic graceful fallback to Local NVENC / Local CPU (`libx264`).
- **Full Creator Control**:
  - Plain-English prompt parser + exact timestamp cuts (`cut 14:45 to 15:30`).
  - 9 animated ASS caption styles, 10 bundled fonts, word-level editing + global Find & Replace, **Hindi → Hinglish**, RTL support (Arabic/Urdu), translation.
  - Smart loudness-aware dead-air cutting (preserves dramatic beats), filler removal, cold-open hook replay + white flash, auto punch-ins, **gameplay action-zoom finder**, manual aimed zooms, **mark webcam box** (+ apply to all clips), two-speaker split, platform safe-zone overlay.
  - Mid/side stereo voice boost over game audio, sidechain music ducking, built-in synthesized SFX + custom trigger-word sounds (`bruh.mp3`), reaction meme library by mood, local/stock B-roll (Pexels/Pixabay), Style Match from reference videos, Brand kits & end-card CTA.

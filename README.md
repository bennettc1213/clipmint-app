<p align="center"><img src="web/icons/icon-192.png" width="88" alt="Clipmint"></p>

<h1 align="center">Clipmint</h1>
<p align="center"><b>A free, open-source AI video clipper.</b><br>Long video in. Captioned, reframed, vertical clips out.<br>Runs on your own computer — your video never gets uploaded.</p>

<p align="center">
  <a href="https://bennettc1213.github.io/clipmint-app/"><b>▶ Open Clipmint in your browser</b></a> ·
  <a href="https://github.com/bennettc1213/clipmint-app/releases/latest"><b>⬇ Download the app</b></a>
</p>

---

## Get Clipmint

### Direct downloads (always the latest version)

| Your device | Download |
| --- | --- |
| **Windows 10 / 11** (most PCs) | [⬇ Clipmint-Windows-x64.exe](https://github.com/bennettc1213/clipmint-app/releases/latest/download/Clipmint-Windows-x64.exe) |
| **Windows on ARM** (Snapdragon / Surface Pro X) | [⬇ Clipmint-Windows-arm64.exe](https://github.com/bennettc1213/clipmint-app/releases/latest/download/Clipmint-Windows-arm64.exe) |
| **Windows, no install** | [⬇ Clipmint-Windows-Portable.exe](https://github.com/bennettc1213/clipmint-app/releases/latest/download/Clipmint-Windows-Portable.exe) |
| **macOS** (Intel and Apple silicon) | [⬇ Clipmint-macOS.dmg](https://github.com/bennettc1213/clipmint-app/releases/latest/download/Clipmint-macOS.dmg) |
| **Linux x64** | [⬇ AppImage](https://github.com/bennettc1213/clipmint-app/releases/latest/download/Clipmint-Linux-x64.AppImage) · [⬇ .deb](https://github.com/bennettc1213/clipmint-app/releases/latest/download/Clipmint-Linux-x64.deb) |
| **Linux ARM64** (Raspberry Pi 4/5, ARM laptops) | [⬇ AppImage](https://github.com/bennettc1213/clipmint-app/releases/latest/download/Clipmint-Linux-arm64.AppImage) |
| **ChromeOS / Chromebook** | [Web app](https://bennettc1213.github.io/clipmint-app/) → Install, or the Linux [.deb](https://github.com/bennettc1213/clipmint-app/releases/latest/download/Clipmint-Linux-x64.deb) |
| **Android** | [Web app](https://bennettc1213.github.io/clipmint-app/) in Chrome → ⋮ → Install app |
| **iPhone / iPad** | [Web app](https://bennettc1213.github.io/clipmint-app/) in Safari → Share → Add to Home Screen |
| **Anything with a browser, offline** | [⬇ Clipmint-Web.zip](https://github.com/bennettc1213/clipmint-app/releases/latest/download/Clipmint-Web.zip) (run locally, see below) |

The desktop app checks for new versions when it opens and shows an **Update available** button that downloads the right file for your computer.

**Opening on a Mac:** Clipmint isn't from the App Store, so the first time macOS blocks it.
1. Open the DMG and drag **Clipmint** into **Applications**.
2. Open it once (macOS says it can't verify it), then go to **System Settings → Privacy & Security**, scroll down and click **Open Anyway**. You only do this once.
3. If it says Clipmint **"is damaged and can't be opened"** (older downloads), open **Terminal** and run `xattr -cr /Applications/Clipmint.app`, then open it again.

All versions: [Releases page](https://github.com/bennettc1213/clipmint-app/releases)

## What it does

- **Paste a YouTube or Twitch link** (desktop app): picks 720p, 1080p or the best quality and downloads it on your computer with [yt-dlp](https://github.com/yt-dlp/yt-dlp) and ffmpeg, which the app fetches from their official releases the first time and keeps updated. Only use videos you own or have permission to clip. Downloads are kept in the app's data folder for 3 days.
- **Transcription quality**: *Accurate* (default) uses Whisper Base and *Best* uses Whisper Small. Each downloads once (~80 MB / ~250 MB) and is cached; *Fast* uses the built-in Whisper Tiny. English uses the English-only versions, which are more accurate for fast speech.
- **Split screen** (facecam + gameplay, works on any video): the facecam is found automatically; in *Frame* draw a facecam box and a gameplay box on the picture, pick 50/50, 40/60, 30/70 or any split, and put the facecam on top or bottom.
- **Frame-perfect export**: every frame is rendered and encoded (H.264, 1080×1920, 30 fps, ~10 Mbps), so clips are smooth even on slow computers. Browsers without WebCodecs fall back to real-time recording.
- **Exports save automatically**: the desktop app saves to *Downloads › Clipmint* (with a *Show in folder* button); the web version downloads the file.
- **Fix any mis-transcribed word**: open a clip → *Captions* → type the right word, or double-click a caption on the video (✎ *Edit text*). One click fixes the same mistake in every clip, and fixes are saved.

- **Finds the best moments** — transcribes the whole video, then picks standalone clips that start on a hook and end on a payoff.
- **Virality score** — 0–99 per clip, broken into hook, flow, value and trend.
- **Auto reframe** — face tracking keeps the speaker in a 9:16, 1:1 or 16:9 frame; two speakers switch to split screen.
- **9 animated caption styles** — AI keyword highlights, emojis, edit any word, translate captions into 10 languages.
- **Smart edits** — pause removal (jump cuts), punch-in zooms, subtle sound effects, hook title, progress bar.
- **Transcript studio** — search everything that was said, highlight a passage, and turn it into a clip.
- **AI coach** — tips, 3 hook-title variants, a better start/end, and post copy for TikTok, Reels, Shorts, LinkedIn and X.
- **Brand kits** — logo watermark, end-card call to action, unlimited saved brands.
- **Audio** — voice enhance and background music that ducks under speech.
- **Timeline editor** — CapCut-style: split (S), delete pieces, drag to trim, per-piece speed (0.5x–3x) and volume, undo/redo.
- **Elements** — titles, text, label pills, highlighter, lower thirds, number badges, part labels, arrows, circles, underlines, boxes, TikTok-style comment replies, subscribe and follow buttons, emoji stickers. Drag them on the preview, time them on the timeline.
- **B-roll** — drop in your own images or video as full-screen cutaways or picture-in-picture, with a slow Ken Burns zoom.
- **Look** — 8 color presets, brightness, contrast, saturation, vignette, film grain, cinematic bars, and transitions at your cuts (zoom punch, flash, whip, glitch, dip to black).
- **Export** — 1080p MP4 (or WebM), export all clips at once, cover images, SRT captions.
- **Nothing expires** — transcripts are saved on your device, so re-opening a video is instant.

## AI for clip picking (optional, free options)

Clipmint works fully offline with a built-in scorer. For much better picks and the AI coach, click the badge at the top right and connect a provider. Your key is stored only in your browser and sent only to that provider.

| Provider | Cost | Get a key |
| --- | --- | --- |
| Groq | Free tier | [console.groq.com/keys](https://console.groq.com/keys) |
| Google Gemini | Free tier | [aistudio.google.com/apikey](https://aistudio.google.com/apikey) |
| Claude API (Anthropic) | Paid per use | [console.anthropic.com](https://console.anthropic.com/settings/keys) |
| OpenAI | Paid per use | [platform.openai.com](https://platform.openai.com/api-keys) |
| OpenRouter | Some free models | [openrouter.ai/keys](https://openrouter.ai/keys) |

Click **Connect** after pasting a key; Clipmint lists the models your key can use and picks a sensible one.

## Privacy

Transcription, face tracking, editing and rendering all run on your device. Your video is never uploaded. If you connect an AI provider, only the transcript text is sent to it.

## Requirements

- A recent Chrome, Edge, Firefox, Safari, Brave, Arc or Opera (2023 or newer). Chrome and Edge give the smoothest export.
- 8 GB of RAM recommended for videos over an hour.
- **Long videos (Twitch VODs, podcasts, 2+ hours, multi-GB):** MP4, MOV, MKV and WebM are read a few MB at a time, so file size doesn't matter (a 2-hour file takes ~30 s to read). Other formats the player can open, including OBS fragmented/hybrid MP4, are read by playing them silently at 4× (about 30 min for 2 hours). Transcribing then takes roughly 10–30 min for 2 hours and is saved, so re-opening the same file is instant.
- Export runs in real time: a 60-second clip takes about 60 seconds. Keep the tab visible while it renders.

## Build from source

```bash
# web app: any static server
cd web && python3 -m http.server 8080

# desktop app
cd desktop && npm install && npm start      # run
npx electron-builder --publish never        # build for your OS
```

Pushing a tag like `v1.0.1` builds the Windows, macOS and Linux apps on GitHub Actions and attaches them to a release. Pushing to `main` redeploys the web app to GitHub Pages.

## Credits

Made by [BencStudio](https://www.youtube.com/@BencStudio). Built with Claude. Third-party components and their licenses are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Optional: ClipMint Studio (`studio/`)

For creators who want a local Python + FFmpeg/`libass` companion with **Google Antigravity** support (`agy` CLI / SDK / Handoff JSON + FastMCP server & `SKILL.md`), **Google Colab T4 GPU NVENC rendering** (via `colab` CLI), and expanded editing controls (plain-English prompt parsing, 2-pass `loudnorm`, mid/side voice boost, action zooms, Hinglish/RTL captions, multi-provider AI fallback, style matching, channel profiles, and post calendar), see [`studio/README.md`](studio/README.md).

The existing browser/PWA (`web/`) and Electron desktop app (`desktop/`) remain completely unchanged.

MIT License.

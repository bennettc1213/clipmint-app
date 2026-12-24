"""Plain-English prompt parser -> ParsedPromptSpec (clip counts, lengths, exact spans, styles, edits)."""
from __future__ import annotations

import re

from ..models import ParsedPromptSpec


def _to_seconds(tok: str) -> float:
    parts = [float(x) for x in tok.strip().split(":")]
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    return parts[0]


def parse_plain_prompt(prompt: str) -> ParsedPromptSpec:
    spec = ParsedPromptSpec(raw_prompt=prompt.strip())
    if not prompt.strip():
        return spec
    low = prompt.lower()
    tags: list[str] = []

    # Exact timestamp spans: "cut 14:45 to 15:30" or "01:10-02:00"
    span_re = re.compile(r"(?:cut\s+|clip\s+|from\s+)?(\d{1,2}:\d{2}(?::\d{2})?)\s*(?:to|-|–)\s*(\d{1,2}:\d{2}(?::\d{2})?)")
    for m in span_re.finditer(low):
        s, e = _to_seconds(m.group(1)), _to_seconds(m.group(2))
        if e > s + 1.0:
            spec.exact_spans.append((round(s, 2), round(e, 2)))
            tags.append(f"Exact span {m.group(1)}–{m.group(2)}")

    # Clip count: "5 clips", "3 podcast clips", "give me 2 funny ones and 2 where..."
    if not spec.exact_spans:
        m_cnt = re.search(r"\b(\d{1,2})\s+(?:[a-z-]+\s+){0,2}(?:clips?|shorts?|reels?|tiktoks?)\b", low)
        if m_cnt:
            spec.num_clips = max(1, min(50, int(m_cnt.group(1))))
            spec.auto_clips = False
            tags.append(f"{spec.num_clips} clips")
        else:
            ones = re.findall(r"\b(\d{1,2})\s+(?:funny|hype|best|viral|crazy|epic|good|short|advice|tip|hot take)", low)
            if ones:
                total = sum(int(x) for x in ones)
                spec.num_clips = max(1, min(50, total))
                spec.auto_clips = False
                tags.append(f"{spec.num_clips} clips")

    # Duration: "around 30s", "30-60s", "under 45 sec", "more than a minute"
    m_rng = re.search(r"(\d{1,3})\s*(?:to|-|–)\s*(\d{1,3})\s*(?:s|sec|secs|seconds?)\b", low)
    if m_rng:
        a, b = float(m_rng.group(1)), float(m_rng.group(2))
        spec.min_duration, spec.max_duration = min(a, b), max(a, b)
        tags.append(f"{int(spec.min_duration)}–{int(spec.max_duration)}s")
    else:
        m_dur = re.search(r"(?:around|about|~)?\s*(\d{1,3})\s*(?:s|sec|secs|seconds?)\b", low)
        if m_dur:
            target = float(m_dur.group(1))
            if "under" in low or "less than" in low:
                spec.min_duration, spec.max_duration = 10.0, target
                tags.append(f"Under {int(target)}s")
            elif "over" in low or "more than" in low:
                spec.min_duration, spec.max_duration = target, min(180.0, target + 45.0)
                tags.append(f"Over {int(target)}s")
            else:
                spec.min_duration = max(10.0, target - 10.0)
                spec.max_duration = min(180.0, target + 12.0)
                tags.append(f"~{int(target)}s")
        elif "under a minute" in low:
            spec.min_duration, spec.max_duration = 15.0, 58.0
            tags.append("Under 60s")
        elif "over a minute" in low or "more than a minute" in low:
            spec.min_duration, spec.max_duration = 60.0, 120.0
            tags.append("60–120s")

    # Content kind
    kind_map = {
        "stream": ("stream", "twitch", "gaming", "gameplay", "fortnite", "valorant", "gta", "minecraft"),
        "podcast": ("podcast", "interview", "episode", "guest"),
        "vlog": ("vlog", "travel", "day in my life"),
        "tutorial": ("tutorial", "guide", "how to", "lesson", "explained", "educational"),
        "sports": ("sports", "fight", "ufc", "football", "soccer", "nba", "knockout", "goal"),
        "comedy": ("comedy", "standup", "funny", "roast"),
    }
    for k, kws in kind_map.items():
        if any(kw in low for kw in kws):
            spec.content_kind = k  # type: ignore[assignment]
            tags.append(f"Kind: {k}")
            break

    # Aspect ratio & resolution (use digit boundaries so timestamps like 01:15 don't match 1:1)
    if re.search(r"(?<!\d)9:16(?!\d)", low) or any(p in low for p in ("vertical", "for shorts", "tiktok", "reels")):
        spec.aspect = "9:16"
        tags.append("9:16 Vertical")
    elif re.search(r"(?<!\d)4:5(?!\d)", low):
        spec.aspect = "4:5"
        tags.append("4:5 Portrait")
    elif re.search(r"(?<!\d)1:1(?!\d)", low) or "square" in low:
        spec.aspect = "1:1"
        tags.append("1:1 Square")
    elif re.search(r"(?<!\d)16:9(?!\d)", low) or any(p in low for p in ("landscape", "horizontal", "wide")):
        spec.aspect = "16:9"
        tags.append("16:9 Wide")

    for res in ("720p", "1080p", "1440p"):
        if res in low:
            spec.resolution = res  # type: ignore[assignment]
            tags.append(res)
            break

    # Layout
    if any(p in low for p in ("webcam on top", "webcam at the top", "camera above", "stacked")):
        spec.layout = "stacked"
        tags.append("Webcam + Gameplay")
    elif any(p in low for p in ("split screen", "two speakers", "both speakers")):
        spec.layout = "split"
        tags.append("Two-speaker split")
    elif any(p in low for p in ("follow my face", "follow face", "face track")):
        spec.layout = "fill"
        tags.append("Follow face")
    elif any(p in low for p in ("blurred background", "fit frame")):
        spec.layout = "fit"
        tags.append("Blur fit")
    elif any(p in low for p in ("center crop", "gameplay only", "no webcam")):
        spec.layout = "center"
        tags.append("Center crop")

    # Captions
    if any(p in low for p in ("no captions", "captions off", "subtitles off", "without captions")):
        spec.caption_style = "off"
        tags.append("Captions off")
    else:
        for sty in ("hustle", "bounce", "highlight", "neon", "deepdive", "karaoke", "cinema", "marker", "clean"):
            if sty in low:
                spec.caption_style = sty  # type: ignore[assignment]
                tags.append(f"Captions: {sty}")
                break
        if "comic" in low or "punch" in low and not spec.caption_style:
            spec.caption_style = "bounce"
            tags.append("Captions: bounce")

    fonts = ("montserrat", "anton", "bebas", "poppins", "archivo", "luckiest", "bangers", "marker")
    font_proper = {
        "montserrat": "Montserrat", "anton": "Anton", "bebas": "Bebas Neue", "poppins": "Poppins",
        "archivo": "Archivo Black", "luckiest": "Luckiest Guy", "bangers": "Bangers", "marker": "Permanent Marker",
    }
    for f in fonts:
        if f in low:
            spec.caption_font = font_proper[f]
            tags.append(f"Font: {spec.caption_font}")
            break

    colors = {"yellow": "#ffd600", "green": "#2bff88", "red": "#ff4d4d", "blue": "#00e5ff", "cyan": "#00e5ff", "purple": "#c084fc", "pink": "#ff3df0", "orange": "#ff7a33", "gold": "#ffcc33", "white": "#ffffff"}
    for cname, hexv in colors.items():
        if re.search(rf"\b{cname}\b", low):
            spec.caption_color = hexv
            tags.append(f"Highlight: {cname}")
            break

    if "top caption" in low or "captions at the top" in low or "at the top" in low:
        spec.caption_position = "top"
        tags.append("Captions top")
    elif "middle caption" in low or "captions in the middle" in low:
        spec.caption_position = "middle"
        tags.append("Captions middle")
    elif "bottom caption" in low or "captions at the bottom" in low:
        spec.caption_position = "bottom"
        tags.append("Captions bottom")

    if "huge caption" in low or "huge subtitle" in low:
        spec.caption_size_pct = 140
        tags.append("Huge captions")
    elif "big caption" in low or "large caption" in low:
        spec.caption_size_pct = 122
        tags.append("Big captions")
    elif "small caption" in low or "small subtitle" in low:
        spec.caption_size_pct = 80
        tags.append("Small captions")

    if any(p in low for p in ("no black box", "no dark box", "no caption box")):
        spec.caption_box = False
        tags.append("No caption box")

    # Smart edits
    if any(p in low for p in ("keep the pauses", "no jump cuts", "dont cut pauses", "don't cut pauses")):
        spec.cut_pauses = False
        tags.append("Keep pauses")
    elif any(p in low for p in ("cut pauses", "cut the pauses", "cut dead air", "remove dead air", "jump cuts")):
        spec.cut_pauses = True
        tags.append("Cut dead air")

    if any(p in low for p in ("no zooms", "no punch-ins", "no punch ins")):
        spec.punch_ins = False
        tags.append("No punch-ins")
    if any(p in low for p in ("follow the action", "action zoom", "zoom in on the fights")):
        spec.action_zooms = True
        tags.append("Action zooms")
    if any(p in low for p in ("no hook line", "remove hook text", "no hook text")):
        spec.hook_line_enabled = False
        tags.append("No hook line")
    if any(p in low for p in ("title at the top", "title card", "persistent title")):
        spec.persistent_title = True
        tags.append("Persistent title")
    if any(p in low for p in ("cold open", "hook replay", "teaser start")):
        spec.cold_open_replay = True
        tags.append("Cold-open replay")
    if "no emoji" in low:
        spec.emoji = False
    elif "add emoji" in low or "with emoji" in low:
        spec.emoji = True
        tags.append("Emoji pops")

    # Audio
    if "no music" in low:
        spec.music_enabled = False
    elif "background music" in low or "add music" in low:
        spec.music_enabled = True
        tags.append("Music bed")

    if any(p in low for p in ("no sound effects", "no sfx")):
        spec.sfx_mode = "off"
    elif any(p in low for p in ("punchy sfx", "meme sounds", "loud sfx")):
        spec.sfx_mode = "punchy"
        tags.append("Punchy SFX")
    elif any(p in low for p in ("sound effects", "sfx")):
        spec.sfx_mode = "subtle"
        tags.append("Subtle SFX")

    if any(p in low for p in ("way louder voice", "strong voice boost", "max voice")):
        spec.voice_boost = "strong"
        tags.append("Strong voice boost")
    elif any(p in low for p in ("louder voice", "voice boost", "hear me over the game")):
        spec.voice_boost = "light"
        tags.append("Voice boost")
    elif "no voice boost" in low:
        spec.voice_boost = "off"

    # Extract focus topic hint if present
    focus_m = re.search(r"(?:about|where|when)\s+([a-z0-9 ',]{4,60})", low)
    if focus_m:
        spec.focus_queries.append(focus_m.group(1).strip())

    spec.summary_tags = tags
    return spec

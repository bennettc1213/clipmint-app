"""AI Coach, platform SEO generator, caption translation, and Hinglish transliteration."""
from __future__ import annotations

from typing import Any, Optional

from ..config import AppSettings, load_settings
from ..engine.captions import devanagari_to_hinglish
from ..models import ClipRecipe, SeoCopy, TranscriptSegment, WordTiming
from .providers import generate_json


def _clip_transcript(clip: ClipRecipe, segments: list[TranscriptSegment], pad_s: float = 6.0) -> str:
    lines = [
        f"[{sg.s:.1f}-{sg.e:.1f}] {sg.text}"
        for sg in segments
        if sg.e > clip.start - pad_s and sg.s < clip.end + pad_s
    ]
    return "\n".join(lines)[:8000]


def review_clip_with_ai(clip: ClipRecipe, segments: list[TranscriptSegment], settings: Optional[AppSettings] = None) -> tuple[SeoCopy, str]:
    settings = settings or load_settings()
    tx = _clip_transcript(clip, segments)
    prompt = f"""You are a viral short-form video coach reviewing this clip ({clip.start:.1f}s to {clip.end:.1f}s, title="{clip.title}").
Return STRICT JSON:
{{
  "coach_tips": ["3-4 specific concrete improvements"],
  "hook_variants": ["3 punchy A/B hook titles (<=6 words)"],
  "suggested_start": {clip.start:.1f},
  "suggested_end": {clip.end:.1f},
  "youtube_title": "Optimized Shorts title (<65 chars)",
  "youtube_description": "Engaging 2-line description with hashtags",
  "youtube_tags": ["tag1","tag2","tag3","tag4","tag5"],
  "tiktok_caption": "TikTok caption + hashtags",
  "reels_caption": "Instagram Reels caption + hashtags",
  "linkedin_post": "Short punchy LinkedIn post",
  "x_post": "Short X/Twitter post (<260 chars)"
}}

Transcript around clip:
{tx}"""
    try:
        data, used = generate_json(prompt, settings=settings)
        if not isinstance(data, dict):
            raise ValueError("Expected JSON object")
        seo = SeoCopy(
            youtube_title=str(data.get("youtube_title") or clip.title)[:100],
            youtube_description=str(data.get("youtube_description") or ""),
            youtube_tags=[str(t) for t in (data.get("youtube_tags") or [])][:15],
            tiktok_caption=str(data.get("tiktok_caption") or ""),
            reels_caption=str(data.get("reels_caption") or ""),
            linkedin_post=str(data.get("linkedin_post") or ""),
            x_post=str(data.get("x_post") or ""),
            hook_variants=[str(h) for h in (data.get("hook_variants") or [])][:4],
            coach_tips=[str(t) for t in (data.get("coach_tips") or [])][:6],
            suggested_start=float(data["suggested_start"]) if data.get("suggested_start") is not None else None,
            suggested_end=float(data["suggested_end"]) if data.get("suggested_end") is not None else None,
        )
        return seo, used
    except Exception:
        # Clean deterministic fallback when offline
        title = clip.title
        seo = SeoCopy(
            youtube_title=title[:65],
            youtube_description=f"{title}\n\n#shorts #viral #clips",
            youtube_tags=["shorts", "viral", "clips", "reels", "tiktok"],
            tiktok_caption=f"{title} — wait for the ending! #fyp #viral #clips",
            reels_caption=f"{title}\n\nSave this for later. #reels #viral #creator",
            linkedin_post=f"{title}\n\nA short takeaway worth sharing.",
            x_post=f"{title} 🧵",
            hook_variants=[
                clip.hook_title or "WAIT FOR THIS",
                f"Nobody tells you this about {title.split()[0] if title else 'this'}",
                "Stop scrolling — listen to this",
            ],
            coach_tips=[
                "Tighten the first 1.5s so the viewer hears the main hook immediately.",
                "Enable punch-in zooms on your sharpest emphasis line.",
                "Test a high-contrast 3-word hook line across the top.",
            ],
        )
        return seo, "offline"


def translate_clip_words(words: list[WordTiming], target_language: str, settings: Optional[AppSettings] = None) -> tuple[list[WordTiming], str]:
    settings = settings or load_settings()
    if target_language.lower() == "original" or not words:
        return words, "none"
    if target_language.lower() == "hinglish":
        # Try AI first for accurate English loanword spelling; fall back to rule-based
        try:
            joined = " | ".join(f"{i}:{w.w}" for i, w in enumerate(words[:120]))
            data, used = generate_json(
                f"Transliterate each Hindi/Devanagari word to natural Roman Hinglish (keep English words spelled properly, e.g. गेम->game). Return JSON {{\"words\":[\"w0\",\"w1\",...]}} with exact length {len(words[:120])}.\n{joined}",
                settings=settings,
            )
            arr = data.get("words", []) if isinstance(data, dict) else []
            if len(arr) == len(words[:120]):
                out = [w.model_copy(update={"w": str(nw)}) for w, nw in zip(words[:120], arr)] + words[120:]
                return out, used
        except Exception:
            pass
        return [w.model_copy(update={"w": devanagari_to_hinglish(w.w)}) for w in words], "rule_hinglish"

    full_text = " ".join(w.w for w in words)
    prompt = f"""Translate the following short-video caption text cleanly into {target_language}. Preserve punchy spoken tone.
Return STRICT JSON: {{"translated":"..."}}

Text:
{full_text}"""
    data, used = generate_json(prompt, settings=settings)
    translated = str(data.get("translated") or "").strip() if isinstance(data, dict) else ""
    if not translated:
        raise RuntimeError("Translation returned empty text.")
    parts = translated.split()
    total_s, total_e = words[0].s, words[-1].e
    dur = max(0.2, total_e - total_s)
    weights = [max(2, len(p) + 1) for p in parts]
    wsum = float(sum(weights))
    t = total_s
    out_w: list[WordTiming] = []
    for p, wt in zip(parts, weights):
        wd = dur * (wt / wsum)
        out_w.append(WordTiming(w=p, s=round(t, 3), e=round(t + wd, 3)))
        t += wd
    return out_w, used

"""Content-kind playbooks, offline heuristic scorer, parallel chunked AI clip ranker, and 6-factor Scorecard."""
from __future__ import annotations

import math
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Optional

from ..config import AppSettings, load_settings
from ..models import (
    ClipRecipe,
    ContentKind,
    ParsedPromptSpec,
    Scorecard,
    SeoCopy,
    TranscriptSegment,
    VideoPiece,
)
from .providers import generate_json

PLAYBOOKS: dict[str, str] = {
    "stream": "Prioritize genuine streamer reactions (shock, rage, laughs, hype wins/fails) where the streamer responds to gameplay, NOT flat narration.",
    "podcast": "Prioritize bold hot takes, confessions, sharp disagreements, surprising insights, and stories that open on the answer rather than the setup question.",
    "vlog": "Prioritize narrative payoffs, plans going wrong, genuine first-time reactions, and visually distinct moments.",
    "tutorial": "Prioritize one self-contained actionable tip, a common costly mistake + fix, or a clear step-by-step revelation.",
    "sports": "Prioritize clutch plays, goals, knockouts, buzzer-beaters, and peak commentator energy.",
    "comedy": "Prioritize punchlines, escalating bits, crowd breaks, and clean comedic timing (never cut off the laugh).",
    "talking_head": "Prioritize contrarian hooks, clear frameworks, emotional truths, and strong scroll-stopping opening sentences.",
}

HOOK_SIGNALS = {
    "secret", "mistake", "never", "always", "stop", "truth", "nobody", "everyone",
    "why", "how", "what", "wait", "actually", "crazy", "insane", "money", "million",
    "biggest", "worst", "best", "problem", "warning", "listen", "here's", "imagine",
}

REACTION_MOODS = {
    "funny": ("laugh", "hilarious", "joke", "funny", "bro", "dead", "lmao"),
    "scared": ("scared", "scream", "jump", "horror", "what was that", "creepy"),
    "hype": ("let's go", "insane", "clutch", "won", "no way", "crazy", "boom"),
    "fail": ("fail", "lost", "died", "broke", "mistake", "ruined", "oops"),
    "shock": ("shock", "wait", "unbelievable", "omg", "seriously", "actually"),
}


def detect_content_kind(title: str, segments: list[TranscriptSegment]) -> ContentKind:
    sample = (title + " " + " ".join(s.text for s in segments[:40])).lower()
    if any(w in sample for w in ("chat", "gameplay", "gta", "valorant", "fortnite", "minecraft", "boss fight", "respawn", "stream")):
        return "stream"
    if any(w in sample for w in ("podcast", "guest", "episode", "thanks for having me", "interview")):
        return "podcast"
    if any(w in sample for w in ("step 1", "tutorial", "how to", "let me show you", "mistake", "setting")):
        return "tutorial"
    if any(w in sample for w in ("goal", "knockout", "round", "touchdown", "overtime", "penalty")):
        return "sports"
    if any(w in sample for w in ("flight", "hotel", "vlog", "today we're going", "airport")):
        return "vlog"
    if any(w in sample for w in ("joke", "punchline", "roast", "standup", "crowd")):
        return "comedy"
    return "talking_head"


def guess_reaction_mood(text: str) -> Optional[str]:
    low = text.lower()
    best_mood = None
    best_hits = 0
    for mood, kws in REACTION_MOODS.items():
        hits = sum(1 for kw in kws if kw in low)
        if hits > best_hits:
            best_hits = hits
            best_mood = mood
    return best_mood if best_hits >= 1 else None


def compute_grade(score: int) -> str:
    if score >= 85:
        return "Top pick"
    if score >= 70:
        return "Strong"
    if score >= 55:
        return "Worth a look"
    return "Long shot"


def weighted_score(
    hook: int,
    moment: int,
    look: Optional[int] = None,
    energy: Optional[int] = None,
    pace: Optional[int] = None,
    chat: Optional[int] = None,
    weights: Optional[dict[str, float]] = None,
) -> int:
    w = weights or {"hook": 0.30, "moment": 0.30, "look": 0.15, "energy": 0.12, "pace": 0.08, "chat": 0.05}
    pairs = [("hook", hook), ("moment", moment), ("look", look), ("energy", energy), ("pace", pace), ("chat", chat)]
    num = 0.0
    den = 0.0
    for k, v in pairs:
        if v is not None:
            wk = max(0.0, float(w.get(k, 0.0)))
            num += v * wk
            den += wk
    if den <= 0:
        return int(round((hook + moment) / 2))
    return max(1, min(99, int(round(num / den))))


def measure_audio_energy_score(energy_curve: list[float], duration: float, start: float, end: float) -> Optional[int]:
    if not energy_curve or duration <= 0:
        return None
    n = len(energy_curve)
    lo = max(0, int((start / duration) * n))
    hi = min(n, int((end / duration) * n))
    if hi <= lo:
        return None
    seg = energy_curve[lo:hi]
    avg_all = sum(energy_curve) / max(1, len(energy_curve))
    peak = max(seg)
    avg_seg = sum(seg) / max(1, len(seg))
    ratio = (peak * 0.65 + avg_seg * 0.35) / max(0.05, avg_all)
    return max(25, min(99, int(round(48 + ratio * 28))))


def measure_pace_score(segments: list[TranscriptSegment], start: float, end: float) -> Optional[int]:
    words = [w for sg in segments if sg.e > start and sg.s < end for w in sg.words if w.e > start and w.s < end]
    if not words:
        return None
    first_delay = max(0.0, words[0].s - start)
    wps = len(words) / max(1.0, end - start)
    score = 86 - first_delay * 18 + (wps - 2.2) * 8
    return max(25, min(99, int(round(score))))


def _snap_boundaries(segments: list[TranscriptSegment], s: float, e: float, duration: float) -> tuple[float, float]:
    """Snap clip boundaries cleanly to sentence/segment edges."""
    if not segments:
        return round(max(0.0, s), 2), round(min(duration, e), 2)
    start_seg = min(segments, key=lambda sg: abs(sg.s - s))
    end_seg = min(segments, key=lambda sg: abs(sg.e - e))
    ns = start_seg.s if abs(start_seg.s - s) <= 2.5 else s
    ne = end_seg.e if abs(end_seg.e - e) <= 2.8 else e
    if ne <= ns + 4.0:
        ns, ne = s, e
    return round(max(0.0, ns), 2), round(min(duration if duration > 0 else ne, ne), 2)


def _offline_candidates(
    project_id: str,
    segments: list[TranscriptSegment],
    energy_curve: list[float],
    duration: float,
    num_clips: int,
    min_d: float,
    max_d: float,
    weights: dict[str, float],
    focus_queries: list[str],
) -> list[ClipRecipe]:
    """Deterministic zero-API-key viral moment finder using hook words, questions, energy peaks & pacing."""
    if not segments:
        span_end = max(5.0, min(duration or 30.0, max_d))
        return [
            ClipRecipe(
                project_id=project_id,
                title="Opening Highlight",
                hook_title="WAIT FOR THIS",
                start=0.0,
                end=round(span_end, 2),
                pieces=[VideoPiece(start=0.0, end=round(span_end, 2))],
                scorecard=Scorecard(total=62, grade="Worth a look", hook=60, moment=64, why="Offline fallback segment (no speech detected)."),
            )
        ]

    target = max(min_d, min(max_d, (min_d + max_d) / 2.0))
    scored: list[tuple[float, float, float, str, int, int, Optional[int], Optional[int]]] = []
    focus_terms = {t for q in focus_queries for t in re.findall(r"[a-z0-9]+", q.lower()) if len(t) > 2}

    step = max(1, len(segments) // 30)
    for i in range(0, len(segments), step):
        s_t = segments[i].s
        e_t = min(duration if duration > 0 else s_t + target, s_t + target)
        if e_t - s_t < min(8.0, duration * 0.5):
            continue
        ns, ne = _snap_boundaries(segments, s_t, e_t, duration)
        txt = " ".join(sg.text for sg in segments if sg.e > ns and sg.s < ne)
        first_txt = segments[i].text.lower()
        low = txt.lower()
        words_set = set(re.findall(r"[a-z']+", low))

        hook_hits = sum(1 for w in words_set if w in HOOK_SIGNALS)
        first_bonus = 16 if ("?" in first_txt or "!" in first_txt or any(k in first_txt for k in HOOK_SIGNALS)) else 0
        focus_bonus = 18 * sum(1 for t in focus_terms if t in low)
        hook_s = max(35, min(95, 52 + hook_hits * 6 + first_bonus))
        moment_s = max(35, min(95, 54 + low.count("!") * 5 + low.count("?") * 4 + focus_bonus))
        en_s = measure_audio_energy_score(energy_curve, duration, ns, ne)
        pa_s = measure_pace_score(segments, ns, ne)
        tot = weighted_score(hook_s, moment_s, energy=en_s, pace=pa_s, weights=weights)
        scored.append((float(tot), ns, ne, txt, hook_s, moment_s, en_s, pa_s))

    scored.sort(key=lambda x: x[0], reverse=True)
    picked: list[ClipRecipe] = []
    for tot, ns, ne, txt, hs, ms, es, ps in scored:
        if len(picked) >= num_clips:
            break
        if any(not (ne <= c.start + 2.0 or ns >= c.end - 2.0) for c in picked):
            continue
        snippet = txt.split(".")[0].strip()
        title = (snippet[:52] + "…") if len(snippet) > 52 else (snippet or f"Clip {len(picked) + 1}")
        hook_t = " ".join(title.split()[:5]).upper()
        sc = Scorecard(
            total=int(tot),
            grade=compute_grade(int(tot)),
            hook=hs,
            moment=ms,
            energy=es,
            pace=ps,
            why="Strong opening cue and pacing score (offline analyzer).",
            notes=["Connect Google Antigravity or a free Groq/Gemini key for deeper narrative picking."],
            weights=weights,
        )
        picked.append(
            ClipRecipe(
                project_id=project_id,
                title=title,
                hook_title=hook_t,
                start=ns,
                end=ne,
                reaction_mood=guess_reaction_mood(txt),
                pieces=[VideoPiece(start=ns, end=ne)],
                scorecard=sc,
                seo=SeoCopy(youtube_title=title, tiktok_caption=f"{title} #shorts #viral", reels_caption=f"{title} #reels"),
            )
        )
    return picked or _offline_candidates(project_id, segments[:1], energy_curve, duration, 1, 5.0, max(10.0, duration), weights, [])


def find_viral_clips(
    project_id: str,
    title: str,
    segments: list[TranscriptSegment],
    energy_curve: list[float],
    duration: float,
    spec: ParsedPromptSpec,
    content_kind: ContentKind = "auto",
    score_weights: Optional[dict[str, float]] = None,
    settings: Optional[AppSettings] = None,
) -> tuple[list[ClipRecipe], ContentKind, str]:
    """Find ranked standalone clips. Returns (clips, detected_kind, engine_used)."""
    settings = settings or load_settings()
    weights = score_weights or {"hook": 0.30, "moment": 0.30, "look": 0.15, "energy": 0.12, "pace": 0.08, "chat": 0.05}
    eff_kind: ContentKind = detect_content_kind(title, segments) if content_kind == "auto" else content_kind

    # Exact user spans skip AI ranking completely!
    if spec.exact_spans:
        clips = []
        for idx, (s, e) in enumerate(spec.exact_spans):
            s_c = max(0.0, s)
            e_c = min(duration, e) if duration > 0 else e
            if e_c <= s_c + 0.5:
                continue
            clips.append(
                ClipRecipe(
                    project_id=project_id,
                    title=f"Custom Cut {idx + 1}",
                    hook_title="",
                    start=s_c,
                    end=e_c,
                    custom_span=True,
                    pieces=[VideoPiece(start=s_c, end=e_c)],
                    scorecard=Scorecard(total=0, grade="Custom span", hook=0, moment=0, why="Requested exact timestamp range."),
                )
            )
        return clips, eff_kind, "exact_span"

    auto_n = max(2, min(18, int(round(max(4.0, duration / 60.0) / 4.0)))) if duration > 0 else 5
    num_clips = spec.num_clips if (not spec.auto_clips and spec.num_clips) else auto_n
    min_d = spec.min_duration or 25.0
    max_d = spec.max_duration or 65.0
    if duration > 0 and duration < max_d:
        max_d = max(5.0, duration)
        min_d = min(min_d, max(3.0, duration * 0.6))

    # Build transcript chunks (~14k chars each) and rank up to 3 in parallel
    full_lines = [f"[{sg.s:.1f}-{sg.e:.1f}] {sg.text}" for sg in segments]
    chunks: list[str] = []
    cur: list[str] = []
    cur_len = 0
    for line in full_lines:
        if cur and cur_len + len(line) > settings.chunk_chars:
            chunks.append("\n".join(cur))
            cur, cur_len = [], 0
        cur.append(line)
        cur_len += len(line) + 1
    if cur:
        chunks.append("\n".join(cur))

    playbook = PLAYBOOKS.get(eff_kind, PLAYBOOKS["talking_head"])
    focus_note = f"\nUser focus request: {spec.raw_prompt}" if spec.raw_prompt else ""

    def _run_chunk(chunk_text: str) -> tuple[list[dict[str, Any]], str]:
        prompt = f"""Pick up to {min(num_clips, 8)} standalone viral short-form clips from this transcript.
Content kind: {eff_kind}. Rules: {playbook}
Target length: {min_d:.0f}–{max_d:.0f} seconds.{focus_note}

Return STRICT JSON with schema:
{{"clips":[{{"start":12.3,"end":48.1,"title":"Punchy Title (max 60 chars)","hook_title":"3-5 WORD ON-SCREEN HOOK","hook":88,"moment":84,"why":"1 sentence explaining why this clip stops the scroll","notes":["note 1"],"youtube_tags":["tag1","tag2"]}}]}}

Transcript:
{chunk_text}"""
        data, used = generate_json(prompt, settings=settings)
        items = data.get("clips", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
        return items, used

    provider_used = "offline"
    ai_items: list[dict[str, Any]] = []
    if chunks:
        try:
            with ThreadPoolExecutor(max_workers=min(3, len(chunks))) as ex:
                results = list(ex.map(_run_chunk, chunks[:6]))
            for items, used in results:
                ai_items.extend(items)
                provider_used = used
        except Exception:
            ai_items = []

    if not ai_items:
        return _offline_candidates(project_id, segments, energy_curve, duration, num_clips, min_d, max_d, weights, spec.focus_queries), eff_kind, "offline"

    candidates: list[ClipRecipe] = []
    for raw in ai_items:
        try:
            rs, re_t = float(raw.get("start", 0)), float(raw.get("end", 0))
            if re_t <= rs + 4.0:
                continue
            ns, ne = _snap_boundaries(segments, rs, re_t, duration)
            txt = " ".join(sg.text for sg in segments if sg.e > ns and sg.s < ne)
            hs = max(1, min(99, int(raw.get("hook", 72))))
            ms = max(1, min(99, int(raw.get("moment", 72))))
            en_s = measure_audio_energy_score(energy_curve, duration, ns, ne)
            pa_s = measure_pace_score(segments, ns, ne)
            tot = weighted_score(hs, ms, energy=en_s, pace=pa_s, weights=weights)
            title_c = str(raw.get("title") or "Highlight Clip")[:80]
            hook_c = str(raw.get("hook_title") or "")[:48]
            notes = [str(n) for n in (raw.get("notes") or [])][:4]
            tags = [str(t) for t in (raw.get("youtube_tags") or [])][:10]
            candidates.append(
                ClipRecipe(
                    project_id=project_id,
                    title=title_c,
                    hook_title=hook_c,
                    start=ns,
                    end=ne,
                    reaction_mood=guess_reaction_mood(txt + " " + title_c),
                    pieces=[VideoPiece(start=ns, end=ne)],
                    scorecard=Scorecard(
                        total=tot,
                        grade=compute_grade(tot),
                        hook=hs,
                        moment=ms,
                        energy=en_s,
                        pace=pa_s,
                        why=str(raw.get("why") or ""),
                        notes=notes,
                        weights=weights,
                    ),
                    seo=SeoCopy(
                        youtube_title=title_c,
                        youtube_tags=tags,
                        tiktok_caption=f"{title_c} {' '.join('#' + t.replace(' ', '') for t in tags[:4])}".strip(),
                        reels_caption=f"{title_c} {' '.join('#' + t.replace(' ', '') for t in tags[:4])}".strip(),
                    ),
                )
            )
        except Exception:
            continue

    candidates.sort(key=lambda c: c.scorecard.total, reverse=True)
    dedup: list[ClipRecipe] = []
    for c in candidates:
        if len(dedup) >= num_clips:
            break
        if any(not (c.end <= p.start + 3.0 or c.start >= p.end - 3.0) for p in dedup):
            continue
        dedup.append(c)
    if not dedup:
        return _offline_candidates(project_id, segments, energy_curve, duration, num_clips, min_d, max_d, weights, spec.focus_queries), eff_kind, "offline"
    return dedup, eff_kind, provider_used


def build_handoff_prompt(title: str, segments: list[TranscriptSegment], spec: ParsedPromptSpec, kind: ContentKind) -> str:
    """Create a copy-paste prompt bundle for Google Antigravity Chat / IDE when no CLI/API key is used."""
    lines = [f"[{sg.s:.1f}-{sg.e:.1f}] {sg.text}" for sg in segments]
    transcript = "\n".join(lines)[:40000]
    return f"""You are ClipMint Studio's viral editor agent inside Google Antigravity.
Analyze this video transcript ("{title}", kind={kind}, user request="{spec.raw_prompt or 'best viral clips'}")
and return ONLY valid JSON matching this exact schema:

```json
{{
  "clips": [
    {{
      "start": 12.3,
      "end": 48.1,
      "title": "Punchy Title",
      "hook_title": "3-5 WORD HOOK",
      "hook": 88,
      "moment": 84,
      "why": "One sentence reason this stops the scroll",
      "notes": ["actionable edit tip"],
      "youtube_tags": ["shorts", "viral"]
    }}
  ]
}}
```

Transcript:
{transcript}"""

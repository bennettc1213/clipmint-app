"""Deterministic edit-plan compiler: dead-air jump cuts, fillers, cold open, punch-in zooms, and timeline mapping."""
from __future__ import annotations

import re
from typing import Any

from ..models import ClipRecipe, VideoPiece, WordTiming, ZoomKeyframe

EMPHASIS_WORDS = {
    "insane", "crazy", "never", "always", "secret", "shocking", "mistake",
    "stopped", "broke", "million", "billion", "dead", "wait", "actually",
    "literally", "truth", "worst", "best", "unbelievable", "omg", "bro", "wtf",
}
EMPHASIS_PHRASES = ("no way", "oh my god", "listen to this", "here is the thing", "you won't believe", "trust me")


def _clean_word(w: str) -> str:
    return re.sub(r"[^a-zA-Z0-9']", "", w).lower()


def extract_clip_words(clip: ClipRecipe, all_words: list[WordTiming]) -> list[WordTiming]:
    if clip.words_override is not None:
        return [w.model_copy() for w in clip.words_override]
    return [
        w.model_copy()
        for w in all_words
        if w.e > clip.start and w.s < clip.end
    ]


def _subtract_ranges(base: list[tuple[float, float, float, float]], cuts: list[tuple[float, float]]) -> list[tuple[float, float, float, float]]:
    """Subtract cut intervals [ca, cb] from kept tuples (start, end, speed, volume)."""
    if not cuts:
        return base
    merged: list[list[float]] = []
    for a, b in sorted(cuts):
        if b - a <= 0.04:
            continue
        if merged and a <= merged[-1][1] + 0.02:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])

    result: list[tuple[float, float, float, float]] = []
    for s, e, spd, vol in base:
        cur = s
        for ca, cb in merged:
            if cb <= cur or ca >= e:
                continue
            if ca > cur + 0.04:
                result.append((cur, min(ca, e), spd, vol))
            cur = max(cur, cb)
        if e > cur + 0.04:
            result.append((cur, e, spd, vol))
    return result


def build_edit_plan(
    clip: ClipRecipe,
    all_words: list[WordTiming],
    silences: list[tuple[float, float]] | None = None,
    energy_curve: list[float] | None = None,
    duration: float = 0.0,
) -> dict[str, Any]:
    """Compute final ordered timeline segments, output-time word timings, zooms, and SFX cues.

    Each kept piece is (src_start, src_end, speed, volume, out_start, out_end, is_cold_open).
    """
    se = clip.smart_edit
    silences = silences or []
    clip_words = extract_clip_words(clip, all_words)

    # Start from user timeline pieces (or single piece spanning [clip.start, clip.end])
    base_pieces: list[tuple[float, float, float, float]] = []
    if clip.pieces:
        for p in clip.pieces:
            if not p.deleted and p.end > p.start + 0.05:
                base_pieces.append((p.start, p.end, p.speed, p.volume))
    else:
        base_pieces.append((clip.start, clip.end, 1.0, 1.0))

    if not base_pieces:
        base_pieces = [(clip.start, max(clip.start + 0.5, clip.end), 1.0, 1.0)]

    # Locate loudest moment inside clip for dramatic-beat preservation, cold open & boom SFX
    peak_src_t = clip.start + (clip.end - clip.start) * 0.55
    if energy_curve and duration > 0:
        n = len(energy_curve)
        lo = max(0, int((clip.start / duration) * n))
        hi = min(n, int((clip.end / duration) * n))
        if hi > lo + 2:
            sub = energy_curve[lo:hi]
            best_i = max(range(len(sub)), key=lambda i: sub[i])
            peak_src_t = ((lo + best_i) / n) * duration

    cuts: list[tuple[float, float]] = []
    pad_s = se.breath_pad_ms / 1000.0
    if se.cut_pauses:
        for sa, sb in silences:
            if sb <= clip.start or sa >= clip.end:
                continue
            a = max(clip.start, sa) + pad_s
            b = min(clip.end, sb) - pad_s
            if b - a < se.min_pause_s:
                continue
            # Keep the dramatic quiet beat right before the payoff peak
            if se.keep_dramatic_beat and (peak_src_t - 1.8) <= b <= peak_src_t:
                continue
            cuts.append((round(a, 3), round(b, 3)))

    filler_set = {f.lower().strip() for f in se.filler_words}
    if se.remove_fillers:
        for w in clip_words:
            if _clean_word(w.w) in filler_set and (w.e - w.s) < 0.85:
                cuts.append((round(w.s, 3), round(w.e, 3)))

    kept = _subtract_ranges(base_pieces, cuts)
    if not kept:
        kept = base_pieces

    # Optional cold-open hook replay (teaser of loudest peak before main clip)
    ordered: list[dict[str, Any]] = []
    out_cursor = 0.0
    cold_open_end_out = 0.0
    if se.cold_open_replay and (clip.end - clip.start) > se.cold_open_s + 5.0:
        co_s = max(clip.start, min(clip.end - se.cold_open_s, peak_src_t - se.cold_open_s * 0.45))
        co_e = min(clip.end, co_s + se.cold_open_s)
        dur = co_e - co_s
        ordered.append({
            "src_start": round(co_s, 3),
            "src_end": round(co_e, 3),
            "speed": 1.0,
            "volume": 1.0,
            "out_start": 0.0,
            "out_end": round(dur, 3),
            "is_cold_open": True,
        })
        out_cursor = dur
        cold_open_end_out = dur

    for s, e, spd, vol in kept:
        dur = (e - s) / max(0.25, spd)
        ordered.append({
            "src_start": round(s, 3),
            "src_end": round(e, 3),
            "speed": round(spd, 3),
            "volume": round(vol, 3),
            "out_start": round(out_cursor, 3),
            "out_end": round(out_cursor + dur, 3),
            "is_cold_open": False,
        })
        out_cursor += dur

    total_out = max(0.1, out_cursor)

    def map_src_to_out(t: float, skip_cold_open: bool = True) -> float | None:
        for seg in ordered:
            if skip_cold_open and seg["is_cold_open"]:
                continue
            if seg["src_start"] - 0.05 <= t <= seg["src_end"] + 0.05:
                rel = max(0.0, min(t - seg["src_start"], seg["src_end"] - seg["src_start"]))
                return seg["out_start"] + rel / seg["speed"]
        return None

    # Map transcript words to final output timeline (skip removed filler/deleted slices)
    out_words: list[WordTiming] = []
    for w in clip_words:
        if se.remove_fillers and clip.captions.remove_fillers and _clean_word(w.w) in filler_set:
            continue
        os_t = map_src_to_out(w.s)
        oe_t = map_src_to_out(w.e)
        if os_t is None and oe_t is None:
            continue
        if os_t is None:
            os_t = max(cold_open_end_out, (oe_t or 0.0) - max(0.08, w.e - w.s))
        if oe_t is None:
            oe_t = min(total_out, os_t + max(0.08, w.e - w.s))
        if oe_t <= os_t:
            oe_t = os_t + 0.06
        out_words.append(WordTiming(w=w.w, s=round(os_t, 3), e=round(oe_t, 3), prob=w.prob, speaker=w.speaker))

    # Merge user manual zooms + auto punch-in zooms (manual overrides overlapping auto)
    manual_zooms = [z.model_copy() for z in clip.zooms if z.source == "manual" and z.enabled]
    action_zooms = [z.model_copy() for z in clip.zooms if z.source == "auto_action" and z.enabled]
    auto_zooms: list[ZoomKeyframe] = []

    if se.auto_punch_ins:
        last_t = -999.0
        for i, w in enumerate(out_words):
            if w.s - last_t < se.punch_cooldown_s or w.s < cold_open_end_out + 1.5:
                continue
            cw = _clean_word(w.w)
            phrase = " ".join(_clean_word(x.w) for x in out_words[i : i + 4])
            is_hit = (
                "!" in w.w
                or cw in EMPHASIS_WORDS
                or any(p in phrase for p in EMPHASIS_PHRASES)
            )
            if is_hit:
                zs = round(w.s, 3)
                ze = round(min(total_out, zs + 2.2), 3)
                if not any(mz.start < ze and mz.end > zs for mz in manual_zooms + action_zooms):
                    auto_zooms.append(
                        ZoomKeyframe(
                            start=zs,
                            end=ze,
                            factor=se.punch_factor,
                            aim_x=0.5,
                            aim_y=0.42,
                            easing="punch",
                            source="auto_emphasis",
                        )
                    )
                    last_t = zs

    all_zooms = sorted(manual_zooms + action_zooms + auto_zooms, key=lambda z: z.start)

    # Synthesized SFX cues in output time
    sfx_cues: list[dict[str, Any]] = []
    if clip.audio.sfx_mode != "off":
        peak_out = map_src_to_out(peak_src_t)
        if peak_out is not None and peak_out > 0.5:
            sfx_cues.append({"kind": "boom", "t": round(peak_out, 3)})
        if se.cold_open_replay and cold_open_end_out > 0.2:
            sfx_cues.append({"kind": "impact", "t": round(cold_open_end_out, 3)})
        for z in all_zooms[:8]:
            sfx_cues.append({"kind": "whoosh", "t": round(max(0.0, z.start - 0.14), 3)})
        # Respect 1.2s min spacing between SFX
        dedup: list[dict[str, Any]] = []
        for cue in sorted(sfx_cues, key=lambda c: c["t"]):
            if not dedup or cue["t"] - dedup[-1]["t"] >= 1.2:
                dedup.append(cue)
        sfx_cues = dedup[:10]

    raw_dur = sum(p[1] - p[0] for p in base_pieces)
    time_saved = max(0.0, raw_dur - (total_out - cold_open_end_out))

    return {
        "pieces": ordered,
        "cut_count": max(0, len(kept) - len(base_pieces)),
        "cuts": cuts,
        "time_saved_s": round(time_saved, 2),
        "cold_open_end": round(cold_open_end_out, 3),
        "peak_src_t": round(peak_src_t, 3),
        "total_duration": round(total_out, 3),
        "words": [w.model_dump() for w in out_words],
        "zooms": [z.model_dump() for z in all_zooms],
        "sfx_cues": sfx_cues,
    }

"""9 animated ASS subtitle styles, RTL handling, Hinglish rule transliteration, hook line & persistent title."""
from __future__ import annotations

import math
import re
from typing import Any

from ..models import CaptionOptions, ClipRecipe, WordTiming

# Exact preset table aligned with ClipMint Studio preview canvas
CAPTION_PRESETS: dict[str, dict[str, Any]] = {
    "hustle":    {"font": "Montserrat", "bold": True, "per": 3, "upper": True,  "outline": 6, "shadow": 3, "scale": 1.00, "pop": True,  "box": False, "hi": "#ffd600", "kw": "#2bff88"},
    "bounce":    {"font": "Luckiest Guy", "bold": False, "per": 2, "upper": True, "outline": 7, "shadow": 4, "scale": 1.12, "pop": True, "box": False, "hi": "#ffe600", "kw": "#39ff6a"},
    "highlight": {"font": "Archivo Black", "bold": False, "per": 3, "upper": True, "outline": 4, "shadow": 1, "scale": 1.00, "pop": True, "box": True, "hi": "#a6ff00", "kw": "#ff6a3d"},
    "neon":      {"font": "Poppins", "bold": True, "per": 3, "upper": False, "outline": 4, "shadow": 0, "scale": 0.98, "pop": False, "box": False, "hi": "#00e5ff", "kw": "#ff3df0"},
    "deepdive":  {"font": "Poppins", "bold": True, "per": 6, "upper": False, "outline": 3, "shadow": 2, "scale": 0.84, "pop": False, "box": False, "hi": "#6ef3ff", "kw": "#ffd23f"},
    "karaoke":   {"font": "Montserrat", "bold": True, "per": 5, "upper": False, "outline": 5, "shadow": 2, "scale": 0.92, "pop": False, "box": False, "hi": "#19e08a", "kw": "#ffd23f"},
    "cinema":    {"font": "Bebas Neue", "bold": False, "per": 3, "upper": True, "outline": 2, "shadow": 4, "scale": 1.28, "pop": False, "box": False, "hi": "#ffcc33", "kw": "#ff5a36"},
    "marker":    {"font": "Permanent Marker", "bold": False, "per": 3, "upper": False, "outline": 4, "shadow": 2, "scale": 0.95, "pop": True, "box": False, "hi": "#ffe14d", "kw": "#ff4d6d"},
    "clean":     {"font": "Inter", "bold": True, "per": 6, "upper": False, "outline": 0, "shadow": 0, "scale": 0.78, "pop": False, "box": True, "hi": "#ffe14d", "kw": "#7dffb2"},
}

AUTO_KEYWORDS = {
    "money", "dollar", "million", "billion", "secret", "truth", "mistake",
    "never", "always", "free", "viral", "crazy", "insane", "best", "worst",
    "stop", "wait", "win", "lose", "dead", "fast", "hack", "ai", "gpu",
    "growth", "profit", "rule", "key", "warning", "proof", "real", "shock",
}

# Lightweight rule-based Devanagari -> Roman Hinglish transliteration fallback (AI refines when connected)
_DEVA_CON = {
    "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n",
    "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "n",
    "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n",
    "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
    "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m",
    "य": "y", "र": "r", "ल": "l", "व": "v", "श": "sh",
    "ष": "sh", "स": "s", "ह": "h", "ळ": "l", "क़": "q",
    "ख़": "kh", "ग़": "gh", "ज़": "z", "ड़": "r", "ढ़": "rh", "फ़": "f",
}
_DEVA_VOWEL = {
    "अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo",
    "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au", "ऋ": "ri",
}
_DEVA_MATRA = {
    "ा": "aa", "ि": "i", "ी": "ee", "ु": "u", "ू": "oo",
    "े": "e", "ै": "ai", "ो": "o", "ौ": "au", "ृ": "ri", "ं": "n", "ँ": "n", "ः": "h", "्": "",
}


def devanagari_to_hinglish(text: str) -> str:
    if not any("\u0900" <= ch <= "\u097f" for ch in text):
        return text
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in _DEVA_CON:
            out.append(_DEVA_CON[ch])
            nxt = text[i + 1] if i + 1 < n else ""
            if nxt in _DEVA_MATRA:
                out.append(_DEVA_MATRA[nxt])
                i += 2
                continue
            if nxt and ("\u0900" <= nxt <= "\u097f") and nxt != " ":
                out.append("a")
        elif ch in _DEVA_VOWEL:
            out.append(_DEVA_VOWEL[ch])
        elif ch in _DEVA_MATRA:
            out.append(_DEVA_MATRA[ch])
        elif ch == "।":
            out.append(".")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def _hex_to_ass_color(hex_str: str, default_alpha: str = "00") -> str:
    """Convert #RRGGBB or #RRGGBBAA to ASS &HAABBGGRR."""
    h = hex_str.strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) == 6:
        r, g, b = h[0:2], h[2:4], h[4:6]
        a = default_alpha
    elif len(h) == 8:
        r, g, b, alpha_hex = h[0:2], h[2:4], h[4:6], h[6:8]
        # ASS alpha is inverted (00 opaque, FF transparent)
        a = f"{255 - int(alpha_hex, 16):02X}"
    else:
        return f"&H{default_alpha}FFFFFF"
    return f"&H{a}{b.upper()}{g.upper()}{r.upper()}"


def _ass_time(sec: float) -> str:
    sec = max(0.0, sec)
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    cs = int(round((sec - math.floor(sec)) * 100))
    if cs >= 100:
        s += 1
        cs -= 100
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _esc_ass(txt: str) -> str:
    return txt.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}").replace("\n", "\\N")


def _group_words(words: list[WordTiming], per_line: int) -> list[list[WordTiming]]:
    """Split words into natural phrase chunks on pauses, punctuation, Arabic/Urdu marks, or word cap."""
    groups: list[list[WordTiming]] = []
    cur: list[WordTiming] = []
    punct_break = re.compile(r"[.!?,;:؟،؛।۔]$")
    for w in words:
        if cur:
            gap = w.s - cur[-1].e
            if len(cur) >= per_line or gap > 0.55 or punct_break.search(cur[-1].w):
                groups.append(cur)
                cur = []
        cur.append(w)
    if cur:
        groups.append(cur)
    return groups


def resolve_caption_y(opt: CaptionOptions, layout: str, height: int) -> int:
    if opt.position == "top":
        return int(height * 0.22)
    if opt.position == "middle":
        return int(height * 0.50)
    if opt.position == "bottom":
        return int(height * 0.78)
    if opt.position == "custom":
        return int(height * (opt.y_pct / 100.0))
    # Auto placement avoids covering webcam panel seam or app chrome
    if layout == "stacked":
        return int(height * 0.40)
    if layout == "split":
        return int(height * 0.50)
    return int(height * (opt.y_pct / 100.0))


def build_ass_subtitles(
    clip: ClipRecipe,
    out_words: list[WordTiming],
    width: int,
    height: int,
    total_duration: float,
    effective_layout: str = "fill",
) -> str:
    """Compile animated word-highlighted ASS script with hook line, persistent title, and RTL support."""
    cap = clip.captions
    preset = CAPTION_PRESETS.get(cap.style, CAPTION_PRESETS["hustle"])
    font_name = cap.font or preset["font"]
    base_font_px = max(24, int(round(min(width, height) * 0.068 * preset["scale"] * (cap.size_pct / 100.0))))
    outline_px = max(0, int(round(preset["outline"] * (base_font_px / 70.0)))) if not (cap.style == "clean" and cap.box_enabled) else 0
    shadow_px = max(0, int(round(preset["shadow"] * (base_font_px / 70.0))))

    fg_c = _hex_to_ass_color(cap.fg_color)
    hi_c = _hex_to_ass_color(cap.hi_color or preset["hi"])
    kw_c = _hex_to_ass_color(cap.kw_color or preset["kw"])
    out_c = _hex_to_ass_color(cap.outline_color)
    box_c = _hex_to_ass_color(cap.box_color, default_alpha="55")

    border_style = 3 if (cap.box_enabled and preset["box"]) else 1
    bold_flag = -1 if preset["bold"] else 0

    header = f"""[Script Info]
Title: {clip.title}
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{font_name},{base_font_px},{fg_c},{hi_c},{box_c if border_style == 3 else out_c},{box_c},{bold_flag},0,0,0,100,100,1,0,{border_style},{max(8, outline_px) if border_style == 3 else outline_px},{shadow_px},5,48,48,40,1
Style: Hook,{font_name},{max(26, int(width * 0.052))},&H00FFFFFF,&H0000D6FF,{_hex_to_ass_color('#000000', '35')},{_hex_to_ass_color('#000000', '35')},-1,0,0,0,100,100,0,0,{3 if cap.box_enabled else 1},{10 if cap.box_enabled else 5},2,8,54,54,90,1
Style: TopTitle,{font_name},{max(24, int(width * 0.044))},&H00FFFFFF,&H0000D6FF,{_hex_to_ass_color('#000000', '40')},{_hex_to_ass_color('#000000', '40')},-1,0,0,0,100,100,0,0,{3 if cap.box_enabled else 1},{8 if cap.box_enabled else 4},2,8,54,54,70,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events: list[str] = []

    # Hook line (first N seconds) or persistent title across the whole clip
    se = clip.smart_edit
    if se.persistent_title and (clip.hook_title or clip.title):
        title_txt = _esc_ass((clip.hook_title or clip.title).strip())
        events.append(f"Dialogue: 3,{_ass_time(0)},{_ass_time(total_duration)},TopTitle,,0,0,0,,{title_txt}")
    elif se.hook_line_enabled and cap.style != "off" and clip.hook_title.strip():
        h_dur = min(total_duration, se.hook_line_s)
        events.append(f"Dialogue: 3,{_ass_time(0)},{_ass_time(h_dur)},Hook,,0,0,0,,{{\\fad(120,250)}}{_esc_ass(clip.hook_title.strip())}")

    if cap.style == "off" or not out_words:
        return header + "\n".join(events) + "\n"

    y_pos = resolve_caption_y(cap, effective_layout, height)
    cx = width // 2
    per = max(1, min(cap.words_per_line, 8))
    if cap.size_pct >= 135:
        per = max(1, min(per, 3))
    custom_kws = {k.strip().lower() for k in cap.keywords if k.strip()}

    groups = _group_words(out_words, per)
    for grp in groups:
        g_start = max(0.0, grp[0].s)
        g_end = max(g_start + 0.18, grp[-1].e + 0.05)

        for active_idx, active_w in enumerate(grp):
            evs = max(g_start, active_w.s)
            eve = grp[active_idx + 1].s if active_idx + 1 < len(grp) else g_end
            eve = max(evs + 0.04, eve)

            tokens: list[str] = []
            for j, w in enumerate(grp):
                raw_w = w.w
                if cap.hinglish:
                    raw_w = devanagari_to_hinglish(raw_w)
                disp = raw_w.upper() if cap.uppercase else raw_w
                clean_k = re.sub(r"[^a-zA-Z0-9]", "", raw_w).lower()
                is_kw = cap.ai_keywords and (clean_k in custom_kws or clean_k in AUTO_KEYWORDS)

                safe = _esc_ass(disp)
                if j == active_idx:
                    color_tag = f"\\c{hi_c}"
                    if preset["pop"]:
                        scale_tag = "\\fscx112\\fscy112\\t(0,90,\\fscx103\\fscy103)"
                    else:
                        scale_tag = ""
                    tokens.append(f"{{{color_tag}{scale_tag}}}{safe}{{\\c{fg_c}\\fscx100\\fscy100}}")
                elif is_kw:
                    tokens.append(f"{{\\c{kw_c}}}{safe}{{\\c{fg_c}}}")
                else:
                    tokens.append(safe)

            if cap.rtl:
                line_text = "\u202B" + " ".join(tokens) + "\u202C"
            else:
                line_text = " ".join(tokens)
            pos_tag = f"\\pos({cx},{y_pos})"
            events.append(f"Dialogue: 2,{_ass_time(evs)},{_ass_time(eve)},Cap,,0,0,0,,{{{pos_tag}}}{line_text}")

    return header + "\n".join(events) + "\n"

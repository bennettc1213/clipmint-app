"""Production FFmpeg rendering engine — shared by Local (CPU/NVENC) and Google Colab T4 GPU worker.

Features:
- Best-potential Turing/Ada/Ampere NVENC flags (p7, tune hq, vbr cq, spatial+temporal AQ, lookahead 32, B-frames, 10-bit HEVC optional)
- Piecewise cut/speed/volume concat + cold-open replay + white flash transition
- Layouts: auto, fill (face-tracked), stacked (webcam over gameplay), split (two speakers), fit (blurred bg), center
- Dynamic smooth zoom keyframes (manual aimed, auto emphasis, action zooms)
- Color presets, brightness/contrast/sat/gamma/temp/sharpen/vignette/film grain/cinema bars
- Pillow-composited overlays (text, badges, titles, lower thirds, stickers, comment cards, subscribe pills, B-roll Ken Burns, reactions)
- Brand logo watermark, end-card CTA, progress bar
- Burned-in animated ASS captions (libass)
- Voice boost (mid/side ducking), sidechain background music ducking, SFX cues, 2-pass EBU R128 loudnorm
"""
from __future__ import annotations

import math
import subprocess
import time
from pathlib import Path
from typing import Any, Callable, Optional

from PIL import Image, ImageDraw, ImageFont

from ..models import (
    ClipRecipe,
    LookOptions,
    NvencConfig,
    OverlayElement,
    QualityPreset,
    WordTiming,
)
from .audio import (
    LOUDNESS_LUFS,
    build_loudnorm_filter,
    build_voice_filter,
    ensure_sfx_pack,
    find_custom_trigger_sfx,
    measure_loudnorm_stats,
    pick_music_track,
)
from .captions import build_ass_subtitles
from .edit_plan import build_edit_plan
from .media import export_srt, extract_frame, probe_media
from .probe import detect_capabilities
from .tracking import pick_sharpest_frame_time

LOOK_PRESETS: dict[str, dict[str, float]] = {
    "original":    {"b": 0.0,   "c": 1.0,  "s": 1.0,  "g": 1.0,  "temp": 0.0},
    "crisp":       {"b": 0.02,  "c": 1.12, "s": 1.10, "g": 0.98, "temp": 0.0},
    "warm":        {"b": 0.02,  "c": 1.06, "s": 1.14, "g": 1.02, "temp": 0.25},
    "moody":       {"b": -0.04, "c": 1.18, "s": 0.85, "g": 0.92, "temp": -0.10},
    "vivid":       {"b": 0.03,  "c": 1.15, "s": 1.38, "g": 1.00, "temp": 0.05},
    "noir":        {"b": -0.02, "c": 1.28, "s": 0.00, "g": 0.95, "temp": 0.0},
    "teal_orange": {"b": 0.0,   "c": 1.14, "s": 1.16, "g": 0.98, "temp": 0.18},
    "retro":       {"b": 0.04,  "c": 0.94, "s": 0.78, "g": 1.08, "temp": 0.22},
}


def compute_output_size(aspect: str, resolution: str, src_w: int, src_h: int) -> tuple[int, int]:
    base_map = {"720p": 720, "1080p": 1080, "1440p": 1440}
    short = base_map.get(resolution, min(src_w, src_h) if resolution == "source" else 1080)
    if aspect == "9:16":
        w, h = short, int(round(short * 16 / 9))
    elif aspect == "4:5":
        w, h = short, int(round(short * 5 / 4))
    elif aspect == "1:1":
        w, h = short, short
    else:
        h, w = short, int(round(short * 16 / 9))
    return max(2, w - (w % 2)), max(2, h - (h % 2))


def _resolve_effective_layout(clip: ClipRecipe, src_w: int, src_h: int) -> str:
    req = clip.frame.layout
    if req != "auto":
        return req
    if clip.frame.webcam_box is not None:
        return "stacked"
    has_two = any(tp.faces >= 2 for tp in clip.track_points)
    if has_two and clip.frame.aspect in ("9:16", "4:5"):
        return "split"
    if src_w > src_h and clip.frame.aspect in ("9:16", "4:5"):
        return "fill"
    return "fill"


def _median_track_xy(clip: ClipRecipe) -> tuple[float, float]:
    if clip.frame.track_mode == "center":
        return 0.5, 0.45
    if clip.frame.track_mode == "manual":
        return clip.frame.manual_pan_x, clip.frame.manual_pan_y
    if not clip.track_points:
        return 0.5, 0.45
    xs = sorted(tp.x for tp in clip.track_points)
    ys = sorted(tp.y for tp in clip.track_points)
    return xs[len(xs) // 2], ys[len(ys) // 2]


def _color_filter(look: LookOptions) -> str:
    p = LOOK_PRESETS.get(look.preset, LOOK_PRESETS["original"])
    bri = (look.brightness - 1.0) + p["b"]
    con = look.contrast * p["c"]
    sat = look.saturation * p["s"]
    gam = look.gamma * p["g"]
    parts = [f"eq=brightness={bri:.3f}:contrast={con:.3f}:saturation={sat:.3f}:gamma={gam:.3f}"]

    temp = look.temperature + p["temp"]
    if abs(temp) > 0.03:
        r_m = 1.0 + temp * 0.14
        b_m = 1.0 - temp * 0.14
        parts.append(f"colorchannelmixer=rr={r_m:.3f}:bb={b_m:.3f}")
    if look.sharpen > 0.05:
        parts.append(f"unsharp=5:5:{look.sharpen:.2f}:5:5:0.0")
    if look.vignette > 0.03:
        ang = 0.25 + look.vignette * 0.65
        parts.append(f"vignette=angle={ang:.3f}")
    if look.grain > 0.03:
        strength = int(round(look.grain * 18))
        parts.append(f"noise=alls={strength}:allf=t+u")
    return ",".join(parts)


def _load_pil_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
    ]
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                pass
    return ImageFont.load_default()


def _parse_rgba(hex_str: str, fallback=(255, 255, 255, 255)) -> tuple[int, int, int, int]:
    h = hex_str.strip().lstrip("#")
    try:
        if len(h) == 6:
            return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), 255
        if len(h) == 8:
            return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), int(h[6:8], 16)
    except Exception:
        pass
    return fallback


def _render_overlay_png(ov: OverlayElement, out_path: Path, frame_w: int, frame_h: int) -> tuple[int, int]:
    """Render text/badge/social/pointer overlay element to a crisp transparent PNG."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    scale = ov.scale
    font_sz = max(18, int(frame_w * 0.048 * scale))
    font = _load_pil_font(font_sz)
    sub_font = _load_pil_font(max(14, int(font_sz * 0.65)))
    fg = _parse_rgba(ov.color, (255, 255, 255, 255))
    bg = _parse_rgba(ov.bg_color, (15, 20, 18, 215))

    pad_x, pad_y = int(22 * scale), int(14 * scale)
    text = ov.text or {
        "subscribe": "SUBSCRIBE",
        "follow": "FOLLOW +",
        "number": "#1",
        "part": "PART 1",
        "comment": "Great point!",
        "arrow": "→",
        "circle": "◯",
        "box": " ",
        "underline": "———",
    }.get(ov.kind, "")

    tmp = Image.new("RGBA", (frame_w, frame_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(tmp)
    bbox = draw.textbbox((0, 0), text, font=font) if text else (0, 0, 120, 40)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]

    if ov.kind == "subscribe":
        bg = (229, 36, 48, 245)
        fg = (255, 255, 255, 255)
    elif ov.kind == "follow":
        bg = (18, 183, 106, 245)
        fg = (3, 20, 11, 255)
    elif ov.kind == "marker":
        bg = (255, 230, 0, 235)
        fg = (12, 14, 13, 255)

    w = max(80, tw + pad_x * 2)
    h = max(44, th + pad_y * 2)
    if ov.kind == "lower" and ov.subtext:
        sb = draw.textbbox((0, 0), ov.subtext, font=sub_font)
        w = max(w, (sb[2] - sb[0]) + pad_x * 2)
        h += (sb[3] - sb[1]) + 10
    if ov.kind in ("circle", "box"):
        w = h = max(110, int(frame_w * 0.22 * scale))

    img = Image.new("RGBA", (w + 16, h + 16), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if ov.kind in ("title", "label", "marker", "lower", "number", "part", "comment", "subscribe", "follow"):
        d.rounded_rectangle([8, 8, w + 8, h + 8], radius=min(24, h // 3), fill=bg)
        d.text((8 + pad_x, 8 + pad_y - bbox[1]), text, font=font, fill=fg)
        if ov.kind == "lower" and ov.subtext:
            d.text((8 + pad_x, 8 + pad_y + th + 6), ov.subtext, font=sub_font, fill=(220, 228, 224, 240))
    elif ov.kind == "circle":
        d.ellipse([10, 10, w + 6, h + 6], outline=fg, width=max(5, int(8 * scale)))
    elif ov.kind == "box":
        d.rounded_rectangle([10, 10, w + 6, h + 6], radius=12, outline=fg, width=max(5, int(8 * scale)))
    elif ov.kind == "underline":
        d.rectangle([8, h // 2, w + 8, h // 2 + max(6, int(10 * scale))], fill=fg)
    else:
        # text / sticker / arrow with crisp shadow
        d.text((11, 11 - bbox[1]), text, font=font, fill=(0, 0, 0, 180))
        d.text((8, 8 - bbox[1]), text, font=font, fill=fg)

    if ov.opacity < 0.99:
        alpha = img.getchannel("A").point(lambda a: int(a * ov.opacity))
        img.putalpha(alpha)

    img.save(out_path)
    return int(frame_w * ov.x - img.width / 2), int(frame_h * ov.y - img.height / 2)


def _build_video_encoder_args(
    nvenc: NvencConfig,
    quality: QualityPreset,
    use_nvenc: bool,
    hevc_ok: bool,
) -> tuple[list[str], str]:
    """Return optimal FFmpeg video encoder args (T4 NVENC P7 HQ or libx264 CRF fallback)."""
    if use_nvenc:
        codec = nvenc.codec if (nvenc.codec == "h264_nvenc" or hevc_ok) else "h264_nvenc"
        preset = "p4" if quality == "draft" else ("p6" if quality == "balanced" else nvenc.preset)
        cq = 26 if quality == "draft" else (21 if quality == "balanced" else (14 if quality == "archival" else nvenc.cq))
        pix_fmt = "p010le" if (codec == "hevc_nvenc" and nvenc.ten_bit) else "yuv420p"
        args = [
            "-c:v", codec,
            "-preset", preset,
            "-tune", "lossless" if quality == "archival" else nvenc.tune,
            "-rc", nvenc.rc,
            "-cq", str(cq),
            "-b:v", "0" if nvenc.rc == "vbr" else f"{nvenc.bitrate_mbps}M",
            "-maxrate", f"{nvenc.maxrate_mbps}M",
            "-bufsize", f"{nvenc.maxrate_mbps * 2}M",
            "-bf", str(nvenc.b_frames),
            "-pix_fmt", pix_fmt,
        ]
        if nvenc.spatial_aq:
            args += ["-spatial-aq", "1", "-aq-strength", str(nvenc.aq_strength)]
        if nvenc.temporal_aq and preset in ("p5", "p6", "p7"):
            args += ["-temporal-aq", "1"]
        if nvenc.lookahead > 0 and preset in ("p4", "p5", "p6", "p7"):
            args += ["-rc-lookahead", str(nvenc.lookahead)]
        if codec == "h264_nvenc":
            args += ["-profile:v", "high"]
        else:
            args += ["-profile:v", "main10" if nvenc.ten_bit else "main", "-tag:v", "hvc1"]
        return args, f"{codec} ({preset} cq={cq})"

    # CPU fallback with libx264
    crf = 27 if quality == "draft" else (21 if quality == "balanced" else (15 if quality == "archival" else nvenc.x264_crf))
    preset = "veryfast" if quality == "draft" else ("fast" if quality == "balanced" else nvenc.x264_preset)
    return [
        "-c:v", "libx264",
        "-preset", preset,
        "-crf", str(crf),
        "-profile:v", "high",
        "-pix_fmt", "yuv420p",
    ], f"libx264 ({preset} crf={crf})"


def _build_layout_filter(clip: ClipRecipe, src_w: int, src_h: int, out_w: int, out_h: int, eff_layout: str) -> str:
    """Build FFmpeg spatial reframing filter expression from [v_cat] -> [v_lay]."""
    bz = max(1.0, min(2.0, clip.frame.base_zoom))
    cx, cy = _median_track_xy(clip)

    if eff_layout == "fit":
        return (
            f"[v_cat]split=2[bg][fg];"
            f"[bg]scale={out_w}:{out_h}:force_original_aspect_ratio=increase,crop={out_w}:{out_h},gblur=sigma=28[bgb];"
            f"[fg]scale={out_w}:{out_h}:force_original_aspect_ratio=decrease[fgs];"
            f"[bgb][fgs]overlay=(W-w)/2:(H-h)/2[v_lay]"
        )

    if eff_layout == "stacked" and clip.frame.webcam_box is not None:
        wb = clip.frame.webcam_box
        top_h = int(round(out_h * clip.frame.split_ratio))
        top_h -= top_h % 2
        bot_h = out_h - top_h
        wx = max(0, min(src_w - 2, int(wb.x * src_w)))
        wy = max(0, min(src_h - 2, int(wb.y * src_h)))
        ww = max(16, min(src_w - wx, int(wb.w * src_w)))
        wh = max(16, min(src_h - wy, int(wb.h * src_h)))
        return (
            f"[v_cat]split=2[wt][gm];"
            f"[wt]crop={ww}:{wh}:{wx}:{wy},scale={out_w}:{top_h}:force_original_aspect_ratio=increase,crop={out_w}:{top_h}[top];"
            f"[gm]scale={out_w}:{bot_h}:force_original_aspect_ratio=increase,crop={out_w}:{bot_h}[bot];"
            f"[top][bot]vstack=inputs=2[v_lay]"
        )

    if eff_layout == "split" and any(tp.faces >= 2 and tp.x2 is not None for tp in clip.track_points):
        two_pts = [tp for tp in clip.track_points if tp.faces >= 2 and tp.x2 is not None]
        x1 = sorted(tp.x for tp in two_pts)[len(two_pts) // 2]
        x2 = sorted(tp.x2 or 0.7 for tp in two_pts)[len(two_pts) // 2]
        half_h = out_h // 2
        half_h -= half_h % 2
        rem_h = out_h - half_h
        crop_w = max(2, min(src_w, int(round(src_h * (out_w / max(1, half_h))))))
        c1x = max(0, min(src_w - crop_w, int(x1 * src_w - crop_w / 2)))
        c2x = max(0, min(src_w - crop_w, int(x2 * src_w - crop_w / 2)))
        return (
            f"[v_cat]split=2[s1][s2];"
            f"[s1]crop={crop_w}:{src_h}:{c1x}:0,scale={out_w}:{half_h}[top];"
            f"[s2]crop={crop_w}:{src_h}:{c2x}:0,scale={out_w}:{rem_h}[bot];"
            f"[top][bot]vstack=inputs=2[v_lay]"
        )

    # Default fill / center: crop target aspect centered on tracked face/pan, with base zoom
    target_ar = out_w / max(1, out_h)
    src_ar = src_w / max(1, src_h)
    if src_ar > target_ar:
        cw = src_h * target_ar / bz
        ch = src_h / bz
    else:
        cw = src_w / bz
        ch = src_w / target_ar / bz
    cw = max(2, min(src_w, int(cw) - (int(cw) % 2)))
    ch = max(2, min(src_h, int(ch) - (int(ch) % 2)))
    x0 = max(0, min(src_w - cw, int(cx * src_w - cw / 2)))
    y0 = max(0, min(src_h - ch, int(cy * src_h - ch / 2)))
    return f"[v_cat]crop={cw}:{ch}:{x0}:{y0},scale={out_w}:{out_h}[v_lay]"


def render_clip(
    source_path: str | Path,
    clip: ClipRecipe,
    all_words: list[WordTiming],
    output_dir: str | Path,
    silences: list[tuple[float, float]] | None = None,
    energy_curve: list[float] | None = None,
    nvenc: Optional[NvencConfig] = None,
    quality: QualityPreset = "t4_ultra",
    prefer_gpu: bool = True,
    music_dir: Optional[Path] = None,
    sounds_dir: Optional[Path] = None,
    progress_cb: Optional[Callable[[str, float], None]] = None,
) -> dict[str, Any]:
    """Render one ClipRecipe to MP4 + cover JPG + SRT + ASS with best available encoder."""
    t_start = time.time()
    nvenc = nvenc or NvencConfig()
    src = Path(source_path)
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    work_dir = out_dir / f".work_{clip.id}"
    work_dir.mkdir(parents=True, exist_ok=True)

    info = probe_media(src)
    caps = detect_capabilities()
    use_nvenc = bool(prefer_gpu and caps.get("h264_nvenc"))
    hevc_ok = bool(prefer_gpu and caps.get("hevc_nvenc"))

    if progress_cb:
        progress_cb("Compiling edit plan…", 0.05)

    plan = build_edit_plan(clip, all_words, silences=silences, energy_curve=energy_curve, duration=info.duration)
    pieces = plan["pieces"]
    total_dur = max(0.2, float(plan["total_duration"]))
    out_words = [WordTiming.model_validate(w) for w in plan["words"]]
    eff_layout = _resolve_effective_layout(clip, info.width, info.height)
    out_w, out_h = compute_output_size(clip.frame.aspect, clip.frame.resolution, info.width, info.height)
    target_fps = str(round(info.fps or 30)) if clip.frame.fps == "source" else clip.frame.fps

    # Save SRT & ASS captions
    srt_path = out_dir / f"{clip.id}.srt"
    ass_path = out_dir / f"{clip.id}.ass"
    srt_path.write_text(export_srt(out_words), encoding="utf-8")
    ass_text = build_ass_subtitles(clip, out_words, out_w, out_h, total_dur, effective_layout=eff_layout)
    ass_path.write_text(ass_text, encoding="utf-8")

    # Stage 1: render trimmed/concatenated base clip audio & video to fast intermediate or single filtergraph
    if progress_cb:
        progress_cb(f"Cutting {len(pieces)} piece(s) ({out_w}x{out_h}@{target_fps}fps)…", 0.14)

    base_mp4 = work_dir / "base.mp4"
    has_audio = info.has_audio

    # Fast input seek around the clip window so rendering clips at 48:00 of a 1-hour VOD is instant
    min_src = min(p["src_start"] for p in pieces)
    max_src = max(p["src_end"] for p in pieces)
    seek_base = max(0.0, min_src - 2.0) if min_src > 4.0 else 0.0
    seek_end = min(info.duration, max_src + 2.0) if info.duration > 0 else max_src + 2.0

    def _build_atempo_chain(spd: float) -> str:
        factors = []
        s = max(0.25, min(4.0, spd))
        while s > 2.0:
            factors.append("atempo=2.0")
            s /= 2.0
        while s < 0.5:
            factors.append("atempo=0.5")
            s /= 0.5
        factors.append(f"atempo={s:.4f}")
        return ",".join(factors)

    fc_parts: list[str] = []
    concat_inputs: list[str] = []
    for i, p in enumerate(pieces):
        ss = max(0.0, p["src_start"] - seek_base)
        ee = max(ss + 0.05, p["src_end"] - seek_base)
        spd, vol = p["speed"], p["volume"]
        fc_parts.append(
            f"[0:v]trim=start={ss:.3f}:end={ee:.3f},setpts=(PTS-STARTPTS)/{spd:.4f},fps={target_fps}[v{i}]"
        )
        if has_audio:
            ac = f"[0:a]atrim=start={ss:.3f}:end={ee:.3f},asetpts=PTS-STARTPTS,{_build_atempo_chain(spd)},volume={vol:.3f}[a{i}]"
            fc_parts.append(ac)
            concat_inputs.append(f"[v{i}][a{i}]")
        else:
            concat_inputs.append(f"[v{i}]")

    if has_audio:
        fc_parts.append(f"{''.join(concat_inputs)}concat=n={len(pieces)}:v=1:a=1[v_cat][a_cat]")
    else:
        fc_parts.append(f"{''.join(concat_inputs)}concat=n={len(pieces)}:v=1:a=0[v_cat]")

    # Layout framing
    fc_parts.append(_build_layout_filter(clip, info.width, info.height, out_w, out_h, eff_layout))

    # Dynamic zoom pulse (using scale + crop around first/active zoom windows cleanly via FFmpeg expressions)
    zoom_exprs: list[str] = []
    for z in plan["zooms"][:8]:
        zs, ze, zf = float(z["start"]), float(z["end"]), float(z["factor"])
        if ze > zs + 0.15 and zf > 1.02:
            amp = zf - 1.0
            zoom_exprs.append(f"if(between(t,{zs:.3f},{ze:.3f}),{amp:.3f}*sin(PI*(t-{zs:.3f})/max(0.1,{ze - zs:.3f})),0)")
    cur_v = "v_lay"
    if zoom_exprs:
        z_sum = "+".join(zoom_exprs)
        # Scale slightly bigger inside zoom windows with dynamic eval=frame crop
        fc_parts.append(
            f"[{cur_v}]scale=w='iw*(1+min(0.6,{z_sum}))':h='ih*(1+min(0.6,{z_sum}))':eval=frame,"
            f"crop={out_w}:{out_h}:'(iw-{out_w})/2':'(ih-{out_h})*0.42'[v_zm]"
        )
        cur_v = "v_zm"

    # Cold-open white flash
    if clip.smart_edit.cold_open_replay and clip.smart_edit.cold_open_flash and plan["cold_open_end"] > 0.2:
        ft = float(plan["cold_open_end"])
        fc_parts.append(
            f"[{cur_v}]eq=brightness='if(between(t,{ft-0.12:.3f},{ft+0.16:.3f}),0.65,0)':eval=frame[v_fl]"
        )
        cur_v = "v_fl"

    # Color look
    fc_parts.append(f"[{cur_v}]{_color_filter(clip.look)}[v_col]")
    cur_v = "v_col"

    # Cinematic bars
    if clip.look.cinema_bars:
        bar_h = max(12, int(out_h * 0.085))
        fc_parts.append(
            f"[{cur_v}]drawbox=x=0:y=0:w={out_w}:h={bar_h}:color=black:t=fill,"
            f"drawbox=x=0:y={out_h - bar_h}:w={out_w}:h={bar_h}:color=black:t=fill[v_bar]"
        )
        cur_v = "v_bar"

    # Progress bar
    if clip.smart_edit.progress_bar:
        py = 0 if clip.smart_edit.progress_pos == "top" else out_h - 8
        pcol = clip.smart_edit.progress_color.lstrip("#")
        fc_parts.append(
            f"color=c=0x{pcol}:s={out_w}x8:d={total_dur:.3f}[pb];"
            f"[{cur_v}][pb]overlay=x='-W+(W*t/{total_dur:.3f})':y={py}:shortest=1[v_pb]"
        )
        cur_v = "v_pb"

    # Render PNG overlays + logo + CTA into extra inputs
    extra_inputs: list[str] = []
    ov_idx = 1
    for ov in clip.overlays[:12]:
        if ov.kind == "broll" and ov.asset_path and Path(ov.asset_path).exists():
            extra_inputs += ["-loop", "1", "-t", f"{max(0.2, ov.end - ov.start):.3f}", "-i", ov.asset_path] if Path(ov.asset_path).suffix.lower() in (".png", ".jpg", ".jpeg", ".webp") else ["-i", ov.asset_path]
            bw, bh = (out_w, out_h) if ov.mode == "fullscreen" else (int(out_w * 0.56), int(out_h * 0.30))
            bx, by = (0, 0) if ov.mode == "fullscreen" else (int(out_w * ov.x - bw / 2), int(out_h * ov.y - bh / 2))
            fc_parts.append(
                f"[{ov_idx}:v]scale={bw}:{bh}:force_original_aspect_ratio=increase,crop={bw}:{bh},setpts=PTS-STARTPTS+{ov.start:.3f}/TB[ov{ov_idx}];"
                f"[{cur_v}][ov{ov_idx}]overlay=x={bx}:y={by}:enable='between(t,{ov.start:.3f},{ov.end:.3f})'[v_ov{ov_idx}]"
            )
            cur_v = f"v_ov{ov_idx}"
            ov_idx += 1
        elif ov.kind == "reaction" and ov.asset_path and Path(ov.asset_path).exists():
            extra_inputs += ["-i", ov.asset_path]
            rw = int(out_w * 0.38 * ov.scale)
            rx, ry = int(out_w * ov.x - rw / 2), int(out_h * ov.y - rw / 2)
            fc_parts.append(
                f"[{ov_idx}:v]scale={rw}:-2[ov{ov_idx}];"
                f"[{cur_v}][ov{ov_idx}]overlay=x={rx}:y={ry}:enable='between(t,{ov.start:.3f},{ov.end:.3f})'[v_ov{ov_idx}]"
            )
            cur_v = f"v_ov{ov_idx}"
            ov_idx += 1
        else:
            png_p = work_dir / f"ov_{ov.id}.png"
            ox, oy = _render_overlay_png(ov, png_p, out_w, out_h)
            extra_inputs += ["-i", str(png_p)]
            fc_parts.append(
                f"[{cur_v}][{ov_idx}:v]overlay=x={ox}:y={oy}:enable='between(t,{ov.start:.3f},{ov.end:.3f})'[v_ov{ov_idx}]"
            )
            cur_v = f"v_ov{ov_idx}"
            ov_idx += 1

    # Brand logo watermark
    if clip.brand.logo_path and Path(clip.brand.logo_path).exists():
        extra_inputs += ["-i", clip.brand.logo_path]
        lw = max(36, int(out_w * clip.brand.logo_size_pct / 100.0))
        pad = 36
        pos_map = {
            "tl": (f"{pad}", f"{pad}"),
            "tr": (f"W-w-{pad}", f"{pad}"),
            "bl": (f"{pad}", f"H-h-{pad + 120}"),
            "br": (f"W-w-{pad}", f"H-h-{pad + 120}"),
        }
        lx, ly = pos_map.get(clip.brand.logo_pos, pos_map["tr"])
        fc_parts.append(
            f"[{ov_idx}:v]scale={lw}:-2,format=rgba,colorchannelmixer=aa={clip.brand.logo_opacity:.2f}[lg];"
            f"[{cur_v}][lg]overlay=x={lx}:y={ly}[v_lg]"
        )
        cur_v = "v_lg"
        ov_idx += 1

    # End-card CTA
    if clip.brand.cta_enabled and clip.brand.cta_text.strip():
        cta_png = work_dir / "cta.png"
        cta_ov = OverlayElement(
            kind="lower",
            text=clip.brand.cta_text.strip(),
            subtext=clip.brand.cta_handle.strip(),
            start=max(0.0, total_dur - clip.brand.cta_duration_s),
            end=total_dur,
            x=0.5,
            y=0.52,
            scale=1.25,
            bg_color="#0e100fdd",
            color="#ffffff",
        )
        ox, oy = _render_overlay_png(cta_ov, cta_png, out_w, out_h)
        extra_inputs += ["-i", str(cta_png)]
        fc_parts.append(
            f"[{cur_v}][{ov_idx}:v]overlay=x={ox}:y={oy}:enable='between(t,{cta_ov.start:.3f},{total_dur:.3f})'[v_cta]"
        )
        cur_v = "v_cta"
        ov_idx += 1

    # Burn-in ASS captions (libass)
    if caps.get("libass") and (clip.captions.style != "off" or clip.smart_edit.hook_line_enabled or clip.smart_edit.persistent_title):
        # Escape path for FFmpeg subtitles/ass filter
        esc_ass = str(ass_path.resolve()).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
        fc_parts.append(f"[{cur_v}]ass='{esc_ass}'[v_out]")
    else:
        fc_parts.append(f"[{cur_v}]null[v_out]")

    # Audio chain: voice boost -> optional master gain -> optional music ducking -> optional SFX -> optional loudnorm
    music_track = pick_music_track(clip.audio, music_dir, clip.start)
    sfx_cues = list(plan["sfx_cues"])
    if clip.audio.custom_sounds_enabled and sounds_dir:
        sfx_cues.extend(find_custom_trigger_sfx(plan["words"], sounds_dir))
    sfx_files = ensure_sfx_pack(work_dir, sfx_cues, clip.audio.sfx_mode)

    final_a_label: Optional[str] = None
    if has_audio:
        a_filters = [build_voice_filter(clip.audio.voice_boost, info.audio_channels)]
        if abs(clip.audio.master_gain_db) > 0.1:
            a_filters.append(f"volume={clip.audio.master_gain_db:.1f}dB")
        fc_parts.append(f"[a_cat]{','.join(a_filters)}[a_voice]")
        cur_a = "a_voice"

        if music_track:
            extra_inputs += ["-stream_loop", "-1", "-i", str(music_track)]
            m_idx = ov_idx
            ov_idx += 1
            fade_out_s = max(0.0, total_dur - 1.5)
            fc_parts.append(
                f"[{m_idx}:a]atrim=0:{total_dur:.3f},volume={clip.audio.music_volume:.3f},"
                f"afade=t=in:st=0:d=0.6,afade=t=out:st={fade_out_s:.3f}:d=1.5[m_bed]"
            )
            if clip.audio.music_ducking and caps.get("sidechaincompress"):
                fc_parts.append(
                    f"[{cur_a}]asplit=2[av_sc][av_mix];"
                    f"[m_bed][av_sc]sidechaincompress=threshold=0.05:ratio=6:attack=40:release=320[m_duck];"
                    f"[av_mix][m_duck]amix=inputs=2:duration=first:normalize=0[a_mus]"
                )
            else:
                fc_parts.append(f"[{cur_a}][m_bed]amix=inputs=2:duration=first:normalize=0[a_mus]")
            cur_a = "a_mus"

        if sfx_files:
            mix_labels = [f"[{cur_a}]"]
            for sf in sfx_files:
                extra_inputs += ["-i", sf["path"]]
                s_idx = ov_idx
                ov_idx += 1
                delay_ms = max(0, int(round(sf["t"] * 1000)))
                fc_parts.append(f"[{s_idx}:a]volume={sf['gain']:.3f},adelay={delay_ms}|{delay_ms}[sf{s_idx}]")
                mix_labels.append(f"[sf{s_idx}]")
            fc_parts.append(f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=first:normalize=0[a_sfx]")
            cur_a = "a_sfx"

        final_a_label = cur_a

    # First pass encode (video + raw mixed audio)
    v_enc_args, encoder_label = _build_video_encoder_args(nvenc, quality, use_nvenc, hevc_ok)
    out_mp4 = out_dir / f"{clip.id}.mp4"
    target_mp4 = base_mp4 if (final_a_label and clip.audio.loudness != "off" and nvenc.two_pass_loudnorm and caps.get("loudnorm")) else out_mp4

    # Tesla T4 (Turing) has no hardware AV1 decoder — only enable CUDA decode for supported codecs
    hw_decode_codecs = {"h264", "hevc", "vp9", "mpeg2video", "mpeg4", "vp8"}
    try_hw_decode = (
        use_nvenc
        and nvenc.hwaccel_decode
        and caps.get("cuda_hwaccel")
        and (info.codec or "").lower() in hw_decode_codecs
    )

    def _build_cmd(with_hw_decode: bool) -> list[str]:
        c = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "warning"]
        if with_hw_decode:
            c += ["-hwaccel", "cuda"]
        if seek_base > 0.0:
            c += ["-ss", f"{seek_base:.3f}"]
        if seek_end > seek_base + 0.5:
            c += ["-to", f"{seek_end:.3f}"]
        c += ["-i", str(src)]
        c += extra_inputs
        c += ["-filter_complex", ";".join(fc_parts)]
        c += ["-map", "[v_out]"]
        if final_a_label:
            c += ["-map", f"[{final_a_label}]", "-c:a", "aac", "-b:a", "192k", "-ar", "48000"]
        else:
            c += ["-an"]
        c += v_enc_args + ["-movflags", "+faststart", str(target_mp4)]
        return c

    if progress_cb:
        progress_cb(f"Encoding with {encoder_label} ({'CUDA' if try_hw_decode else 'SW'} decode of {info.codec or 'video'})…", 0.35)

    proc = subprocess.run(_build_cmd(try_hw_decode), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=True, timeout=1800)
    if proc.returncode != 0 and try_hw_decode:
        if progress_cb:
            progress_cb("Retrying with software decode + GPU NVENC encode…", 0.40)
        proc = subprocess.run(_build_cmd(False), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=True, timeout=1800)
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg render failed ({encoder_label}): {(proc.stdout or '')[-1200:]}")

    # Optional 2-pass EBU R128 loudnorm remux (copies video stream losslessly in ~0.3s!)
    if target_mp4 == base_mp4:
        if progress_cb:
            progress_cb(f"Mastering audio ({LOUDNESS_LUFS[clip.audio.loudness]} LUFS 2-pass)…", 0.80)
        lufs = LOUDNESS_LUFS[clip.audio.loudness] or -14.0
        stats = measure_loudnorm_stats(base_mp4, target_lufs=lufs)
        ln_filter = build_loudnorm_filter(clip.audio.loudness, stats)
        ln_cmd = [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "warning",
            "-i", str(base_mp4),
            "-c:v", "copy",
            "-af", ln_filter,
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
            "-movflags", "+faststart",
            str(out_mp4),
        ]
        ln_proc = subprocess.run(ln_cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=True, timeout=300)
        if ln_proc.returncode != 0:
            base_mp4.replace(out_mp4)

    # Best-sharpness cover JPG thumbnail
    if progress_cb:
        progress_cb("Generating cover image…", 0.92)
    cover_jpg = out_dir / f"{clip.id}_cover.jpg"
    try:
        sharp_t = pick_sharpest_frame_time(out_mp4, 0.2, max(0.5, total_dur - 0.2), samples=6)
        extract_frame(out_mp4, sharp_t, cover_jpg, width=min(720, out_w))
    except Exception:
        pass

    elapsed = round(time.time() - t_start, 2)
    size_mb = round(out_mp4.stat().st_size / (1024 * 1024), 2) if out_mp4.exists() else 0.0
    if progress_cb:
        progress_cb(f"Rendered {size_mb} MB in {elapsed}s ({encoder_label})", 1.0)

    return {
        "output_mp4": str(out_mp4),
        "cover_jpg": str(cover_jpg) if cover_jpg.exists() else None,
        "srt_path": str(srt_path),
        "ass_path": str(ass_path),
        "stats": {
            "encoder": encoder_label,
            "width": out_w,
            "height": out_h,
            "fps": target_fps,
            "duration_s": round(total_dur, 2),
            "time_saved_s": plan["time_saved_s"],
            "cut_count": plan["cut_count"],
            "size_mb": size_mb,
            "render_seconds": elapsed,
            "gpu_used": use_nvenc,
            "layout": eff_layout,
        },
        "edit_plan": plan,
    }

"""Core Pydantic data models for ClipMint Studio."""
from __future__ import annotations

import time
import uuid
from typing import Any, Literal, Optional
from pydantic import BaseModel, Field


def new_id(prefix: str = "") -> str:
    uid = uuid.uuid4().hex[:10]
    return f"{prefix}_{uid}" if prefix else uid


ContentKind = Literal[
    "auto",
    "stream",
    "podcast",
    "vlog",
    "tutorial",
    "sports",
    "comedy",
    "talking_head",
]

AspectRatio = Literal["9:16", "4:5", "1:1", "16:9"]
LayoutMode = Literal["auto", "fill", "stacked", "split", "fit", "center"]
TrackMode = Literal["face", "speaker", "manual", "center"]
CaptionStyle = Literal[
    "hustle",
    "bounce",
    "highlight",
    "neon",
    "deepdive",
    "karaoke",
    "cinema",
    "marker",
    "clean",
    "off",
]
RenderTarget = Literal["colab_t4", "colab_l4", "colab_a100", "colab_cpu", "local_gpu", "local_cpu"]
QualityPreset = Literal["draft", "balanced", "t4_ultra", "archival"]
VoiceBoostLevel = Literal["off", "light", "strong"]
SfxMode = Literal["off", "subtle", "punchy"]
LookPreset = Literal["original", "crisp", "warm", "moody", "vivid", "noir", "teal_orange", "retro"]
TransitionType = Literal["none", "zoom", "flash", "whip", "glitch", "dip"]
LoudnessTarget = Literal["off", "social_14", "podcast_16", "gaming_11"]


class WordTiming(BaseModel):
    w: str
    s: float
    e: float
    prob: float = 1.0
    speaker: Optional[str] = None


class TranscriptSegment(BaseModel):
    id: int = 0
    s: float
    e: float
    text: str
    speaker: Optional[str] = None
    words: list[WordTiming] = Field(default_factory=list)


class NormalizedBox(BaseModel):
    """Normalized rectangle (0..1) in source video coordinates."""
    x: float = 0.0
    y: float = 0.0
    w: float = 0.25
    h: float = 0.25


class VideoPiece(BaseModel):
    """One kept slice of the timeline (supports CapCut-style split/delete/speed/volume)."""
    id: str = Field(default_factory=lambda: new_id("seg"))
    start: float
    end: float
    speed: float = Field(default=1.0, ge=0.25, le=4.0)
    volume: float = Field(default=1.0, ge=0.0, le=3.0)
    deleted: bool = False


class ZoomKeyframe(BaseModel):
    id: str = Field(default_factory=lambda: new_id("zm"))
    start: float
    end: float
    factor: float = Field(default=1.35, ge=1.05, le=2.5)
    aim_x: float = Field(default=0.5, ge=0.0, le=1.0)
    aim_y: float = Field(default=0.45, ge=0.0, le=1.0)
    easing: Literal["smooth", "punch", "linear"] = "smooth"
    source: Literal["manual", "auto_emphasis", "auto_action"] = "manual"
    enabled: bool = True


class OverlayElement(BaseModel):
    id: str = Field(default_factory=lambda: new_id("ov"))
    kind: Literal[
        "title", "text", "label", "marker", "lower", "number",
        "part", "arrow", "circle", "underline", "box",
        "comment", "subscribe", "follow", "sticker", "broll", "reaction",
    ] = "text"
    text: str = ""
    subtext: str = ""
    asset_path: Optional[str] = None
    start: float = 0.0
    end: float = 3.0
    x: float = Field(default=0.5, ge=0.0, le=1.0)
    y: float = Field(default=0.25, ge=0.0, le=1.0)
    scale: float = Field(default=1.0, ge=0.2, le=3.0)
    color: str = "#ffffff"
    bg_color: str = "#000000aa"
    font: str = "Montserrat"
    mode: Literal["fullscreen", "pip", "overlay"] = "overlay"
    ken_burns: bool = True
    opacity: float = Field(default=1.0, ge=0.1, le=1.0)


class CaptionOptions(BaseModel):
    style: CaptionStyle = "hustle"
    font: str = "Montserrat"
    fg_color: str = "#ffffff"
    hi_color: str = "#ffd600"
    kw_color: str = "#2bff88"
    outline_color: str = "#000000"
    box_enabled: bool = True
    box_color: str = "#000000aa"
    uppercase: bool = True
    words_per_line: int = Field(default=3, ge=1, le=8)
    size_pct: int = Field(default=100, ge=50, le=200)
    position: Literal["auto", "top", "middle", "bottom", "custom"] = "auto"
    y_pct: int = Field(default=70, ge=18, le=92)
    ai_keywords: bool = True
    keywords: list[str] = Field(default_factory=list)
    ai_emojis: bool = True
    remove_fillers: bool = True
    hinglish: bool = False
    translate_to: str = "original"
    rtl: bool = False


class SmartEditOptions(BaseModel):
    cut_pauses: bool = True
    min_pause_s: float = Field(default=0.45, ge=0.2, le=2.5)
    silence_db: float = Field(default=-32.0, ge=-55.0, le=-15.0)
    breath_pad_ms: int = Field(default=90, ge=0, le=300)
    keep_dramatic_beat: bool = True
    remove_fillers: bool = True
    filler_words: list[str] = Field(default_factory=lambda: ["um", "uh", "uhm", "erm", "hmm"])
    cold_open_replay: bool = False
    cold_open_s: float = Field(default=2.5, ge=1.0, le=5.0)
    cold_open_flash: bool = True
    auto_punch_ins: bool = True
    punch_factor: float = Field(default=1.16, ge=1.05, le=1.4)
    punch_cooldown_s: float = Field(default=7.5, ge=2.5, le=20.0)
    action_zooms: bool = False
    hook_line_enabled: bool = True
    hook_line_s: float = Field(default=2.8, ge=1.0, le=6.0)
    persistent_title: bool = False
    progress_bar: bool = True
    progress_color: str = "#12b76a"
    progress_pos: Literal["top", "bottom"] = "bottom"


class AudioOptions(BaseModel):
    voice_boost: VoiceBoostLevel = "light"
    loudness: LoudnessTarget = "social_14"
    music_enabled: bool = False
    music_path: Optional[str] = None
    music_volume: float = Field(default=0.18, ge=0.0, le=0.8)
    music_ducking: bool = True
    sfx_mode: SfxMode = "subtle"
    custom_sounds_enabled: bool = True
    master_gain_db: float = Field(default=0.0, ge=-12.0, le=12.0)


class LookOptions(BaseModel):
    preset: LookPreset = "original"
    brightness: float = Field(default=1.0, ge=0.6, le=1.5)
    contrast: float = Field(default=1.0, ge=0.6, le=1.6)
    saturation: float = Field(default=1.0, ge=0.0, le=2.0)
    gamma: float = Field(default=1.0, ge=0.6, le=1.5)
    temperature: float = Field(default=0.0, ge=-1.0, le=1.0)
    sharpen: float = Field(default=0.0, ge=0.0, le=1.5)
    vignette: float = Field(default=0.0, ge=0.0, le=1.0)
    grain: float = Field(default=0.0, ge=0.0, le=1.0)
    cinema_bars: bool = False
    transition: TransitionType = "zoom"


class FrameOptions(BaseModel):
    aspect: AspectRatio = "9:16"
    resolution: Literal["720p", "1080p", "1440p", "source"] = "1080p"
    fps: Literal["source", "30", "60"] = "30"
    layout: LayoutMode = "auto"
    track_mode: TrackMode = "face"
    manual_pan_x: float = Field(default=0.5, ge=0.0, le=1.0)
    manual_pan_y: float = Field(default=0.5, ge=0.0, le=1.0)
    smoothing: float = Field(default=0.18, ge=0.02, le=0.8)
    base_zoom: float = Field(default=1.0, ge=1.0, le=2.0)
    split_ratio: float = Field(default=0.38, ge=0.22, le=0.65)
    webcam_box: Optional[NormalizedBox] = None
    show_safe_zones: bool = False


class BrandOptions(BaseModel):
    brand_id: Optional[str] = None
    logo_path: Optional[str] = None
    logo_pos: Literal["tl", "tr", "bl", "br"] = "tr"
    logo_size_pct: int = Field(default=13, ge=5, le=30)
    logo_opacity: float = Field(default=0.9, ge=0.1, le=1.0)
    watermark_text: str = ""
    cta_enabled: bool = False
    cta_text: str = "Follow for more"
    cta_handle: str = ""
    cta_duration_s: float = Field(default=2.2, ge=1.0, le=5.0)


class Scorecard(BaseModel):
    total: int = 70
    grade: str = "Strong"
    hook: int = 70
    moment: int = 70
    look: Optional[int] = None
    energy: Optional[int] = None
    pace: Optional[int] = None
    chat: Optional[int] = None
    why: str = ""
    notes: list[str] = Field(default_factory=list)
    weights: dict[str, float] = Field(
        default_factory=lambda: {"hook": 0.30, "moment": 0.30, "look": 0.15, "energy": 0.12, "pace": 0.08, "chat": 0.05}
    )


class SeoCopy(BaseModel):
    youtube_title: str = ""
    youtube_description: str = ""
    youtube_tags: list[str] = Field(default_factory=list)
    tiktok_caption: str = ""
    reels_caption: str = ""
    linkedin_post: str = ""
    x_post: str = ""
    hook_variants: list[str] = Field(default_factory=list)
    coach_tips: list[str] = Field(default_factory=list)
    suggested_start: Optional[float] = None
    suggested_end: Optional[float] = None


class NvencConfig(BaseModel):
    """Best-potential Turing T4 / Ada L4 / Ampere NVENC tuning controls."""
    codec: Literal["h264_nvenc", "hevc_nvenc"] = "h264_nvenc"
    preset: Literal["p1", "p2", "p3", "p4", "p5", "p6", "p7"] = "p7"
    tune: Literal["hq", "ll", "ull", "lossless"] = "hq"
    rc: Literal["vbr", "constqp", "cbr"] = "vbr"
    cq: int = Field(default=19, ge=12, le=32)
    bitrate_mbps: int = Field(default=12, ge=2, le=60)
    maxrate_mbps: int = Field(default=20, ge=4, le=80)
    spatial_aq: bool = True
    temporal_aq: bool = True
    aq_strength: int = Field(default=8, ge=1, le=15)
    lookahead: int = Field(default=32, ge=0, le=32)
    b_frames: int = Field(default=3, ge=0, le=4)
    ten_bit: bool = False
    hwaccel_decode: bool = True
    two_pass_loudnorm: bool = True
    x264_crf: int = Field(default=19, ge=12, le=30)
    x264_preset: Literal["ultrafast", "veryfast", "fast", "medium", "slow"] = "medium"
    whisper_model: Literal["large-v3-turbo", "large-v3", "distil-large-v3", "medium", "small", "base", "tiny"] = "large-v3-turbo"


class TrackPoint(BaseModel):
    t: float
    x: float
    y: float
    x2: Optional[float] = None
    y2: Optional[float] = None
    faces: int = 1
    mouth_active: Optional[int] = None


class ClipRecipe(BaseModel):
    """Complete deterministic specification for previewing & rendering one clip."""
    id: str = Field(default_factory=lambda: new_id("clip"))
    project_id: str
    title: str = "Untitled Clip"
    hook_title: str = ""
    start: float
    end: float
    custom_span: bool = False
    reaction_mood: Optional[str] = None
    reaction_asset: Optional[str] = None
    pieces: list[VideoPiece] = Field(default_factory=list)
    zooms: list[ZoomKeyframe] = Field(default_factory=list)
    overlays: list[OverlayElement] = Field(default_factory=list)
    track_points: list[TrackPoint] = Field(default_factory=list)
    captions: CaptionOptions = Field(default_factory=CaptionOptions)
    smart_edit: SmartEditOptions = Field(default_factory=SmartEditOptions)
    audio: AudioOptions = Field(default_factory=AudioOptions)
    look: LookOptions = Field(default_factory=LookOptions)
    frame: FrameOptions = Field(default_factory=FrameOptions)
    brand: BrandOptions = Field(default_factory=BrandOptions)
    scorecard: Scorecard = Field(default_factory=Scorecard)
    seo: SeoCopy = Field(default_factory=SeoCopy)
    words_override: Optional[list[WordTiming]] = None
    output_mp4: Optional[str] = None
    cover_jpg: Optional[str] = None
    srt_path: Optional[str] = None
    ass_path: Optional[str] = None
    rendered_at: Optional[float] = None
    rendered_by: Optional[str] = None
    render_stats: dict[str, Any] = Field(default_factory=dict)
    selected: bool = True


class MediaInfo(BaseModel):
    path: str = ""
    filename: str = ""
    url: Optional[str] = None
    title: str = ""
    duration: float = 0.0
    width: int = 1280
    height: int = 720
    fps: float = 30.0
    has_audio: bool = True
    audio_channels: int = 2
    codec: str = ""
    size_bytes: int = 0


class ParsedPromptSpec(BaseModel):
    raw_prompt: str = ""
    num_clips: Optional[int] = None
    auto_clips: bool = True
    min_duration: Optional[float] = None
    max_duration: Optional[float] = None
    exact_spans: list[tuple[float, float]] = Field(default_factory=list)
    content_kind: Optional[ContentKind] = None
    aspect: Optional[AspectRatio] = None
    layout: Optional[LayoutMode] = None
    caption_style: Optional[CaptionStyle] = None
    caption_font: Optional[str] = None
    caption_color: Optional[str] = None
    caption_position: Optional[Literal["auto", "top", "middle", "bottom"]] = None
    caption_size_pct: Optional[int] = None
    caption_box: Optional[bool] = None
    cut_pauses: Optional[bool] = None
    punch_ins: Optional[bool] = None
    action_zooms: Optional[bool] = None
    hook_line_enabled: Optional[bool] = None
    persistent_title: Optional[bool] = None
    cold_open_replay: Optional[bool] = None
    emoji: Optional[bool] = None
    music_enabled: Optional[bool] = None
    sfx_mode: Optional[SfxMode] = None
    voice_boost: Optional[VoiceBoostLevel] = None
    resolution: Optional[Literal["720p", "1080p", "1440p", "source"]] = None
    focus_queries: list[str] = Field(default_factory=list)
    summary_tags: list[str] = Field(default_factory=list)


class Project(BaseModel):
    id: str = Field(default_factory=lambda: new_id("proj"))
    name: str
    profile_id: str = "default"
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)
    media: MediaInfo = Field(default_factory=MediaInfo)
    language: str = "en"
    detected_language: Optional[str] = None
    content_kind: ContentKind = "auto"
    detected_kind: ContentKind = "talking_head"
    prompt: str = ""
    parsed_spec: ParsedPromptSpec = Field(default_factory=ParsedPromptSpec)
    transcript: list[TranscriptSegment] = Field(default_factory=list)
    silences: list[tuple[float, float]] = Field(default_factory=list)
    energy_curve: list[float] = Field(default_factory=list)
    clips: list[ClipRecipe] = Field(default_factory=list)
    status: str = "created"
    captions_only: bool = False


class BrandKit(BaseModel):
    id: str = Field(default_factory=lambda: new_id("brand"))
    name: str
    options: BrandOptions = Field(default_factory=BrandOptions)
    captions: Optional[CaptionOptions] = None
    look: Optional[LookOptions] = None


class ChannelProfile(BaseModel):
    id: str = "default"
    name: str = "Main Channel"
    handle: str = ""
    default_kind: ContentKind = "auto"
    default_aspect: AspectRatio = "9:16"
    default_caption_style: CaptionStyle = "hustle"
    brand: BrandOptions = Field(default_factory=BrandOptions)
    saved_prompts: list[str] = Field(default_factory=lambda: [
        "3 high-energy hooks around 30s, punch captions, cut dead air",
        "best funny moments, webcam on top, loud voice boost, sound effects",
        "5 podcast hot takes, 45-60s, clean captions at bottom, cold open",
    ])
    style_presets: list[dict[str, Any]] = Field(default_factory=list)
    youtube_connected: bool = False
    score_weights: dict[str, float] = Field(
        default_factory=lambda: {"hook": 0.30, "moment": 0.30, "look": 0.15, "energy": 0.12, "pace": 0.08, "chat": 0.05}
    )


class PostPlanItem(BaseModel):
    id: str = Field(default_factory=lambda: new_id("post"))
    project_id: str
    clip_id: str
    profile_id: str = "default"
    platform: Literal["youtube_shorts", "tiktok", "instagram_reels", "linkedin", "x"] = "youtube_shorts"
    title: str = ""
    caption: str = ""
    scheduled_at: str = ""
    status: Literal["draft", "scheduled", "uploaded", "reminded", "failed"] = "draft"
    remote_url: Optional[str] = None
    views: Optional[int] = None
    likes: Optional[int] = None
    retention_pct: Optional[float] = None
    error: Optional[str] = None


class JobEvent(BaseModel):
    ts: float = Field(default_factory=time.time)
    stage: str = "info"
    progress: float = 0.0
    message: str = ""
    level: Literal["info", "ok", "warn", "err"] = "info"
    data: dict[str, Any] = Field(default_factory=dict)


class JobState(BaseModel):
    id: str = Field(default_factory=lambda: new_id("job"))
    kind: str
    project_id: Optional[str] = None
    clip_id: Optional[str] = None
    status: Literal["queued", "running", "paused", "completed", "failed", "cancelled"] = "queued"
    stage: str = "queued"
    progress: float = 0.0
    eta_seconds: Optional[float] = None
    target: str = "local_cpu"
    message: str = ""
    error: Optional[str] = None
    error_code: Optional[str] = None
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)
    result: dict[str, Any] = Field(default_factory=dict)
    logs: list[JobEvent] = Field(default_factory=list)

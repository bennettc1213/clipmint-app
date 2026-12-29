"""Tests for shared engine: prompt parser, edit plan, ASS captions, style match, and real FFmpeg render."""
from pathlib import Path

from clipmint_studio.ai.prompt_parser import parse_plain_prompt
from clipmint_studio.ai.ranker import find_viral_clips
from clipmint_studio.engine.captions import build_ass_subtitles, devanagari_to_hinglish
from clipmint_studio.engine.edit_plan import build_edit_plan
from clipmint_studio.engine.media import probe_media, spread_words
from clipmint_studio.engine.renderer import render_clip
from clipmint_studio.engine.style_match import analyze_reference_style
from clipmint_studio.models import (
    ClipRecipe,
    OverlayElement,
    TranscriptSegment,
    VideoPiece,
    WordTiming,
    ZoomKeyframe,
)

_LOCAL_FIXTURE = Path(__file__).parent / "fixture.mp4"
FIXTURE = _LOCAL_FIXTURE if _LOCAL_FIXTURE.exists() else Path(__file__).resolve().parents[2] / "tests" / "fixture.mp4"


def test_prompt_parser_rich():
    spec = parse_plain_prompt("give me 4 funny clips around 35s, webcam on top, bounce captions in yellow, cut dead air, cold open, strong voice boost")
    assert spec.num_clips == 4
    assert spec.layout == "stacked"
    assert spec.caption_style == "bounce"
    assert spec.caption_color == "#ffd600"
    assert spec.cut_pauses is True
    assert spec.cold_open_replay is True
    assert spec.voice_boost == "strong"
    assert spec.min_duration == 25.0
    assert spec.max_duration == 47.0

    span = parse_plain_prompt("cut 01:15 to 02:05 16:9 no captions")
    assert span.exact_spans == [(75.0, 125.0)]
    assert span.aspect == "16:9"
    assert span.caption_style == "off"


def test_hinglish_rule():
    res = devanagari_to_hinglish("भाई ये गेम क्या है")
    assert res and not any("\u0900" <= ch <= "\u097f" for ch in res)


def test_edit_plan_and_ass():
    words = spread_words("Wait for this insane secret! um Let's go right now.", 0.0, 6.0)
    clip = ClipRecipe(
        project_id="p_test",
        title="Insane Secret",
        hook_title="WAIT FOR THIS",
        start=0.0,
        end=6.0,
        pieces=[VideoPiece(start=0.0, end=6.0)],
        zooms=[ZoomKeyframe(start=1.0, end=2.5, factor=1.4, source="manual")],
    )
    plan = build_edit_plan(clip, words, silences=[(2.2, 3.0)], energy_curve=[0.2, 0.4, 0.9, 0.5], duration=6.0)
    assert plan["total_duration"] > 1.0
    assert len(plan["zooms"]) >= 1
    out_words = [WordTiming.model_validate(w) for w in plan["words"]]
    ass = build_ass_subtitles(clip, out_words, 1080, 1920, plan["total_duration"], "fill")
    assert "Dialogue:" in ass and "WAIT FOR THIS" in ass


def test_end_to_end_real_render(tmp_path: Path):
    assert FIXTURE.exists()
    info = probe_media(FIXTURE)
    assert info.duration > 0.5

    clip_end = min(info.duration, 4.0)
    words = spread_words("This is a live ClipMint Studio test render right now!", 0.0, clip_end)
    clip = ClipRecipe(
        project_id="p_e2e",
        title="E2E Test Render",
        hook_title="STUDIO TEST",
        start=0.0,
        end=clip_end,
        pieces=[VideoPiece(start=0.0, end=clip_end)],
        overlays=[OverlayElement(kind="label", text="TEST BADGE", start=0.3, end=2.2, x=0.5, y=0.22)],
        zooms=[ZoomKeyframe(start=0.8, end=2.0, factor=1.22, source="manual")],
    )
    clip.frame.resolution = "720p"
    clip.smart_edit.cold_open_replay = False
    clip.audio.loudness = "social_14"

    res = render_clip(
        source_path=FIXTURE,
        clip=clip,
        all_words=words,
        output_dir=tmp_path,
        prefer_gpu=False,
        quality="draft",
    )
    out_mp4 = Path(res["output_mp4"])
    assert out_mp4.exists() and out_mp4.stat().st_size > 10_000
    assert Path(res["srt_path"]).exists()
    assert Path(res["ass_path"]).exists()
    out_info = probe_media(out_mp4)
    assert out_info.width == 720 and out_info.height == 1280

    # Style match also works on real media
    sm = analyze_reference_style(FIXTURE)
    assert "suggested_patch" in sm and sm["metrics"]["duration_s"] > 0

    # Offline ranker produces valid scored clip
    segs = [TranscriptSegment(id=0, s=0.0, e=clip_end, text="Why is this secret so crazy?", words=words)]
    clips, kind, used = find_viral_clips("p_e2e", "Test", segs, [0.3, 0.8], info.duration, parse_plain_prompt("1 clip"))
    assert len(clips) == 1 and used == "offline" and clips[0].scorecard.total > 0

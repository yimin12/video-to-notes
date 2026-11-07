"""Pure-logic tests for the YouTube import (no network)."""

from pathlib import Path

import pytest

from vconvert import youtube as yt


@pytest.mark.parametrize("url", [
    "https://www.youtube.com/watch?v=wPYuRwz6Mcc",
    "https://youtu.be/wPYuRwz6Mcc?t=30",
    "https://www.youtube.com/watch?v=wPYuRwz6Mcc&list=PLx&index=3",
    "https://m.youtube.com/watch?v=wPYuRwz6Mcc&feature=share",
    "https://www.youtube.com/shorts/wPYuRwz6Mcc",
])
def test_canonical_video_forms_collapse_to_one(url):
    assert yt.canonical(url) == "https://www.youtube.com/watch?v=wPYuRwz6Mcc"


def test_canonical_playlist_and_rejections():
    assert yt.canonical("https://www.youtube.com/playlist?list=PLabc") == "https://www.youtube.com/playlist?list=PLabc"
    with pytest.raises(ValueError):
        yt.canonical("https://vimeo.com/123")
    with pytest.raises(ValueError):
        yt.canonical("https://www.youtube.com/")
    assert yt.is_youtube("https://youtu.be/x") and not yt.is_youtube("/Volumes/x.mp4")


def test_plan_entries_names_playlist_items_in_order(tmp_path):
    info = {"kind": "playlist", "title": "System Design: Basics/Advanced", "channel": "s09g",
            "entries": [{"id": "a", "url": "u1", "title": "intro?", "duration": 60, "index": 1},
                        {"id": "b", "url": "u2", "title": "part 2: queues", "duration": 120, "index": 2}]}
    plan = yt.plan_entries(info, tmp_path)
    assert [p["dest"].name for p in plan] == ["01_intro.mp4", "02_part 2_ queues.mp4"]
    assert plan[0]["folder"] == "YouTube/System Design_ Basics_Advanced"
    assert plan[0]["exists"] is False


def test_plan_entries_single_video_uses_channel_and_date(tmp_path):
    info = {"kind": "video", "title": "chat service", "channel": "s09g", "upload_date": "20250527",
            "entries": [{"id": "a", "url": "u", "title": "chat service", "duration": 1405, "index": 0}]}
    plan = yt.plan_entries(info, tmp_path)
    assert plan[0]["dest"] == tmp_path / "YouTube/s09g/20250527_chat service.mp4"
    plan = yt.plan_entries(info, tmp_path, folder="Courses/SD")
    assert plan[0]["folder"] == "Courses/SD"


VTT = """WEBVTT
Kind: captions
Language: zh-Hans

00:00:00.000 --> 00:00:02.500
大家好

00:00:02.500 --> 00:00:05.000
大家好

00:00:05.000 --> 00:00:09.000
今天<c>讲</c>聊天系统
的设计

01:02:03.250 --> 01:02:05.000
结束
"""


def test_vtt_to_segments_dedups_and_strips_tags():
    segs = yt.vtt_to_segments(VTT)
    assert [s["text"] for s in segs] == ["大家好", "今天讲聊天系统 的设计", "结束"]
    assert segs[0] == {"start": 0.0, "end": 2.5, "text": "大家好"}
    assert segs[-1]["start"] == 3723.25


def test_pick_subtitle_prefers_manual_then_language_order():
    src = {"subtitles": {"en": "v.en.vtt", "zh-Hans": "v.zh-Hans.vtt", "ja": "v.ja.vtt"},
           "manual_sub_langs": ["en", "zh-Hans"]}
    assert yt.pick_subtitle(src) == ("zh-Hans", "v.zh-Hans.vtt")
    assert yt.pick_subtitle({"subtitles": {"en": "v.en.vtt"}, "manual_sub_langs": []}) is None
    assert yt.pick_subtitle({"subtitles": {"en": "v.en.vtt"}, "manual_sub_langs": []}, prefer_manual=False) \
        == ("en", "v.en.vtt")


def test_transcript_markdown_inserts_chapters(tmp_path):
    p = tmp_path / "x.zh-Hans.vtt"
    p.write_text(VTT)
    t = yt.transcript_from_subtitles(p, "zh-Hans")
    md = yt.transcript_markdown(t, "chat", [{"title": "开场", "start": 0}, {"title": "需求", "start": 4}])
    assert md.startswith("# Transcript — chat")
    assert "## 开场" in md and "## 需求" in md
    assert md.index("## 开场") < md.index("大家好") < md.index("## 需求") < md.index("今天讲")
    assert "[01:02:03]" in md


def test_chapter_sample_times_cover_ends_and_long_chapters():
    from vconvert.frames import chapter_sample_times
    chapters = [{"title": "a", "start": 0}, {"title": "b", "start": 100}, {"title": "c", "start": 400}]
    times = chapter_sample_times(chapters, 420, every=120)
    assert times == [99.0, 220.0, 399.0, 419.0]      # chapter ends, plus one mid-sample in the 300 s chapter
    assert chapter_sample_times([], 60) == []


def test_classify_error_gives_actionable_message():
    assert "YTDLP_COOKIES" in yt.classify_error("ERROR: Sign in to confirm you're not a bot")
    assert "私有" in yt.classify_error("ERROR: Private video. Sign in if you've been granted access")
    assert yt.estimate_minutes(1405, True) < yt.estimate_minutes(1405, False)


def test_pick_subtitle_auto_prefers_original_language_over_machine_translation():
    src = {"subtitles": {"en": "v.en.vtt", "zh-Hans": "v.zh-Hans.vtt"}, "manual_sub_langs": [], "language": "en"}
    assert yt.pick_subtitle(src, prefer_manual=False) == ("en", "v.en.vtt")

"""Fast unit tests - no ffmpeg, no whisper, no network."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from vconvert.cache import video_key  # noqa: E402
from vconvert.server.tasks import _progress_from, _slug  # noqa: E402
from vconvert.transcribe import fmt_ts, to_markdown  # noqa: E402


def test_url_key_is_stable():
    url = "https://www.youtube.com/watch?v=abc123"
    assert video_key(url) == video_key(url)
    assert video_key(url) != video_key(url + "x")


def test_fmt_ts():
    assert fmt_ts(0) == "00:00:00"
    assert fmt_ts(3725.9) == "01:02:05"


def test_to_markdown_groups_segments():
    transcript = {"language": "en", "segments": [
        {"start": 0.0, "end": 20.0, "text": "Hello."},
        {"start": 20.0, "end": 45.0, "text": "World."},
        {"start": 45.0, "end": 50.0, "text": "Again."},
    ]}
    md = to_markdown(transcript, "Demo")
    assert md.startswith("# Transcript — Demo")
    assert "[00:00:00]" in md and "Hello. World." in md


def test_load_wav_reads_pcm_and_rejects_other_formats(tmp_path):
    import wave

    import pytest

    from vconvert.transcribe import load_wav

    good = tmp_path / "chunk-000.wav"
    with wave.open(str(good), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
        w.writeframes((16384).to_bytes(2, "little", signed=True) * 160)
    samples = load_wav(good)
    assert samples.dtype.name == "float32" and len(samples) == 160
    assert abs(samples[0] - 0.5) < 1e-6

    stereo = tmp_path / "chunk-001.wav"
    with wave.open(str(stereo), "wb") as w:
        w.setnchannels(2); w.setsampwidth(2); w.setframerate(44100)
        w.writeframes(b"\x00\x00" * 4)
    with pytest.raises(ValueError):
        load_wav(stereo)


def test_progress_mapping():
    assert _progress_from("Transcribing chunk 1/1...") == 10   # just started
    assert _progress_from("Transcribing chunk 1/1 50%") == 10 + 35          # halfway through the only chunk
    assert _progress_from("Transcribing chunk 2/4 50%") == 10 + int(70 * 1.5 / 4)
    assert _progress_from("Transcribing chunk 3/5...") == 10 + int(70 * 2 / 5)
    assert _progress_from("Summarizing span 2/4...") == 80 + int(15 * 1 / 4)
    assert _progress_from("Loading Whisper model 'medium'...") is None


def test_slug_sanitizes():
    assert _slug("My Video: Part 1/2") == "My-Video_-Part-1_2"
    assert _slug("") == "untitled"


def test_segment_end_times_finds_slide_changes(tmp_path):
    import shutil
    import subprocess

    import pytest

    from vconvert.frames import has_video_stream, segment_end_times

    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg not installed")
    video = tmp_path / "slides.mp4"
    # 3 "slides": black 8s, white 8s, gray 8s
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=black:s=160x90:d=8",
         "-f", "lavfi", "-i", "color=white:s=160x90:d=8",
         "-f", "lavfi", "-i", "color=gray:s=160x90:d=8",
         "-filter_complex", "[0][1][2]concat=n=3", str(video)], check=True)
    assert has_video_stream(video)
    times = segment_end_times(video)
    assert len(times) == 3
    assert 4 <= times[0] <= 8 and 12 <= times[1] <= 16


def test_copy_note_frames_copies_only_referenced(tmp_path, monkeypatch):
    from vconvert.cache import Cache
    from vconvert.frames import copy_note_frames

    monkeypatch.chdir(tmp_path)
    cache = Cache("https://example.com/v")
    (cache.dir / "frames").mkdir()
    for n in ("f-0001.jpg", "f-0002.jpg"):
        (cache.dir / "frames" / n).write_bytes(b"jpg")
    out = tmp_path / "out"
    note = "![盈亏图](frames/f-0002.jpg)\n\n$$a=b$$ ![x](frames/f-0099.jpg)"
    assert copy_note_frames(note, cache, out) == 1
    assert [p.name for p in (out / "frames").iterdir()] == ["f-0002.jpg"]


def test_output_dir_mirrors_course_and_chapter():
    from vconvert.server.tasks import output_dir

    assert output_dir("", "My Video: 1").as_posix() == "My-Video_-1"
    assert (output_dir("示例课程初级期权课/Chapter 1 - 基础", "1.1_看涨期权？").as_posix()
            == "示例课程初级期权课/Chapter 1 - 基础/1.1_看涨期权？")
    assert ".." not in output_dir("../../etc", "x").parts

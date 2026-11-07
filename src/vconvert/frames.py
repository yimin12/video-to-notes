"""Stage 2b: video -> candidate still frames (slides, formulas, charts).

Samples tiny grayscale thumbnails through one streaming ffmpeg pass, splits
the video into visually stable segments, and saves the *last* frame of each
segment as a JPEG - on animated slides that is the fully built-up one.

Layout:  .cache/<key>/frames/f-NNNN.jpg + frames/index.json
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from .cache import Cache

SAMPLE_EVERY = 2.0        # seconds between thumbnails
THUMB_W, THUMB_H = 32, 18
CHANGE_THRESHOLD = 10.0   # mean abs gray-level diff that starts a new segment
MIN_SEGMENT = 4.0         # ignore flashes shorter than this
MAX_FRAMES = 150
FRAME_WIDTH = 1280


def has_video_stream(media: Path) -> bool:
    out = subprocess.run(
        ["ffprobe", "-v", "quiet", "-select_streams", "v:0", "-show_entries",
         "stream=codec_type", "-of", "csv=p=0", str(media)],
        capture_output=True, text=True).stdout
    return "video" in out


def segment_end_times(media: Path) -> list[float]:
    """Timestamps (s) of the last sampled frame of each stable segment."""
    import numpy as np

    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(media), "-an",
         "-vf", f"fps=1/{SAMPLE_EVERY},scale={THUMB_W}:{THUMB_H},format=gray",
         "-f", "rawvideo", "-"],
        capture_output=True, check=True).stdout
    thumbs = np.frombuffer(raw, dtype=np.uint8).reshape(-1, THUMB_H * THUMB_W)
    if len(thumbs) == 0:
        return []
    diffs = np.abs(thumbs[1:].astype(np.int16) - thumbs[:-1].astype(np.int16)).mean(axis=1)

    times, seg_start = [], 0
    for i, d in enumerate(diffs, start=1):
        if d > CHANGE_THRESHOLD:
            if (i - seg_start) * SAMPLE_EVERY >= MIN_SEGMENT:
                times.append((i - 1) * SAMPLE_EVERY)
            seg_start = i
    times.append((len(thumbs) - 1) * SAMPLE_EVERY)

    if len(times) > MAX_FRAMES:  # keep an even spread
        step = len(times) / MAX_FRAMES
        times = [times[int(k * step)] for k in range(MAX_FRAMES)]
    return times


def extract_frames(media: Path, cache: Cache, on_progress=print) -> list[dict]:
    """Returns [{"file": "f-0001.jpg", "time": 12.0, "path": "..."}], cached."""
    frames_dir = cache.dir / "frames"
    index = frames_dir / "index.json"
    if index.exists():
        return json.loads(index.read_text())
    frames_dir.mkdir(exist_ok=True)
    if not has_video_stream(media):
        index.write_text("[]")
        return []

    on_progress("Scanning video for slides...")
    frames = []
    for n, t in enumerate(segment_end_times(media), start=1):
        name = f"f-{n:04d}.jpg"
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-ss", f"{t:.2f}", "-i", str(media),
             "-frames:v", "1", "-vf", f"scale='min({FRAME_WIDTH},iw)':-2",
             "-q:v", "3", str(frames_dir / name)],
            check=True)
        frames.append({"file": name, "time": t, "path": str(frames_dir / name)})
    index.write_text(json.dumps(frames))
    on_progress(f"Kept {len(frames)} candidate frames")
    return frames


def add_frames_at(media: Path, cache: Cache, times: list[float], min_gap: float = 8.0) -> list[dict]:
    """Append frames at explicit timestamps (e.g. chapter ends of a whiteboard video, where
    incremental drawing never trips the scene-change detector). Skips times within
    `min_gap` seconds of an existing frame. Returns the full, updated frame list."""
    frames_dir = cache.dir / "frames"
    index = frames_dir / "index.json"
    frames = json.loads(index.read_text()) if index.exists() else []
    if not has_video_stream(media):
        return frames
    have = sorted(f["time"] for f in frames)
    added = []
    for t in sorted(set(round(x, 2) for x in times)):
        if t < 0 or any(abs(t - h) < min_gap for h in have):
            continue
        n = len(frames) + len(added) + 1
        name = f"f-{n:04d}.jpg"
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-ss", f"{t:.2f}", "-i", str(media),
             "-frames:v", "1", "-vf", f"scale='min({FRAME_WIDTH},iw)':-2",
             "-q:v", "3", str(frames_dir / name)],
            check=True)
        added.append({"file": name, "time": t, "path": str(frames_dir / name)})
        have.append(t)
    if added:
        frames = sorted(frames + added, key=lambda f: f["time"])
        index.write_text(json.dumps(frames))
    return frames


def chapter_sample_times(chapters: list[dict], duration: float, every: float = 120.0) -> list[float]:
    """Where a chaptered talk is worth a still: 1 s before each chapter ends (the finished
    drawing) plus every `every` seconds inside long chapters (the drawing in progress)."""
    starts = sorted(c["start"] for c in chapters) + [duration]
    times = []
    for a, b in zip(starts, starts[1:]):
        if b - a < 5:
            continue
        t = a + every
        while t < b - every / 2:
            times.append(t)
            t += every
        times.append(max(a, b - 1.0))
    return times


def copy_note_frames(note_md: str, cache: Cache, out_dir: Path) -> int:
    """Copy the screenshots a note references into <out_dir>/frames/."""
    import re
    import shutil

    names = set(re.findall(r"frames/(f-\d{4}\.jpg)", note_md))
    if not names:
        return 0
    (out_dir / "frames").mkdir(parents=True, exist_ok=True)
    copied = 0
    for name in names:
        src = cache.dir / "frames" / name
        if src.exists():
            shutil.copy2(src, out_dir / "frames" / name)
            copied += 1
    return copied

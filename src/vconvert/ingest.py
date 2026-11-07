"""Stage 1: input (local file or URL) -> 16 kHz mono WAV -> 10-min chunks.

Everything streams through ffmpeg, so memory stays flat regardless of
video length; intermediates land in the cache dir on disk.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from .cache import Cache

CHUNK_SECONDS = 600  # 10-minute chunks: resume granularity for transcription

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".flv",
              ".mp3", ".m4a", ".wav", ".aac", ".flac", ".ogg"}


def _run(cmd: list[str]) -> str:
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"{cmd[0]} failed:\n{proc.stderr[-2000:]}")
    return proc.stdout


def is_url(source: str) -> bool:
    return source.startswith(("http://", "https://"))


def download(url: str, cache: Cache) -> Path:
    """Fetch <=720p video via yt-dlp (frames are needed for formula screenshots)."""
    existing = list(cache.dir.glob("source.*"))
    if existing:
        return existing[0]
    title = _run(["yt-dlp", "--print", "title", "--no-download", url]).strip()
    cache.write_meta(title=title, source=url)
    _run(["yt-dlp", "-f", "b[height<=720]/bv*[height<=720]+ba/b", "-o", str(cache.dir / "source.%(ext)s"), url])
    return next(cache.dir.glob("source.*"))


def extract_audio(media: Path, cache: Cache) -> Path:
    """media file -> 16 kHz mono WAV (what Whisper wants). ~115 MB/hour on disk."""
    if cache.audio.exists():
        return cache.audio
    tmp = cache.audio.with_suffix(".tmp.wav")
    _run(["ffmpeg", "-y", "-i", str(media), "-vn", "-ac", "1", "-ar", "16000",
          "-c:a", "pcm_s16le", str(tmp)])
    tmp.rename(cache.audio)  # atomic: no half-written audio.wav after a crash
    return cache.audio


def split_chunks(cache: Cache) -> list[Path]:
    """audio.wav -> chunks/chunk-NNN.wav of CHUNK_SECONDS each."""
    done_marker = cache.chunks_dir / ".complete"
    if done_marker.exists():
        return sorted(cache.chunks_dir.glob("chunk-*.wav"))
    for old in cache.chunks_dir.glob("chunk-*.wav"):
        old.unlink()  # partial split from a crashed run: redo cleanly
    _run(["ffmpeg", "-y", "-i", str(cache.audio), "-f", "segment",
          "-segment_time", str(CHUNK_SECONDS), "-c", "copy",
          str(cache.chunks_dir / "chunk-%03d.wav")])
    done_marker.touch()
    return sorted(cache.chunks_dir.glob("chunk-*.wav"))


def probe_duration(media: Path) -> float:
    out = _run(["ffprobe", "-v", "quiet", "-show_entries", "format=duration",
                "-of", "csv=p=0", str(media)])
    return float(out.strip())


def prepare(source: str, cache: Cache) -> list[Path]:
    """Full stage 1: returns the list of chunk WAVs, using cache when present."""
    if is_url(source):
        media = download(source, cache)
    else:
        media = Path(source)
        cache.write_meta(title=media.stem, source=str(media.resolve()))
    cache.write_meta(media=str(Path(media).resolve()))
    extract_audio(media, cache)
    cache.write_meta(duration_seconds=probe_duration(cache.audio))
    return split_chunks(cache)

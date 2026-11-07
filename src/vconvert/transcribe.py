"""Stage 2: chunk WAVs -> timestamped transcript, via local faster-whisper.

Each chunk's result is cached as transcript/chunk-NNN.json, so a crash
mid-way costs at most one 10-minute chunk. The Whisper model is loaded
once and reused across chunks (~2-3 GB RAM for `medium`).
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from .cache import Cache
from .ingest import CHUNK_SECONDS


def _chunk_index(wav: Path) -> int:
    return int(wav.stem.split("-")[1])


def load_wav(wav: Path):
    """Read our own 16 kHz mono s16le WAV into float32 samples.

    Passing an array makes faster-whisper skip its PyAV decoder, whose
    API breaks across PyAV releases (av 19 dropped `metadata_errors`).
    """
    import wave

    import numpy as np

    with wave.open(str(wav), "rb") as w:
        if (w.getframerate(), w.getnchannels(), w.getsampwidth()) != (16000, 1, 2):
            raise ValueError(f"{wav.name}: expected 16 kHz mono 16-bit PCM")
        pcm = w.readframes(w.getnframes())
    return np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0


def transcribe_all(cache: Cache, chunk_wavs: list[Path], model_size: str = "medium",
                   language: str | None = None, on_progress=print) -> dict:
    """Transcribe every chunk (skipping cached ones); return merged transcript."""
    pending = [w for w in chunk_wavs
               if not (cache.transcript_dir / f"{w.stem}.json").exists()]

    if pending:
        from faster_whisper import WhisperModel  # lazy: heavy import
        on_progress(f"Loading Whisper model '{model_size}'...")
        # Threads per worker x workers should not exceed the performance
        # cores: measured on an M1 Max (8 P-cores), 4 workers x 2 threads
        # gives 4.0x realtime combined, 3 x 4 only 2.6x (they fight for cores).
        model = WhisperModel(model_size, device="auto", compute_type="int8",
                             cpu_threads=int(os.environ.get("WHISPER_THREADS", "2")))

        for wav in pending:
            idx = _chunk_index(wav)
            offset = idx * CHUNK_SECONDS
            on_progress(f"Transcribing chunk {idx + 1}/{len(chunk_wavs)}...")
            segments_gen, info = model.transcribe(
                load_wav(wav), language=language, vad_filter=True)
            segments, last_pct = [], 0
            for s in segments_gen:
                segments.append({"start": round(s.start + offset, 2),
                                 "end": round(s.end + offset, 2),
                                 "text": s.text.strip()})
                # report progress inside the chunk, at most every 5 percentage points
                pct = int(100 * min(s.end / max(info.duration, 1), 1.0))
                if pct - last_pct >= 5:
                    last_pct = pct
                    on_progress(f"Transcribing chunk {idx + 1}/{len(chunk_wavs)} {pct}%")
            result = {"language": info.language,
                      "language_probability": round(info.language_probability, 3),
                      "segments": segments}
            out = cache.transcript_dir / f"{wav.stem}.json"
            out.with_suffix(".tmp").write_text(
                json.dumps(result, ensure_ascii=False))
            out.with_suffix(".tmp").rename(out)
            if language is None:
                # Lock the detected language for consistency across chunks
                language = info.language
                cache.write_meta(language=language)

    # Merge all chunk transcripts in order
    merged_segments: list[dict] = []
    language_votes: dict[str, int] = {}
    for wav in chunk_wavs:
        data = json.loads((cache.transcript_dir / f"{wav.stem}.json").read_text())
        merged_segments.extend(data["segments"])
        language_votes[data["language"]] = language_votes.get(data["language"], 0) + 1

    transcript = {
        "language": max(language_votes, key=language_votes.get) if language_votes else "unknown",
        "segments": merged_segments,
    }
    cache.transcript_json.write_text(json.dumps(transcript, ensure_ascii=False))
    cache.write_meta(language=transcript["language"])
    return transcript


def fmt_ts(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def to_markdown(transcript: dict, title: str) -> str:
    """Human-readable transcript, one timestamped paragraph per ~30s block."""
    lines = [f"# Transcript — {title}", ""]
    block_start, block_texts = None, []
    for seg in transcript["segments"]:
        if block_start is None:
            block_start = seg["start"]
        block_texts.append(seg["text"])
        if seg["end"] - block_start >= 30:
            lines.append(f"**[{fmt_ts(block_start)}]** {' '.join(block_texts)}")
            lines.append("")
            block_start, block_texts = None, []
    if block_texts:
        lines.append(f"**[{fmt_ts(block_start)}]** {' '.join(block_texts)}")
    return "\n".join(lines)

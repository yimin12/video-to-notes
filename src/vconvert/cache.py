"""Content-addressed cache so a crashed run resumes instead of restarting.

Layout:  .cache/<key>/
             source.*          downloaded media (URL inputs only)
             audio.wav         16 kHz mono extracted audio
             chunks/chunk-NNN.wav
             transcript/chunk-NNN.json
             transcript.json   merged transcript
             meta.json         title, source, language, duration
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

CACHE_ROOT = Path(".cache")


def video_key(source: str) -> str:
    """Stable key for a local file (content-based) or a URL (string-based)."""
    if source.startswith(("http://", "https://")):
        return hashlib.sha256(source.encode()).hexdigest()[:16]

    path = Path(source)
    h = hashlib.sha256()
    size = path.stat().st_size
    h.update(str(size).encode())
    # Hash head + tail instead of the whole multi-GB file: fast and
    # collision-safe enough for a personal cache.
    with path.open("rb") as f:
        h.update(f.read(4 * 1024 * 1024))
        if size > 8 * 1024 * 1024:
            f.seek(-4 * 1024 * 1024, 2)
            h.update(f.read())
    return h.hexdigest()[:16]


class Cache:
    def __init__(self, source: str):
        self.key = video_key(source)
        self.dir = CACHE_ROOT / self.key
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / "chunks").mkdir(exist_ok=True)
        (self.dir / "transcript").mkdir(exist_ok=True)

    @property
    def audio(self) -> Path:
        return self.dir / "audio.wav"

    @property
    def chunks_dir(self) -> Path:
        return self.dir / "chunks"

    @property
    def transcript_dir(self) -> Path:
        return self.dir / "transcript"

    @property
    def transcript_json(self) -> Path:
        return self.dir / "transcript.json"

    def read_meta(self) -> dict:
        p = self.dir / "meta.json"
        return json.loads(p.read_text()) if p.exists() else {}

    def write_meta(self, **updates) -> dict:
        meta = self.read_meta()
        meta.update(updates)
        (self.dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2))
        return meta

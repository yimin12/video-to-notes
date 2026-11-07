"""RQ worker job: runs the pipeline for one video, reporting state to Postgres.

Executed inside worker containers (`rq worker videos`). Parallelism comes
from running N worker replicas - each replica processes one video at a
time with its own Whisper instance.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from .db import Video, init_db, session

DATA_DIR = Path(os.environ.get("VC_DATA_DIR", "/data"))
# Where notes/transcripts land; point it at another disk with VC_OUTPUT_DIR
OUTPUT_ROOT = Path(os.environ.get("VC_OUTPUT_DIR") or DATA_DIR / "output")

# Rough progress map: ingest 0-10, transcribe 10-80, summarize 80-98
_CHUNK_RE = re.compile(r"chunk (\d+)/(\d+)(?: (\d+)%)?")
_SPAN_RE = re.compile(r"span (\d+)/(\d+)")


def _progress_from(msg: str) -> int | None:
    # "chunk 3/5" is logged when chunk 3 *starts*, so 2 of 5 are finished
    if m := _CHUNK_RE.search(msg):
        within = int(m.group(3)) / 100 if m.group(3) else 0.0   # fraction of this chunk done
        return 10 + int(70 * ((int(m.group(1)) - 1) + within) / int(m.group(2)))
    if m := _SPAN_RE.search(msg):
        return 80 + int(15 * (int(m.group(1)) - 1) / int(m.group(2)))
    if "Scanning video" in msg or "Checking frames" in msg:
        return 82
    if "single pass" in msg or "Merging" in msg:
        return 88
    return None


def process_video(video_id: int) -> None:
    os.chdir(DATA_DIR)  # pipeline cache/output paths are cwd-relative
    init_db()

    # Imported here so the API container never loads whisper deps
    from ..cache import Cache
    from ..frames import copy_note_frames, extract_frames
    from ..ingest import prepare
    from ..transcribe import to_markdown, transcribe_all

    def update(**fields):
        with session() as s:
            v = s.get(Video, video_id)
            for k, val in fields.items():
                setattr(v, k, val)
            s.commit()

    def on_progress(msg: str):
        p = _progress_from(msg)
        update(stage=msg, **({"progress": p} if p is not None else {}))

    with session() as s:
        video = s.get(Video, video_id)
        source, title, folder = video.source, video.title, video.folder

    try:
        update(status="processing", stage="Extracting audio...", progress=2, error="")
        cache = Cache(source)
        chunks = prepare(source, cache)
        meta = cache.read_meta()
        if not folder:  # imported videos keep their file name as the title
            title = meta.get("title") or title
        update(title=title, duration_seconds=meta.get("duration_seconds", 0),
               stage="Audio ready", progress=10)

        if meta.get("transcript_source") == "subtitles" and cache.transcript_json.exists():
            # download_video already built the transcript from the author's subtitles
            import json
            transcript = json.loads(cache.transcript_json.read_text())
            md_file = cache.dir / "transcript.md"
            transcript_md = md_file.read_text() if md_file.exists() else to_markdown(transcript, title)
            on_progress("Transcript from subtitles")
        else:
            transcript = transcribe_all(
                cache, chunks,
                model_size=os.environ.get("WHISPER_MODEL", "medium"),
                on_progress=on_progress)
            transcript_md = to_markdown(transcript, title)
        update(language=transcript["language"], transcript_md=transcript_md,
               stage="Transcript complete", progress=80)

        frames = extract_frames(Path(meta["media"]), cache, on_progress=on_progress)
        # YouTube imports carry the video's chapters: whiteboard/screencast talks change
        # too gradually for the scene detector, so also keep a still per chapter
        source_json = Path(meta["media"]).with_suffix(".source.json")
        if source_json.exists():
            import json
            from ..frames import add_frames_at, chapter_sample_times
            src = json.loads(source_json.read_text())
            if src.get("chapters"):
                times = chapter_sample_times(src["chapters"], meta.get("duration_seconds", 0))
                frames = add_frames_at(Path(meta["media"]), cache, times)
                on_progress(f"Kept {len(frames)} frames incl. chapter stills")

        note_md = ""
        if os.environ.get("ANTHROPIC_API_KEY"):
            from ..summarize import build_note, select_visuals
            visuals = select_visuals(cache, frames, on_progress=on_progress)
            note_md = build_note(cache, transcript, visuals, on_progress=on_progress)
        else:
            update(stage="No ANTHROPIC_API_KEY - transcript only")

        # Persist files too, for the NotebookLM/Notion export step
        out_dir = OUTPUT_ROOT / output_dir(folder, title)
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "transcript.md").write_text(transcript_md)
        if note_md:
            (out_dir / "note.md").write_text(note_md)
            copy_note_frames(note_md, cache, out_dir)

        # Without an API key there is no new note: keep any existing one
        update(status="done", progress=100,
               stage="Done" if note_md else "Done - transcript only (no API key)",
               **({"note_md": note_md} if note_md else {}))
    except Exception as e:  # noqa: BLE001 - job boundary: record and surface
        update(status="failed", stage="Failed", error=str(e)[:4000])
        raise


def download_video(video_id: int) -> None:
    """`downloads` queue job: fetch a YouTube video into the input tree, build the
    transcript from the author's subtitles when there are any, then hand the row
    to the normal `videos` queue as if it were an imported file."""
    os.chdir(DATA_DIR)
    init_db()
    import json

    from redis import Redis
    from rq import Queue

    from .. import youtube
    from ..cache import Cache

    def update(**fields):
        with session() as s:
            v = s.get(Video, video_id)
            for k, val in fields.items():
                setattr(v, k, val)
            s.commit()

    with session() as s:
        video = s.get(Video, video_id)
        url, dest, title, folder = video.origin_url, Path(video.source), video.title, video.folder

    try:
        update(status="downloading", stage="Downloading 0%", progress=0, error="")
        src = youtube.download(url, dest, on_progress=lambda p: update(
            stage=f"Downloading {p}%", progress=min(9, p // 12)))
        update(stage="Downloaded", progress=9, duration_seconds=src.get("duration", 0) or 0)

        mode = os.environ.get("YT_TRANSCRIPT", "auto")      # auto | subs | whisper
        picked = youtube.pick_subtitle(src, prefer_manual=(mode != "subs")) if mode != "whisper" else None
        if picked:
            lang, fname = picked
            transcript = youtube.transcript_from_subtitles(dest.parent / fname, lang)
            if transcript["segments"]:
                cache = Cache(str(dest))
                cache.write_meta(title=title, source=str(dest.resolve()),
                                 transcript_source="subtitles", language=transcript["language"])
                cache.transcript_json.write_text(json.dumps(transcript, ensure_ascii=False))
                md = youtube.transcript_markdown(transcript, title, src.get("chapters"))
                (cache.dir / "transcript.md").write_text(md)
                update(language=transcript["language"], transcript_md=md,
                       stage=f"Transcript from subtitles ({lang})")

        update(status="queued", stage="Queued for processing", progress=10)
        Queue("videos", connection=Redis.from_url(os.environ.get("REDIS_URL", "redis://localhost:6379")),
              default_timeout=int(os.environ.get("JOB_TIMEOUT_SECONDS", 3 * 3600))
              ).enqueue("vconvert.server.tasks.process_video", video_id, job_id=f"video-{video_id}")
    except Exception as e:  # noqa: BLE001 - job boundary: record and surface
        update(status="failed", stage="Download failed", error=str(e)[:4000])
        raise


def output_dir(folder: str, title: str) -> Path:
    """<course>/<chapter>/<video>/ under OUTPUT_ROOT.

    Imported videos mirror the input tree with the original folder and file
    names; uploads and URLs (no folder) get a slugged title.
    """
    parts = [p for p in Path(folder).parts if p not in ("/", "..", ".")]
    if not parts:
        return Path(_slug(title))
    return Path(*parts, title.replace("/", "_").strip() or "untitled")


def _slug(name: str) -> str:
    return "".join(c if c.isalnum() or c in "-_ " else "_"
                   for c in name).strip().replace(" ", "-")[:80] or "untitled"

"""FastAPI backend: upload / enqueue videos, expose job state and notes."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import re
from urllib.parse import quote

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel
from redis import Redis
from rq import Queue

from .db import Video, init_db, session
from .. import youtube
from ..ingest import VIDEO_EXTS
from .tasks import OUTPUT_ROOT, output_dir

DATA_DIR = Path(os.environ.get("VC_DATA_DIR", "/data"))
INPUT_DIR = DATA_DIR / "input"
# Default folder for "Import folder"; output mirrors its sub-folders
IMPORT_ROOT = Path(os.environ["VC_INPUT_DIR"]) if os.environ.get("VC_INPUT_DIR") else None
JOB_TIMEOUT = int(os.environ.get("JOB_TIMEOUT_SECONDS", 3 * 3600))

app = FastAPI(title="vconvert", version="0.2.0")
_redis = Redis.from_url(os.environ.get("REDIS_URL", "redis://localhost:6379"))
queue = Queue("videos", connection=_redis, default_timeout=JOB_TIMEOUT)
# Downloads get their own queue (1-2 workers): network-bound and rate-limited by YouTube
download_queue = Queue("downloads", connection=_redis, default_timeout=JOB_TIMEOUT)


@app.on_event("startup")
def startup() -> None:
    init_db()
    INPUT_DIR.mkdir(parents=True, exist_ok=True)


def _enqueue(video_id: int) -> None:
    queue.enqueue("vconvert.server.tasks.process_video", video_id,
                  job_id=f"video-{video_id}")


@app.post("/api/videos", status_code=201)
async def create_video(file: UploadFile | None = File(None),
                       url: str | None = Form(None)):
    if not file and not url:
        raise HTTPException(400, "Provide a video file or a URL")

    if file:
        dest = INPUT_DIR / Path(file.filename).name
        with dest.open("wb") as out:
            shutil.copyfileobj(file.file, out, length=8 * 1024 * 1024)
        source, title = str(dest), dest.stem
    elif youtube.is_youtube(url.strip()):
        return import_youtube(YouTubeRequest(url=url.strip()))
    else:
        source, title = url.strip(), url.strip()

    with session() as s:
        video = Video(source=source, title=title)
        s.add(video)
        s.commit()
        vid = video.id
    _enqueue(vid)
    return {"id": vid}


class ImportRequest(BaseModel):
    path: str = ""   # empty = the configured VC_INPUT_DIR


@app.post("/api/import", status_code=201)
def import_folder(req: ImportRequest):
    """Queue every video under a folder on the server, at any depth.

    Files are read in place (no copy). Each video remembers its folder,
    e.g. "Course/Chapter 1", so the UI and the output mirror the tree.
    Folders are relative to VC_INPUT_DIR when the path is inside it,
    otherwise to the imported folder's parent.
    """
    if not req.path and not IMPORT_ROOT:
        raise HTTPException(400, "Give a folder path (VC_INPUT_DIR is not set)")
    root = Path(req.path).expanduser() if req.path else IMPORT_ROOT
    base = IMPORT_ROOT if IMPORT_ROOT and root.is_relative_to(IMPORT_ROOT) else root.parent
    if root.is_file() and root.suffix.lower() in VIDEO_EXTS:       # a single video
        files = [root]
    elif root.is_dir():
        files = sorted(
            (p for p in root.rglob("*")
             if p.suffix.lower() in VIDEO_EXTS and not p.name.startswith(".") and p.is_file()),
            key=lambda p: _natural(str(p)))
    else:
        raise HTTPException(400, f"Not a video file or folder on the server: {root}")
    if not files:
        raise HTTPException(400, f"No video files under {root}")

    queued, skipped = [], 0
    with session() as s:
        known = {src for (src,) in s.query(Video.source)}
        for f in files:
            if str(f) in known:
                skipped += 1
                continue
            video = Video(source=str(f), title=f.stem,
                          folder=str(f.parent.relative_to(base)).lstrip("."))
            s.add(video)
            s.flush()
            queued.append(video.id)
        s.commit()
    for vid in queued:
        _enqueue(vid)
    return {"queued": len(queued), "skipped_existing": skipped}


def _natural(text: str) -> list:
    """Sort key so "1.10" comes after "1.9"."""
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", text)]


# --------------------------------------------------------------------------- YouTube
def _youtube_root() -> Path:
    return IMPORT_ROOT or INPUT_DIR


@app.get("/api/youtube/preview")
def preview_youtube(url: str):
    """What a URL would import: title, count, duration, estimate, what already exists."""
    try:
        info = youtube.resolve(url)
    except (ValueError, RuntimeError) as e:
        raise HTTPException(400, str(e))
    plan = youtube.plan_entries(info, _youtube_root())
    with session() as s:
        known = {u for (u,) in s.query(Video.origin_url).filter(Video.origin_url != "")}
    entries = [{"title": p["title"], "duration": p["duration"],
                "exists": p["exists"] or p["url"] in known} for p in plan]
    return {"kind": info["kind"], "title": info["title"], "channel": info["channel"],
            "count": len(entries), "total_minutes": round(info["total_duration"] / 60, 1),
            "has_manual_subs": info.get("has_manual_subs"), "chapters": len(info.get("chapters") or []),
            "estimated_minutes": youtube.estimate_minutes(info["total_duration"], info.get("has_manual_subs")),
            "folder": plan[0]["folder"] if plan else "", "entries": entries}


class YouTubeRequest(BaseModel):
    url: str
    folder: str = ""        # default: YouTube/<playlist or channel>
    max_height: int = 720


@app.post("/api/youtube", status_code=201)
def import_youtube(req: YouTubeRequest):
    """Queue a video or a whole playlist: each becomes a file under the input
    tree (see docs/youtube-import-design.md) and then flows like an imported folder."""
    try:
        info = youtube.resolve(req.url)
    except (ValueError, RuntimeError) as e:
        raise HTTPException(400, str(e))
    plan = youtube.plan_entries(info, _youtube_root(), req.folder or None)
    if not plan:
        raise HTTPException(400, "这个链接里没有视频")

    queued, skipped = [], 0
    with session() as s:
        known = {u for (u,) in s.query(Video.origin_url).filter(Video.origin_url != "")}
        known_src = {src for (src,) in s.query(Video.source)}
        for p in plan:
            if p["url"] in known or str(p["dest"]) in known_src:
                skipped += 1
                continue
            video = Video(source=str(p["dest"]), title=p["title"], folder=p["folder"],
                          origin_url=p["url"], status="downloading", stage="Waiting to download",
                          duration_seconds=p["duration"] or 0)
            s.add(video)
            s.flush()
            queued.append(video.id)
        s.commit()
    for vid in queued:
        download_queue.enqueue("vconvert.server.tasks.download_video", vid, job_id=f"download-{vid}")
    return {"queued": len(queued), "skipped_existing": skipped, "ids": queued,
            "folder": plan[0]["folder"], "input": str(_youtube_root() / plan[0]["folder"]),
            "title": info["title"], "kind": info["kind"],
            "estimated_minutes": youtube.estimate_minutes(info["total_duration"], info.get("has_manual_subs"))}


@app.get("/api/videos")
def list_videos():
    with session() as s:
        rows = s.query(Video).all()
        rows.sort(key=lambda v: _natural(f"{v.folder}/{v.title}"))
        return [v.to_dict() for v in rows]


@app.get("/api/videos/{video_id}")
def get_video(video_id: int):
    with session() as s:
        v = s.get(Video, video_id)
        if not v:
            raise HTTPException(404, "Not found")
        return v.to_dict(full=True)


@app.get("/api/videos/{video_id}/frames/{name}")
def get_frame(video_id: int, name: str):
    if not re.fullmatch(r"f-\d{4}\.jpg", name):
        raise HTTPException(404, "Not found")
    with session() as s:
        v = s.get(Video, video_id)
        if not v:
            raise HTTPException(404, "Not found")
        path = OUTPUT_ROOT / output_dir(v.folder, v.title) / "frames" / name
    if not path.exists():
        raise HTTPException(404, "Not found")
    return FileResponse(path, media_type="image/jpeg")


COURSE_DIR = OUTPUT_ROOT / "NotebookLM"


def _course_files() -> dict[str, Path]:
    """Hand-condensed per-course files (one markdown file per course)."""
    return {f.stem: f for f in sorted(COURSE_DIR.glob("*.md"))} if COURSE_DIR.is_dir() else {}


def _demote(md: str, video_id: int) -> str:
    """Note markdown -> lecture body inside a book: headings pushed down two levels."""
    out = []
    for line in md.replace("](frames/", f"](/api/videos/{video_id}/frames/").splitlines():
        if line.startswith("> **课程"):
            continue
        m = re.match(r"(#{1,5}) (.*)", line)
        if m:
            lvl, txt = len(m.group(1)), m.group(2)
            out.append(f"**{txt}**" if lvl == 1 else "#" * min(lvl + 2, 6) + " " + txt)
        else:
            out.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def _books_from_db() -> dict[str, dict[str, list[Video]]]:
    """course (top folder) -> chapter -> videos, for everything imported from a folder."""
    books: dict[str, dict[str, list[Video]]] = {}
    with session() as s:
        for v in sorted(s.query(Video).filter(Video.folder != "").all(),
                        key=lambda v: _natural(f"{v.folder}/{v.title}")):
            course, *rest = v.folder.split("/")
            books.setdefault(course, {}).setdefault(" / ".join(rest) or "其他", []).append(v)
            s.expunge(v)
    return books


def _book_markdown(course: str, chapters: dict[str, list[Video]]) -> str:
    count = sum(len(v) for v in chapters.values())
    lines = [f"# {course}", "", f"共 {count} 讲。", ""]
    for chapter, videos in chapters.items():
        lines += [f"## {chapter}", ""]
        for v in videos:
            body = _demote(v.note_md, v.id) if v.note_md else "*还没有笔记，只有逐字稿。*"
            lines += [f"### {re.sub(r'^[0-9]+_', '', v.title)}", "", body, ""]
    return "\n".join(lines).strip() + "\n"


@app.get("/api/courses")
def list_courses():
    """The shelf: every course folder that was imported, plus hand-made course files."""
    books = _books_from_db()
    files = _course_files()
    shelf = []
    for name in dict.fromkeys([*books, *files]):
        chapters = books.get(name, {})
        videos = [v for vs in chapters.values() for v in vs]
        shelf.append({
            "name": name,
            "lectures": len(videos),
            "chapters": len(chapters),
            "with_notes": sum(1 for v in videos if v.note_md),
            "transcribed": sum(1 for v in videos if v.status == "done"),
            "active": sum(1 for v in videos if v.status in ("queued", "processing")),
            "condensed": name in files,
            "cover": _cover_file(name) is not None,
            "bytes": files[name].stat().st_size if name in files else 0,
        })
    return shelf


def _cover_file(name: str) -> Path | None:
    """Optional hand-made cover: <output>/NotebookLM/covers/<course>.(jpg|jpeg|png|webp)."""
    for ext in ("jpg", "jpeg", "png", "webp"):
        f = COURSE_DIR / "covers" / f"{name}.{ext}"
        if f.is_file():
            return f
    return None


@app.get("/api/courses/{name}/cover")
def get_cover(name: str):
    if name not in {c["name"] for c in list_courses()}:  # only known course names
        raise HTTPException(404, "Not found")
    f = _cover_file(name)
    if not f:
        raise HTTPException(404, "No custom cover")
    return FileResponse(f, headers={"Cache-Control": "no-cache"})


@app.get("/api/courses/{name}")
def get_course(name: str, download: bool = False):
    f = _course_files().get(name)  # only names found on disk: no path traversal
    if f:
        if download:
            return FileResponse(f, media_type="text/markdown", filename=f.name)
        return FileResponse(f, media_type="text/markdown; charset=utf-8",
                            headers={"Cache-Control": "no-cache"})  # files are regenerated
    chapters = _books_from_db().get(name)
    if not chapters:
        raise HTTPException(404, "Not found")
    md = _book_markdown(name, chapters)
    headers = {"Cache-Control": "no-cache"}
    if download:
        headers["Content-Disposition"] = "attachment; filename*=utf-8''" + quote(name + ".md")
    return Response(md, media_type="text/markdown; charset=utf-8", headers=headers)


@app.post("/api/videos/{video_id}/retry")
def retry_video(video_id: int):
    with session() as s:
        v = s.get(Video, video_id)
        if not v:
            raise HTTPException(404, "Not found")
        needs_download = bool(v.origin_url) and not Path(v.source).exists()
        v.status, v.error, v.stage, v.progress = ("downloading" if needs_download else "queued"), "", "Requeued", 0
        s.commit()
    if needs_download:
        download_queue.enqueue("vconvert.server.tasks.download_video", video_id, job_id=f"download-{video_id}")
    else:
        _enqueue(video_id)  # disk cache makes the retry resume, not restart
    return {"id": video_id, "status": "downloading" if needs_download else "queued"}


@app.delete("/api/videos/{video_id}", status_code=204)
def delete_video(video_id: int):
    with session() as s:
        v = s.get(Video, video_id)
        if v:
            s.delete(v)
            s.commit()


@app.get("/api/health")
def health():
    return {"ok": True, "queued": queue.count, "downloads_queued": download_queue.count,
            "input_dir": str(IMPORT_ROOT or ""), "output_dir": str(OUTPUT_ROOT)}

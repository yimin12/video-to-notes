"""YouTube import: resolve a video/playlist URL, download it into the input tree,
and turn the author's subtitles into a transcript when they exist.

Design (docs/youtube-import-design.md): a YouTube video becomes an ordinary
local file under  <input>/YouTube/<playlist or channel>/<NN_title>.mp4  and then
flows through the same pipeline as an imported folder.  A `source.json` next to
the file keeps the provenance (URL, id, chapters, subtitle files).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from urllib.parse import parse_qs, urlparse

YT_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be", "music.youtube.com"}
SUB_LANGS = "zh-Hans,zh-CN,zh,zh-Hant,zh-TW,en,en-US,en-GB"   # preference order
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


# --------------------------------------------------------------------------- URL
def is_youtube(url: str) -> bool:
    try:
        return urlparse(url).netloc.lower() in YT_HOSTS
    except ValueError:
        return False


def canonical(url: str) -> str:
    """Any YouTube URL form -> https://www.youtube.com/watch?v=<id> or .../playlist?list=<id>.

    Drops timestamps, tracking params and the playlist context of a single video.
    A playlist URL (no video id) keeps only its list id.
    """
    u = urlparse(url.strip())
    if u.netloc.lower() not in YT_HOSTS:
        raise ValueError(f"not a YouTube URL: {url}")
    q = parse_qs(u.query)
    vid = None
    if u.netloc.lower() == "youtu.be":
        vid = u.path.strip("/").split("/")[0]
    elif u.path == "/watch":
        vid = (q.get("v") or [None])[0]
    elif u.path.startswith(("/shorts/", "/live/", "/embed/", "/v/")):
        vid = u.path.split("/")[2]
    if vid and _ID_RE.match(vid):
        return f"https://www.youtube.com/watch?v={vid}"
    lst = (q.get("list") or [None])[0]
    if lst:
        return f"https://www.youtube.com/playlist?list={lst}"
    raise ValueError(f"cannot find a video or playlist id in: {url}")


# --------------------------------------------------------------------------- yt-dlp
def _cookie_args() -> list[str]:
    if os.environ.get("YTDLP_COOKIES_FILE"):
        return ["--cookies", os.environ["YTDLP_COOKIES_FILE"]]
    if os.environ.get("YTDLP_COOKIES_FROM_BROWSER"):
        return ["--cookies-from-browser", os.environ["YTDLP_COOKIES_FROM_BROWSER"]]
    return []


def _ytdlp(args: list[str], timeout: int = 120) -> str:
    cmd = ["yt-dlp", "--no-update", "--no-warnings", *_cookie_args(), *args]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(classify_error(proc.stderr))
    return proc.stdout


def classify_error(stderr: str) -> str:
    """Turn yt-dlp's stderr into one line the UI can act on."""
    s = stderr.lower()
    tail = stderr.strip().splitlines()[-1] if stderr.strip() else "yt-dlp failed"
    if "sign in to confirm" in s or "not a bot" in s or "login required" in s:
        return ("YouTube 要求登录/人机验证：设置 YTDLP_COOKIES_FROM_BROWSER=chrome "
                "或 YTDLP_COOKIES_FILE=cookies.txt 后重试。" + f" ({tail})")
    if "private video" in s or "video unavailable" in s or "has been removed" in s:
        return f"视频不可用（私有或已删除）：{tail}"
    if "not available in your country" in s or "geo" in s and "restricted" in s:
        return f"地区限制：{tail}"
    if "is live" in s or "live event" in s:
        return f"直播不支持：{tail}"
    if "no space left" in s:
        return f"磁盘空间不足：{tail}"
    return tail


def resolve(url: str) -> dict:
    """Metadata without downloading. Returns

    {kind: "video"|"playlist", id, url, title, channel, entries: [
        {id, url, title, duration, index}], total_duration, has_manual_subs, chapters}
    For a playlist `entries` comes from --flat-playlist (no per-video subtitle info).
    """
    url = canonical(url)
    raw = _ytdlp(["--dump-single-json", "--flat-playlist", "--skip-download", url])
    d = json.loads(raw)
    if d.get("_type") == "playlist":
        entries = [{"id": e["id"], "url": f"https://www.youtube.com/watch?v={e['id']}",
                    "title": e.get("title") or e["id"], "duration": e.get("duration") or 0,
                    "index": i}
                   for i, e in enumerate(d.get("entries") or [], start=1) if e]
        return {"kind": "playlist", "id": d.get("id"), "url": url, "title": d.get("title") or d.get("id"),
                "channel": d.get("channel") or d.get("uploader") or "", "entries": entries,
                "total_duration": sum(e["duration"] for e in entries), "has_manual_subs": None,
                "chapters": []}
    if d.get("is_live") or d.get("live_status") in ("is_live", "is_upcoming"):
        raise RuntimeError("直播不支持：等视频结束生成回放后再导入。")
    subs = d.get("subtitles") or {}
    return {"kind": "video", "id": d["id"], "url": url, "title": d.get("title") or d["id"],
            "channel": d.get("channel") or d.get("uploader") or "", "upload_date": d.get("upload_date", ""),
            "entries": [{"id": d["id"], "url": url, "title": d.get("title") or d["id"],
                         "duration": d.get("duration") or 0, "index": 0}],
            "total_duration": d.get("duration") or 0,
            "has_manual_subs": bool(subs), "manual_sub_langs": sorted(subs),
            "chapters": [{"title": c.get("title", ""), "start": float(c.get("start_time", 0))}
                         for c in (d.get("chapters") or [])]}


# --------------------------------------------------------------------------- planning
def safe_name(title: str, limit: int = 80) -> str:
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", title).strip(" ._")
    name = re.sub(r"\s+", " ", name)
    return name[:limit].rstrip(" ._") or "untitled"


def plan_entries(info: dict, input_root: Path, folder: str | None = None) -> list[dict]:
    """Where each video goes: [{url, id, index, title, folder, dest, exists}]."""
    if folder:
        sub = folder.strip("/")
    elif info["kind"] == "playlist":
        sub = f"YouTube/{safe_name(info['title'], 60)}"
    else:
        sub = f"YouTube/{safe_name(info['channel'] or 'videos', 60)}"
    out = []
    for e in info["entries"]:
        if info["kind"] == "playlist":
            prefix = f"{e['index']:02d}_"
        else:
            prefix = f"{info.get('upload_date', '')}_" if info.get("upload_date") else ""
        stem = f"{prefix}{safe_name(e['title'])}"
        dest = input_root / sub / f"{stem}.mp4"
        out.append({"url": e["url"], "id": e["id"], "index": e["index"], "title": stem,
                    "folder": sub, "dest": dest, "duration": e["duration"], "exists": dest.exists()})
    return out


def estimate_minutes(total_seconds: float, has_manual_subs: bool | None) -> float:
    """Wall-clock estimate: download ~1 min per 30 min of video; Whisper ≈ minutes ÷ 3.5."""
    mins = total_seconds / 60
    dl = mins / 30
    return round(dl + (0.2 if has_manual_subs else mins / 3.5), 1)


# --------------------------------------------------------------------------- download
_PROGRESS_RE = re.compile(r"\[download\]\s+([\d.]+)%")


def download(url: str, dest: Path, max_height: int = 720, on_progress=None) -> dict:
    """Fetch one video to `dest` (.mp4) plus subtitles and info json; write source.json.

    Returns the source.json dict. Idempotent: an existing dest is not re-downloaded.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    stem = dest.with_suffix("")
    if not dest.exists():
        cmd = ["yt-dlp", "--no-update", "--no-warnings", "--newline", "--no-playlist",
               *_cookie_args(),
               "-f", f"bv*[height<={max_height}][ext=mp4]+ba[ext=m4a]/b[height<={max_height}][ext=mp4]"
                     f"/bv*[height<={max_height}]+ba/b[height<={max_height}]/b",
               "--merge-output-format", "mp4",
               "--write-subs", "--sub-langs", SUB_LANGS, "--sub-format", "vtt/best",
               "--write-info-json",
               "--sleep-interval", "1", "--max-sleep-interval", "4", "--retries", "10",
               "-o", f"{stem}.%(ext)s", url]
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        last = -1
        for line in proc.stdout:
            m = _PROGRESS_RE.search(line)
            if m and on_progress:
                pct = int(float(m.group(1)))
                if pct != last and (pct - last >= 5 or pct == 100):
                    last = pct
                    on_progress(pct)
        proc.wait()
        if proc.returncode != 0:
            raise RuntimeError(classify_error(proc.stderr.read()))
        if not dest.exists():
            # yt-dlp may have produced a different container; remux to mp4
            others = [p for p in dest.parent.glob(f"{dest.stem}.*")
                      if p.suffix in (".mkv", ".webm", ".mov") and p.is_file()]
            if others:
                subprocess.run(["ffmpeg", "-y", "-i", str(others[0]), "-c", "copy", str(dest)],
                               check=True, capture_output=True)
                others[0].unlink()
        if not dest.exists():
            raise RuntimeError("下载结束但没有生成视频文件")
        _fetch_original_auto_subs(url, stem)
    return write_source_json(url, dest)


def _fetch_original_auto_subs(url: str, stem: Path) -> None:
    """Best effort: the untranslated ASR track (`<lang>-orig`). Auto-translated tracks
    (zh-Hans from English etc.) are skipped — they are worse and YouTube rate-limits them (429)."""
    cmd = ["yt-dlp", "--no-update", "--no-warnings", "--no-playlist", *_cookie_args(),
           "--skip-download", "--write-auto-subs", "--sub-langs", ".*-orig", "--sub-format", "vtt/best",
           "--sleep-subtitles", "2", "-o", f"{stem}.%(ext)s", url]
    subprocess.run(cmd, capture_output=True, text=True, timeout=300)


def write_source_json(url: str, dest: Path) -> dict:
    info_path = dest.with_suffix(".info.json")
    info = json.loads(info_path.read_text()) if info_path.exists() else {}
    subs = {}
    for p in sorted(dest.parent.glob(f"{dest.stem}.*.vtt")):
        lang = p.name[len(dest.stem) + 1:-4]
        subs[lang] = p.name
    manual = set((info.get("subtitles") or {}).keys())
    src = {"url": url, "id": info.get("id", ""), "title": info.get("title", dest.stem),
           "channel": info.get("channel") or info.get("uploader", ""),
           "upload_date": info.get("upload_date", ""), "duration": info.get("duration", 0),
           "chapters": [{"title": c.get("title", ""), "start": float(c.get("start_time", 0))}
                        for c in (info.get("chapters") or [])],
           "subtitles": subs,
           "manual_sub_langs": [lang for lang in subs if lang in manual],
           "language": info.get("language") or "",
           "video": dest.name}
    dest.with_suffix(".source.json").write_text(json.dumps(src, ensure_ascii=False, indent=2))
    if info_path.exists():
        info_path.unlink()   # 200+ KB of format tables; source.json keeps what matters
    return src


# --------------------------------------------------------------------------- subtitles -> transcript
_TS_RE = re.compile(r"(\d+):(\d\d):(\d\d)\.(\d{3})|(\d\d):(\d\d)\.(\d{3})")


def _ts(s: str) -> float:
    m = _TS_RE.match(s.strip())
    if not m:
        return 0.0
    if m.group(1) is not None:
        return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3)) + int(m.group(4)) / 1000
    return int(m.group(5)) * 60 + int(m.group(6)) + int(m.group(7)) / 1000


def vtt_to_segments(vtt_text: str) -> list[dict]:
    """WebVTT -> [{start, end, text}] with YouTube's rolling duplicates removed."""
    segs: list[dict] = []
    cur: tuple[float, float] | None = None
    buf: list[str] = []

    def flush():
        if cur is None:
            return
        text = " ".join(buf).strip()
        text = re.sub(r"<[^>]+>", "", text)           # <c> word timing tags
        text = re.sub(r"\s+", " ", text).strip()
        if text and not (segs and segs[-1]["text"] == text):
            segs.append({"start": round(cur[0], 2), "end": round(cur[1], 2), "text": text})

    for line in vtt_text.splitlines():
        if "-->" in line:
            flush()
            a, b = line.split("-->")[:2]
            cur, buf = (_ts(a), _ts(b.split()[0])), []
        elif cur is not None and line.strip() and not line.startswith(("WEBVTT", "Kind:", "Language:", "NOTE")):
            if not line.strip().isdigit():
                buf.append(line)
    flush()
    return segs


def pick_subtitle(src: dict, prefer_manual: bool = True) -> tuple[str, str] | None:
    """(lang, filename) of the best subtitle: manual first, in SUB_LANGS order."""
    subs = src.get("subtitles") or {}
    manual = set(src.get("manual_sub_langs") or [])
    order = SUB_LANGS.split(",")

    orig = (src.get("language") or "").split("-")[0]

    def rank(lang: str) -> tuple:
        base = lang.split("-")[0]
        # auto captions other than the video's own language are machine translations
        if lang not in manual and orig and base != orig:
            return (2, 0)
        pos = next((i for i, o in enumerate(order) if lang == o), None)
        pos = pos if pos is not None else next((i for i, o in enumerate(order) if base == o.split("-")[0]), 99)
        return (0 if lang in manual else 1, pos)

    cands = [lang for lang in subs if (lang in manual or not prefer_manual)]
    if not cands:
        return None
    best = sorted(cands, key=rank)[0]
    return best, subs[best]


def transcript_from_subtitles(vtt_path: Path, lang: str) -> dict:
    segs = vtt_to_segments(vtt_path.read_text(encoding="utf-8", errors="replace"))
    return {"language": lang.split("-")[0], "segments": segs, "source": "subtitles", "sub_lang": lang}


def transcript_markdown(transcript: dict, title: str, chapters: list[dict] | None = None) -> str:
    """Like transcribe.to_markdown, with the video's chapters as `## ` headings."""
    from .transcribe import fmt_ts

    chapters = sorted(chapters or [], key=lambda c: c["start"])
    lines = [f"# Transcript — {title}", ""]
    if transcript.get("source") == "subtitles":
        lines += [f"_来源：YouTube 作者字幕（{transcript.get('sub_lang', '')}）_", ""]
    ci = 0
    block_start, block_texts, last_end = None, [], 0.0

    def emit():
        nonlocal block_start, block_texts
        if block_texts:
            lines.append(f"**[{fmt_ts(block_start)}]** {' '.join(block_texts)}")
            lines.append("")
        block_start, block_texts = None, []

    for seg in transcript["segments"]:
        while ci < len(chapters) and seg["start"] >= chapters[ci]["start"]:
            emit()
            lines += [f"## {chapters[ci]['title']}", ""]
            ci += 1
        if block_texts and seg["start"] - last_end > 15:   # a silence/cut starts a new paragraph
            emit()
        if block_start is None:
            block_start = seg["start"]
        block_texts.append(seg["text"])
        last_end = seg["end"]
        if seg["end"] - block_start >= 30:
            emit()
    emit()
    return "\n".join(lines).rstrip() + "\n"

# vedio-converter

Turn videos (uploads or YouTube URLs) into structured knowledge notes —
like NotebookLM, but local-first — then push them to NotebookLM and Notion.
Full stack, fully dockerized.

## Stack

| Service | Image | Role |
|---|---|---|
| `frontend` | nginx + React (Vite) | upload UI, live progress, note viewer — http://localhost:8080 |
| `api` | FastAPI | upload/enqueue videos, job state, notes |
| `worker` ×3 | Python + ffmpeg + faster-whisper | the pipeline; 3 replicas = 3 videos in parallel |
| `redis` | redis:7 | job queue (RQ) |
| `db` | postgres:16 | persistence: jobs, transcripts, notes |

Pipeline per video: `ffmpeg → 16 kHz WAV → 10-min chunks → faster-whisper
(local) → Claude API → note.md`. Notes are theory highlights grouped by
topic (no timestamps). The pipeline also saves a still frame each time the
picture changes; Claude picks the frames showing a formula, chart or table,
and the note embeds the screenshot plus the formula in LaTeX (`$$ … $$`). Every stage checkpoints under
`data/.cache/<content-hash>/`, so a crashed/retried job resumes instead of
restarting. Notes are stored in Postgres **and** written to
`data/output/<title>/` on the host for the NotebookLM/Notion export step.

## Quick start

```bash
cp .env.example .env        # add ANTHROPIC_API_KEY (optional: transcript-only without it)
docker compose up --build   # first build downloads the whisper model on first job
open http://localhost:8080
```

> Give Docker Desktop ≥ 16 GB memory for 3 parallel `medium` workers
> (each worker peaks ~3–4 GB). Or set `WHISPER_MODEL=small` in `.env`.

Scale parallelism: `docker compose up --scale worker=2` (default 3).

## CI/CD (dockerized)

`.github/workflows/ci.yml`:

1. **test** — builds the backend image's `test` target and runs pytest *inside* the container
2. **build** — builds production backend + frontend images (BuildKit, GHA cache)
3. **push** — on `main`, publishes both to GHCR (`ghcr.io/<repo>/backend|frontend`)

Deploy anywhere by pointing compose at the GHCR images.

## Local CLI (no Docker)

The original CLI still works for ad-hoc use:

```bash
uv sync && uv run vconvert run            # processes everything in input/
uv run vconvert run URL --skip-summary -j 3
```

## YouTube import

Paste a video or playlist URL in the web UI, `POST /api/youtube {"url": …}`, or run
`/convert-vedio <url>` in Claude Code. The video is downloaded (≤720p, yt-dlp) into
`<input>/YouTube/<playlist or channel>/<NN_title>.mp4` with a `source.json` (URL, id,
chapters, subtitles) and then flows exactly like an imported folder, so it shows up as a
book and `tools/mkbook.py` can typeset it. When the author uploaded subtitles they become
the transcript (chapters as headings) and Whisper is skipped; chaptered whiteboard talks
also get a still per chapter. `GET /api/youtube/preview?url=…` shows title, count and the
time estimate first. Sign-in walls: set `YTDLP_COOKIES_FROM_BROWSER=chrome` or
`YTDLP_COOKIES_FILE=cookies.txt`. Keep yt-dlp current (`brew upgrade yt-dlp`): an old
build fails mid-download with HTTP 403. Design notes: `docs/youtube-import-design.md`.

## Bookshelf (web UI → 书架)

The home page is a shelf of books with generated covers. **Every top-level folder you
import becomes one book**; opening a book shows its notes as a collapsible tree
(course → chapter → lecture), with in-book search and a `.md` download.

- A book's text is built automatically from the imported videos' notes, with their
  screenshots. If a hand-condensed file `<output>/NotebookLM/<course>.md` exists it is
  used instead (that is how the three 示例课程 books are shown).
- Custom cover: put an image at `<output>/NotebookLM/covers/<course>.jpg` (or `.png`,
  `.webp`); otherwise a cover is generated from the title, each book getting its own colour.
- Chapters and lectures keep the input folder's names and natural order (1, 2, … 10).

## Apple Books

`.venv/bin/python tools/apple_books.py [--import]` turns the typeset books into
`books/AppleBooks/<title>.pdf`: oversized screenshots are shrunk for smooth paging, the
title and author are set so Books shows a real name, and the outline is the table of
contents. `--import` adds them to Apple Books. New books go in its `BOOKS` list. The three
示例课程 courses ship as one book: `tools/mkbook.py` builds each course and then merges them
(`--merge` re-merges only). All builders share `tools/booklib.py`.

## Export to NotebookLM / Notion

From a Claude Code session in this repo: ask Claude to export
`data/output/<title>/` — it pushes the note + transcript to NotebookLM
(`add_source`) and creates a structured Notion page via MCP connectors.

## Video agent and course cheatsheets

Ask `video-converter` to turn a Xiaohongshu, YouTube, Bilibili URL or local video into
Chinese notes and a cheatsheet. Codex and Claude Code agent configurations share
[one workflow](docs/agents/video-converter.md); platform access depends on the live URL and login state.

Use `$course-cheatsheet` in Codex, or `/convert-vedio` in Claude Code (its cheatsheet step, see
the skill's CHEATSHEET.md) with existing
notes: compact highlights, practical examples, and one-line guidance on when to use each method.
Example: `让 video-converter 处理这个视频链接，生成带例子和简短适用场景总结的速查表。`

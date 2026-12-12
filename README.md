# vedio-converter

Convert videos into transcripts and searchable Markdown study notes with selected video frames through a browser interface or a local Python CLI.

![Architecture showing job orchestration and the video-to-notes pipeline](docs/images/architecture.svg)

## What it does

- Accepts browser uploads and imports local folders, YouTube videos and YouTube playlists.
- Transcribes audio locally with faster-whisper or reuses available subtitles on the web import path.
- Optionally uses Claude to organize the transcript by topic and select frames that show formulas, charts and tables.
- Groups imported course notes into a searchable bookshelf with Markdown downloads.

## Architecture

```mermaid
flowchart LR
    UI["React browser UI"] --> API["FastAPI"]
    API --> Queue["Redis / RQ"]
    API --> DB["PostgreSQL"]
    Queue --> Worker["RQ worker"]
    Worker --> Media["ffmpeg and subtitle import"]
    Media --> Transcript["Transcript"]
    Transcript --> Model["Optional Claude summarization"]
    Media --> Model
    Model --> Output["Markdown and selected frames"]
    Worker --> DB
    Worker --> Cache["Shared disk cache"]
```

The [API](src/vconvert/server/api.py) queues jobs and serves progress and notes. The [worker](src/vconvert/server/tasks.py) processes media, records state in PostgreSQL and writes Markdown artifacts to a shared volume.

## Engineering highlights

- **Recoverable stages.** Audio chunks, chunk transcripts, extracted visuals and summary spans are cached on disk. Retrying a job can reuse completed work.
- **Subtitle reuse.** Web imports can build a transcript from usable subtitles and skip Whisper. The subtitle parser also supports chapter headings in the transcript.
- **Long-video summarization.** The [summarizer](src/vconvert/summarize.py) summarizes long transcripts in spans and caches the intermediate notes before merging them, so a retry can reuse completed model calls.
- **Separate worker processes.** RQ workers handle media processing outside the API process while the UI polls for progress. Compose exposes worker count as a deployment choice.

## Tech stack

Python 3.10+, Typer, ffmpeg, faster-whisper, yt-dlp, Anthropic SDK, FastAPI, SQLAlchemy, PostgreSQL, Redis/RQ, React, Vite, nginx and Docker Compose.

## Getting started

### Local transcript-only CLI

Install Python 3.10 or newer, uv and FFmpeg with both `ffmpeg` and `ffprobe` available. Use a local video file you can process. The first transcription needs network access if the selected Whisper model is missing from the local cache.

```sh
uv sync --locked
uv run vconvert run input/demo.mp4 --skip-summary --model tiny --jobs 1
```

The CLI writes transcripts under `output/`. URL ingestion also needs yt-dlp. For Claude-generated notes, supply `ANTHROPIC_API_KEY` and omit `--skip-summary`.

### Browser interface

Install Docker with Compose and start a single worker for local development.

```sh
cp .env.example .env
docker compose up --build --scale worker=1
```

Open port `8080` on your local machine. The [Compose configuration](docker-compose.yml) supplies Redis and PostgreSQL and mounts `data/` for shared storage. Set `ANTHROPIC_API_KEY` in `.env` to generate notes. With the key unset, the worker produces a transcript. Both the CLI and the Compose stack can run on a local machine without the original homelab.

## Tests

```sh
uv sync --locked --all-extras
uv run pytest tests
```

23 tests cover the pipeline components and the YouTube helpers; they run offline in under a second.

## Status and limitations

Transcription speed and memory depend on the selected Whisper model and worker count. YouTube imports depend on yt-dlp and available media. Whisper is used when the subtitle import cannot produce a transcript. Claude summarization sends transcript text and sampled frames to the configured external API. Review generated notes against the source when accuracy matters.

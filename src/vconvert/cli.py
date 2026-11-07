"""vconvert CLI.

    vconvert run                 # process every video in input/
    vconvert run path/to/x.mp4   # process one file
    vconvert run https://...     # process a YouTube/URL source
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import typer

from .cache import Cache
from .ingest import VIDEO_EXTS, is_url, prepare
from .transcribe import to_markdown, transcribe_all

app = typer.Typer(add_completion=False, no_args_is_help=True)

INPUT_DIR = Path("input")
OUTPUT_DIR = Path("output")


def _slug(name: str) -> str:
    return "".join(c if c.isalnum() or c in "-_ " else "_" for c in name).strip().replace(" ", "-")[:80]


def _discover() -> list[str]:
    if not INPUT_DIR.exists():
        raise typer.BadParameter(f"No '{INPUT_DIR}/' folder here - create it and drop videos in.")
    files = sorted(p for p in INPUT_DIR.iterdir()
                   if p.suffix.lower() in VIDEO_EXTS and not p.name.startswith("."))
    if not files:
        raise typer.BadParameter(f"No video/audio files found in {INPUT_DIR}/")
    return [str(p) for p in files]


def _process(source: str, whisper_model: str, lang: str | None,
             skip_summary: bool, force: bool) -> Path:
    tag = Path(source).stem[:24] if not is_url(source) else source[-24:]
    log = lambda m: typer.echo(f"[{tag}] {m}")  # noqa: E731 - parallel-safe prefix

    cache = Cache(source)
    if force and cache.dir.exists():
        shutil.rmtree(cache.dir)
        cache = Cache(source)

    typer.secho(f"=== {source}", fg="cyan", bold=True)
    log(f"cache: {cache.dir}")

    chunks = prepare(source, cache)
    meta = cache.read_meta()
    log(f"audio ready: {meta.get('duration_seconds', 0):.0f}s in {len(chunks)} chunk(s)")

    transcript = transcribe_all(cache, chunks, model_size=whisper_model,
                                language=lang, on_progress=log)
    log(f"transcript: {len(transcript['segments'])} segments, "
        f"language={transcript['language']}")

    title = meta.get("title", "untitled")
    out_dir = OUTPUT_DIR / _slug(title)
    out_dir.mkdir(parents=True, exist_ok=True)

    (out_dir / "transcript.md").write_text(to_markdown(transcript, title))
    (out_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2))

    if skip_summary:
        typer.secho(f"[{tag}] transcript written to {out_dir}/ (summary skipped)",
                    fg="yellow")
        return out_dir

    from .frames import copy_note_frames, extract_frames
    from .summarize import build_note, select_visuals  # lazy: needs API key only here
    frames = extract_frames(Path(cache.read_meta()["media"]), cache, on_progress=log)
    visuals = select_visuals(cache, frames, on_progress=log)
    note = build_note(cache, transcript, visuals, on_progress=log)
    (out_dir / "note.md").write_text(note)
    copy_note_frames(note, cache, out_dir)
    typer.secho(f"[{tag}] done: {out_dir}/note.md", fg="green", bold=True)
    return out_dir


@app.command()
def run(
    sources: list[str] = typer.Argument(None, help="File paths or URLs. Default: everything in input/"),
    whisper_model: str = typer.Option("medium", "--model", "-m",
                                      help="Whisper model: tiny/base/small/medium/large-v3"),
    lang: str = typer.Option(None, "--lang", "-l",
                             help="Force spoken language (e.g. zh, en). Default: auto-detect"),
    skip_summary: bool = typer.Option(False, "--skip-summary",
                                      help="Stop after transcription (no API key needed)"),
    force: bool = typer.Option(False, "--force", help="Ignore cache, redo everything"),
    jobs: int = typer.Option(3, "--jobs", "-j",
                             help="Videos processed in parallel (each worker ~3 GB RAM)"),
):
    """Convert video(s) into transcript + knowledge note under output/."""
    targets = []
    for src in (list(sources) if sources else _discover()):
        if not is_url(src) and not Path(src).exists():
            typer.secho(f"skipping {src}: not found", fg="red")
            continue
        targets.append(src)

    results, failures = [], []
    if jobs <= 1 or len(targets) <= 1:
        for src in targets:
            results.append(_process(src, whisper_model, lang, skip_summary, force))
    else:
        # One process per video (own Whisper instance): 3 workers x ~3 GB fits
        # 32 GB easily, and a failed video never takes down the others.
        from concurrent.futures import ProcessPoolExecutor, as_completed
        with ProcessPoolExecutor(max_workers=min(jobs, len(targets))) as pool:
            futures = {pool.submit(_process, src, whisper_model, lang,
                                   skip_summary, force): src for src in targets}
            for fut in as_completed(futures):
                src = futures[fut]
                try:
                    results.append(fut.result())
                except Exception as e:  # noqa: BLE001 - report, keep going
                    failures.append(src)
                    typer.secho(f"FAILED {src}: {e}", fg="red")

    typer.echo("\nOutputs:")
    for r in results:
        typer.echo(f"  {r}/")
    if failures:
        typer.secho(f"{len(failures)} failed - rerun to resume from cache.", fg="red")
        raise typer.Exit(1)


if __name__ == "__main__":
    app()

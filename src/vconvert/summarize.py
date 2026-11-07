"""Stage 3: transcript (+ video frames) -> knowledge note via the Claude API.

Two model steps:
  1. select_visuals: look at the candidate frames, keep the ones showing a
     formula / chart / table, and write formulas out in LaTeX.
  2. build_note: write a theory-focused note (no timestamps) that embeds
     those screenshots and formulas.

Short transcripts (< ~1.5 h of speech) go in a single pass; longer ones
are map-reduced per 10-minute span, with span summaries cached under
summary/ so reruns only pay for what's missing.
"""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path
from typing import List, Literal

import anthropic
from pydantic import BaseModel

from .cache import Cache
from .transcribe import fmt_ts

MODEL = "claude-opus-5"
SINGLE_PASS_CHAR_LIMIT = 120_000  # ~1.5h of dense speech fits one request fine
VISION_BATCH = 20                 # frames per vision request

NOTE_SYSTEM = """You are an expert study-note writer, turning lecture video
transcripts into notes good enough to replace rewatching the video.

Write the note in {lang_instruction}, including the section headings.
The transcript is machine-made: silently fix obvious mis-heard words.

The note highlights the THEORY, organised by topic - not a play-by-play of
the video. Never show timestamps anywhere in the note.

Output ONLY the markdown note, structured as:

# <A descriptive title for the content>

> **Source:** {source} · **Duration:** {duration} · **Language:** {language}

## Overview
2-3 sentences: what the video teaches.

## Key theory
One `###` heading per topic (grouped by idea, not by time order). Under each:
the core claim in bold, a short explanation, and the example, analogy or
numbers the video uses for it. Keep concrete details: figures, names, steps.

Where a screenshot from the list below belongs to a topic, embed it right
there, exactly as `![<caption>](frames/<file>)`. For a formula screenshot,
follow the image with the formula as a `$$ ... $$` LaTeX block and a short
list explaining each symbol. Use each screenshot at most once, skip
duplicates of the same slide, and never reference a file not in the list.

## Formula sheet
Only if the video has formulas: every formula again as `$$ ... $$`, one
line each on what it computes. Omit this section otherwise.

## Takeaways
What to remember or do.

Be faithful to the video - never invent facts or formulas not present in it."""

MAP_SYSTEM = """You condense a 10-minute span of a video transcript into dense
interim notes (these will later be merged into one final note). Keep all key
theory, definitions, formulas and concrete details (numbers, names, examples),
with [hh:mm:ss] timestamps so screenshots can be matched later. Respond in the
transcript's own language. Be dense, not polished."""

VISION_SYSTEM = """You are given numbered still frames from a lecture video.
Pick the frames worth putting in study notes:
- "formula": the frame shows a mathematical formula or equation. Write it in
  LaTeX exactly as shown (no surrounding $).
- "chart": a diagram or graph that carries theory (e.g. a payoff diagram).
- "table": a table of data or a comparison.
Skip talking heads, title cards, decorative frames and plain bullet text.
When several frames show the same slide, keep only the most complete one.
Write captions in the language used on the slides. `latex` is "" unless the
kind is "formula"."""


class Visual(BaseModel):
    index: int
    kind: Literal["formula", "chart", "table"]
    latex: str
    caption: str


class VisualList(BaseModel):
    visuals: List[Visual]


def _client() -> anthropic.Anthropic:
    # Allow a project-local .env to supply ANTHROPIC_API_KEY
    env_file = Path(".env")
    if "ANTHROPIC_API_KEY" not in os.environ and env_file.exists():
        for line in env_file.read_text().splitlines():
            if line.startswith("ANTHROPIC_API_KEY="):
                os.environ["ANTHROPIC_API_KEY"] = line.split("=", 1)[1].strip().strip('"')
    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise SystemExit(
            "ANTHROPIC_API_KEY is not set. Export it or put it in .env, "
            "or run with --skip-summary to produce the transcript only.")
    return anthropic.Anthropic()


def _check(msg) -> None:
    if msg.stop_reason == "refusal":
        detail = msg.stop_details.explanation if msg.stop_details else "no detail"
        raise RuntimeError(f"Model refused the request: {detail}")
    if msg.stop_reason == "max_tokens":
        raise RuntimeError("Output truncated (max_tokens); raise the limit.")


def _call(client: anthropic.Anthropic, system: str, user: str,
          max_tokens: int = 32_000) -> str:
    # Streaming so long outputs never hit HTTP timeouts; thinking is
    # adaptive by default on claude-opus-5.
    with client.messages.stream(
        model=MODEL,
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": user}],
    ) as stream:
        msg = stream.get_final_message()
    _check(msg)
    return "".join(b.text for b in msg.content if b.type == "text")


def select_visuals(cache: Cache, frames: list[dict], on_progress=print) -> list[dict]:
    """frames -> [{"file", "time", "kind", "latex", "caption"}], cached."""
    cached = cache.dir / "visuals.json"
    if cached.exists():
        return json.loads(cached.read_text())
    if not frames:
        return []

    client = _client()
    visuals: list[dict] = []
    for start in range(0, len(frames), VISION_BATCH):
        batch = frames[start:start + VISION_BATCH]
        on_progress(f"Checking frames {start + 1}-{start + len(batch)}/{len(frames)} for formulas...")
        content: list[dict] = []
        for i, frame in enumerate(batch):
            data = base64.standard_b64encode(Path(frame["path"]).read_bytes()).decode()
            content.append({"type": "text", "text": f"Frame {i}:"})
            content.append({"type": "image", "source": {
                "type": "base64", "media_type": "image/jpeg", "data": data}})
        msg = client.messages.parse(
            model=MODEL,
            max_tokens=16_000,
            system=VISION_SYSTEM,
            messages=[{"role": "user", "content": content}],
            output_format=VisualList,
        )
        _check(msg)
        for v in msg.parsed_output.visuals:
            if 0 <= v.index < len(batch):
                frame = batch[v.index]
                visuals.append({"file": frame["file"], "time": frame["time"],
                                "kind": v.kind, "latex": v.latex, "caption": v.caption})

    cached.write_text(json.dumps(visuals, ensure_ascii=False, indent=2))
    return visuals


def _visuals_text(visuals: list[dict]) -> str:
    if not visuals:
        return "Screenshots available: none."
    lines = ["Screenshots available (time shows where in the video each appears):"]
    for v in visuals:
        line = f"- frames/{v['file']} at [{fmt_ts(v['time'])}] - {v['kind']}: {v['caption']}"
        if v.get("latex"):
            line += f" | LaTeX: {v['latex']}"
        lines.append(line)
    return "\n".join(lines)


def _transcript_text(transcript: dict) -> str:
    return "\n".join(
        f"[{fmt_ts(s['start'])}] {s['text']}" for s in transcript["segments"])


def _lang_instruction(language: str, lang_override: str | None) -> str:
    if lang_override:
        return lang_override
    return f"the same language as the transcript ({language})"


def build_note(cache: Cache, transcript: dict, visuals: list[dict] | None = None,
               lang_override: str | None = None, on_progress=print) -> str:
    client = _client()
    meta = cache.read_meta()
    language = transcript.get("language", "unknown")
    system = NOTE_SYSTEM.format(
        lang_instruction=_lang_instruction(language, lang_override),
        source=meta.get("title") or meta.get("source", "unknown"),
        duration=fmt_ts(meta.get("duration_seconds", 0)),
        language=language,
    )
    shots = _visuals_text(visuals or [])
    full_text = _transcript_text(transcript)

    if len(full_text) <= SINGLE_PASS_CHAR_LIMIT:
        on_progress("Summarizing (single pass)...")
        return _call(client, system,
                     f"{shots}\n\nHere is the full transcript:\n\n{full_text}")

    # Map-reduce: summarize per 10-min span, cached, then merge.
    summary_dir = cache.dir / "summary"
    summary_dir.mkdir(exist_ok=True)
    spans: dict[int, list[str]] = {}
    for seg in transcript["segments"]:
        spans.setdefault(int(seg["start"] // 600), []).append(
            f"[{fmt_ts(seg['start'])}] {seg['text']}")

    chunk_notes = []
    for n, idx in enumerate(sorted(spans), start=1):
        cached = summary_dir / f"span-{idx:03d}.md"
        if cached.exists():
            chunk_notes.append(cached.read_text())
            continue
        on_progress(f"Summarizing span {n}/{len(spans)}...")
        note = _call(client, MAP_SYSTEM, "\n".join(spans[idx]), max_tokens=8_000)
        cached.write_text(note)
        chunk_notes.append(note)

    on_progress("Merging into final note...")
    joined = "\n\n---\n\n".join(chunk_notes)
    return _call(client, system,
                 f"{shots}\n\nHere are interim notes for consecutive spans of "
                 f"the video, in order:\n\n{joined}")

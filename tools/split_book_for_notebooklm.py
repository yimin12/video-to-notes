#!/usr/bin/env python3
"""Split a book PDF at top-level headings into uploads under 9.5 MB. Usage: split_book_for_notebooklm.py BOOK.pdf OUT_DIR"""
import pathlib, sys
import pymupdf
LIMIT = 9.5e6
src, out = pymupdf.open(sys.argv[1]), pathlib.Path(sys.argv[2]); out.mkdir(parents=True, exist_ok=True)
for old in out.glob("*.pdf"): old.unlink()
toc = src.get_toc()
heads = [(t[2] - 1, t[1]) for t in toc if t[0] == 2] or [(t[2] - 1, t[1]) for t in toc if t[0] == 1]
starts = sorted({0} | {p for p, _ in heads})
def build(a, b):
    d = pymupdf.open(); d.insert_pdf(src, from_page=a, to_page=b - 1)
    raw = d.tobytes(garbage=4, deflate=True); d.close(); return raw
parts, a, good = [], 0, None
for e in starts[1:] + [len(src)]:
    if len(build(a, e)) <= LIMIT:
        good = e; continue
    if good is None or good <= a:
        sys.exit(f"section starting at page {a + 1} alone exceeds the limit")
    parts.append((a, good)); a = good; good = e
parts.append((a, len(src)))
for k, (a, b) in enumerate(parts, 1):
    raw = build(a, b)
    title = next((t for p, t in reversed(heads) if p <= a), "前言")[:18].replace("/", " ")
    f = out / f"系统设计知识汇总-{k:02d}.pdf"; f.write_bytes(raw)
    print(f.name, f"p{a+1}-{b}", f"{len(raw)/1e6:.1f}MB", title)

"""Package the typeset books for Apple Books.

For every book in BOOKS: copy books/<dir>/book.tex + img/ to a build folder, shrink
images wider than MAX_W (big JPEGs are what makes paging stutter), rebuild with
tectonic, then write books/AppleBooks/<title>.pdf with title/author metadata and the
outline panel open. --import also adds the results to Apple Books.

    .venv/bin/python tools/apple_books.py            # build all
    .venv/bin/python tools/apple_books.py --import   # build and add to Books
    .venv/bin/python tools/apple_books.py 示例课程      # only books whose dir/title match
"""
import os, shutil, subprocess, sys, tempfile
from pathlib import Path
from booklib import shrink_jpeg, compile_pdf, set_pdf_meta

BOOKS_DIR = Path(__file__).resolve().parent.parent / "books"
OUT = BOOKS_DIR / "AppleBooks"
MAX_W, QUALITY = 1200, 72
# (build dir under books/, title shown in Apple Books, author)
BOOKS = [
    ("示例课程B", "示例课程B AI 课程笔记", "示例课程B"),
    ("示例课程期权课", "示例课程期权课 初级·中级·高级", "示例课程"),  # tools/mkbook.py merges 初级/中级/高级
]


def build(src: Path, work: Path) -> str:
    shutil.copy(src / "book.tex", work / "book.tex")
    (work / "img").mkdir()
    for img in sorted((src / "img").iterdir()):
        dst = work / "img" / img.name
        if img.suffix.lower() in (".jpg", ".jpeg"):
            shrink_jpeg(img, dst, MAX_W, QUALITY)
        else:
            shutil.copy(img, dst)
    return compile_pdf(work)


def main(argv):
    do_import = "--import" in argv
    names = [a for a in argv if not a.startswith("--")]
    OUT.mkdir(exist_ok=True)
    done = []
    for d, title, author in BOOKS:
        if names and not any(n in d or n in title for n in names):
            continue
        src = BOOKS_DIR / d
        if not (src / "book.tex").exists():
            print(f"skip {d}: no book.tex (run tools/mkbook.py or mkbook_kedaibiao.py first)")
            continue
        out = OUT / f"{title}.pdf"
        with tempfile.TemporaryDirectory() as tmp:
            set_pdf_meta(build(src, Path(tmp)), out, title, author)
        print(f"{out.name}: {os.path.getsize(out) / 1e6:.1f} MB")
        done.append(out)
    if do_import and done:
        subprocess.run(["open", "-a", "Books", *map(str, done)], check=True)
        print("added to Apple Books")


if __name__ == "__main__":
    main(sys.argv[1:])

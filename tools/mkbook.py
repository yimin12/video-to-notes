"""示例课程 notes -> books/<级>/book.tex per course, then one merged books/示例课程期权课/book.tex.

    .venv/bin/python tools/mkbook.py           # rebuild the three courses from notes, then merge
    .venv/bin/python tools/mkbook.py --merge   # only merge the existing books/<级>/ (no SSD needed)
Then tools/apple_books.py compiles and packages them.
"""
import re, os, shutil, sys
from booklib import esc, line_tex, note_to_tex, front, merge_books, cn2n

ROOT='/Volumes/External/output'
OUT=os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'books')
COURSES=[('示例课程初级期权课','初级'),('示例课程中级期权课','中级'),('示例课程高级期权课','高级')]
MERGED=('示例课程期权课', '初级 · 中级 · 高级 学习笔记', '根据课程视频自动整理')

def lesson_key(name):
    m=re.match(r'(\d+(?:\.\d+)?)_',name)
    if m: return float(m.group(1))
    m=re.match(r'第([零一二三四五六七八九十]+)讲',name)
    if m: return cn2n(m.group(1))
    return 999
def clean_lesson(name):
    return re.sub(r'^\d+(?:\.\d+)?_','',name)
def chap_key(name):
    m=re.search(r'Chapter\s*(\d+)',name); return int(m.group(1)) if m else 999
def clean_chap(name):
    return re.sub(r'^Chapter\s*\d+\s*-+\s*','',name).strip()

def build(course,short):
    base=os.path.join(ROOT,course)
    notes=[]
    for dp,dn,fn in os.walk(base):
        if 'note.md' in fn:
            rel=os.path.relpath(dp,base).split(os.sep)
            notes.append((rel,dp))
    if not notes:
        sys.exit(f'no notes under {base} (drive mounted and readable?)')
    chapters={}
    for rel,dp in notes:
        if len(rel)>=2: chap,lesson=rel[0],rel[-1]
        else: chap,lesson='Chapter 99 - 补充内容',rel[-1]
        chapters.setdefault(chap,[]).append((lesson,dp))
    bdir=os.path.join(OUT,short); imgdir=os.path.join(bdir,'img')
    shutil.rmtree(bdir,ignore_errors=True); os.makedirs(imgdir)
    parts=[front(course,'学习笔记','根据课程视频自动整理')]
    state={'n':0}; nl=0
    for chap in sorted(chapters,key=chap_key):
        parts.append('\\chapter{%s}\n'%line_tex(clean_chap(chap)))
        for lesson,dp in sorted(chapters[chap],key=lambda x:(lesson_key(x[0]),x[0])):
            txt=open(os.path.join(dp,'note.md'),encoding='utf-8').read()
            title,dur,body=note_to_tex(txt,dp,imgdir,'i',state); nl+=1
            parts.append('\\section{%s}\n'%line_tex(clean_lesson(lesson)))
            if dur: parts.append('\\meta{时长：%s}\n'%esc(dur))
            if title: parts.append('\\lead{%s}\n'%line_tex(title))
            parts.append(body+'\n')
    parts.append('\\end{document}\n')
    open(os.path.join(bdir,'book.tex'),'w',encoding='utf-8').write('\n'.join(parts))
    print(short,'lessons',nl,'images',state['n'])

if __name__ == '__main__':
    if '--merge' not in sys.argv:
        for c,s in COURSES: build(c,s)
    merge_books([(c, os.path.join(OUT, s)) for c, s in COURSES], os.path.join(OUT, MERGED[0]), *MERGED)
    print('merged ->', os.path.join(OUT, MERGED[0], 'book.tex'))

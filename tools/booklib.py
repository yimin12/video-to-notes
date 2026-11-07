"""Shared book pipeline: note.md -> LaTeX (ctexbook) -> PDF.

Used by mkbook.py (示例课程), mkbook_kedaibiao.py (示例课程B) and apple_books.py.
note_to_tex() converts one note; merge_books() joins built books into one with a
\\part per book; shrink_jpeg()/compile_pdf()/set_pdf_meta() are the build steps.
"""
import re, os, shutil, subprocess

SPECIAL={'\\':r'\textbackslash{}','{':r'\{','}':r'\}','$':r'\$','&':r'\&','%':r'\%','#':r'\#','_':r'\_','^':r'\^{}','~':r'\textasciitilde{}','<':r'\textless{}','>':r'\textgreater{}','|':r'\textbar{}'}
MAP={'①':'(1)','②':'(2)','③':'(3)','④':'(4)','⑤':'(5)','⑥':'(6)','≈':r'$\approx$','≤':r'$\leq$','≥':r'$\geq$','≠':r'$\neq$','→':r'$\rightarrow$','←':r'$\leftarrow$','↑':r'$\uparrow$','↓':r'$\downarrow$','⇒':r'$\Rightarrow$','×':r'$\times$','−':'-','Δ':r'$\Delta$','Γ':r'$\Gamma$','Θ':r'$\Theta$','θ':r'$\theta$','σ':r'$\sigma$','δ':r'$\delta$','ρ':r'$\rho$','α':r'$\alpha$','β':r'$\beta$','μ':r'$\mu$','π':r'$\pi$','√':r'$\sqrt{}$','∞':r'$\infty$','✓':'(v)','✔':'(v)','✗':'(x)','✘':'(x)','▲':r'$\blacktriangle$','▼':r'$\blacktriangledown$','●':r'$\bullet$','•':r'$\bullet$','·':r'$\cdot$','±':r'$\pm$','÷':r'$\div$','∶':':','﹣':'-','—':'---','–':'--','↔':r'$\leftrightarrow$','⁶':r'$^6$','⁷':r'$^7$','⁸':r'$^8$','⁹':r'$^9$','⁵':r'$^5$','⁴':r'$^4$','³':r'$^3$','²':r'$^2$'}
def esc(s): return ''.join(SPECIAL.get(c,MAP.get(c,c)) for c in s)
CJK=re.compile(r'[\u3000-\u9fff\uff00-\uffef]')

math_store=[]
def fixtext(m):
    parts=re.split(r'(\\text\{[^{}]*\})',m)
    for k in range(0,len(parts),2):
        parts[k]=re.sub(r'[\u3000-\u9fff\uff00-\uffef]+',lambda q:'\\text{'+q.group(0)+'}',parts[k])
    return ''.join(parts)
def stash(m):
    math_store.append(fixtext(m)); return '\ue000%d\ue001'%(len(math_store)-1)
def split_inline_math(s):
    out=[]; i=0
    while i<len(s):
        if s[i]=='$':
            m_=re.compile(r'(?<!\\)\$').search(s,i+1)
            j=m_.start() if m_ else -1
            if j>0:
                seg=s[i+1:j]
                tmp=re.sub(r'\\text\{[^}]*\}','',seg)
                if seg.strip() and not CJK.search(tmp) and len(seg)<90 and not re.match(r'\d[\d,]*\s',seg) and not seg.startswith(' '):
                    out.append(stash('$'+seg+'$')); i=j+1; continue
            out.append('$'); i+=1; continue
        out.append(s[i]); i+=1
    return ''.join(out)

def restore(s):
    return re.sub('\ue000(\\d+)\ue001',lambda m:math_store[int(m.group(1))],s)

def inline(s):
    pat=re.compile(r'`([^`]+)`|\*\*(.+?)\*\*|(?<![\w*])\*([^*\s][^*]*?)\*(?![\w*])')
    out=[];pos=0
    for m in pat.finditer(s):
        out.append(esc(s[pos:m.start()]))
        if m.group(1) is not None: out.append(r'\texttt{'+re.sub(r'([/=?:._,(])', r'\1\\allowbreak{}', esc(m.group(1)))+'}')  # long URLs must wrap, not run off the page
        elif m.group(2) is not None: out.append(r'\textbf{'+inline(m.group(2))+'}')
        else: out.append(r'\emph{'+esc(m.group(3))+'}')
        pos=m.end()
    out.append(esc(s[pos:]))
    return ''.join(out)
def line_tex(s): return restore(inline(split_inline_math(s)))

def curly_quotes(text):
    """Pair ASCII "..." into “...” outside fenced and inline code (xeCJK renders both " as ”)."""
    out=[]
    for k,seg in enumerate(re.split(r'(```.*?```)',text,flags=re.S)):
        if k%2: out.append(seg); continue
        parts=re.split(r'(`[^`\n]*`)',seg)
        out.append(''.join(x if j%2 else re.sub(r'"([^"\n]{1,200}?)"',r'“\1”',x) for j,x in enumerate(parts)))
    return ''.join(out)

def note_to_tex(text, notedir, imgdir, imgprefix, state, copy=shutil.copyfile):
    text=curly_quotes(text)
    # display math
    def disp(m):
        math_store.append(fixtext(r'\[ '+m.group(1).strip()+r' \]')); return '\n\n\ue002%d\ue003\n\n'%(len(math_store)-1)
    text=re.sub(r'\$\$(.*?)\$\$',disp,text,flags=re.S)
    lines=text.split('\n'); body=[]; stack=[]; i=0; title=None; dur=None
    def close_to(ind):
        while stack and stack[-1][0]>=ind: body.append(r'\end{%s}'%stack.pop()[1])
    while i<len(lines):
        ln=lines[i]
        if not ln.strip(): i+=1; continue
        m=re.fullmatch('\ue002(\\d+)\ue003',ln.strip())
        if m: close_to(0); body.append(math_store[int(m.group(1))]); i+=1; continue
        if ln.startswith('# '): title=ln[2:].strip(); i+=1; continue
        m=re.match(r'(#{2,4}) (.*)',ln)
        if m:
            close_to(0); lvl=len(m.group(1))
            cmd={2:'subsection',3:'subsubsection',4:'paragraph'}[lvl]
            body.append('\\%s{%s}'%(cmd,line_tex(m.group(2)))); i+=1; continue
        if ln.startswith('>'):
            close_to(0)
            q=' '.join(l.lstrip('> ').strip() for l in [ln])
            mm=re.search(r'\*\*时长：\*\*\s*([^\n]+)',q)
            if mm: dur=mm.group(1).strip()
            i+=1; continue
        if ln.strip().startswith('```dot'):
            close_to(0); src=[]; i+=1
            while i<len(lines) and not lines[i].strip().startswith('```'):
                src.append(lines[i]); i+=1
            i+=1
            state['n']+=1
            name='%s_%04d.pdf'%(imgprefix,state['n'])
            r=subprocess.run(['dot','-Tpdf','-o',os.path.join(imgdir,name)],input='\n'.join(src),
                             text=True,capture_output=True)
            if r.returncode==0:
                cap=re.search(r'label\s*=\s*"([^"]*)"\s*;?\s*$',src[0] if src else '')
                body.append('\\begin{center}\\includegraphics[width=0.92\\linewidth,height=0.6\\textheight,keepaspectratio]{img/%s}\\end{center}'%name)
            else:
                print('dot failed in',notedir,r.stderr[:200])
            continue
        if ln.strip().startswith('```'):  # any other fence: plain monospace lines, kept in order
            close_to(0); code=[]; i+=1
            while i<len(lines) and not lines[i].strip().startswith('```'):
                code.append(lines[i].rstrip()); i+=1
            i+=1
            out=[]
            for c in code:
                pad=len(c)-len(c.lstrip(' '))
                txt=re.sub(r'([/=,;(.])', r'\1\\allowbreak{}', esc(c.lstrip(' ')))
                out.append(('\\hspace*{%.1fem}'%(pad*0.5) if pad else '')+(txt or '\\mbox{}'))
            body.append('\\begin{flushleft}\\small\\ttfamily\n'+'\\\\\n'.join(out)+'\n\\end{flushleft}\n')
            continue
        m=re.match(r'!\[(.*?)\]\((.*?)\)',ln.strip())
        if m:
            close_to(0)
            src=os.path.join(notedir,m.group(2))
            if os.path.exists(src):
                state['n']+=1
                name='%s_%04d.jpg'%(imgprefix,state['n'])
                copy(src,os.path.join(imgdir,name))
                cap=line_tex(m.group(1))
                body.append('\\begin{center}\\includegraphics[width=0.9\\linewidth,height=0.34\\textheight,keepaspectratio]{img/%s}\\\\[2pt]{\\small\\color{gray} %s}\\end{center}'%(name,cap))
            i+=1; continue
        if ln.startswith('|'):
            close_to(0); rows=[]
            while i<len(lines) and lines[i].startswith('|'):
                cells=[c.strip() for c in lines[i].strip().strip('|').split('|')]
                if not all(re.fullmatch(r':?-+:?',c) for c in cells if c): rows.append(cells)
                i+=1
            n=max(len(r) for r in rows)
            body.append(r'{\small\begin{longtable}{'+''.join(r'p{\dimexpr\linewidth/%d-2\tabcolsep\relax}'%n for _ in range(n))+'}')
            body.append(r'\toprule')
            for k,r in enumerate(rows):
                r=r+['']*(n-len(r))
                cells=[(r'\textbf{'+line_tex(c)+'}') if k==0 else line_tex(c) for c in r]
                body.append(' & '.join(cells)+r' \\')
                if k==0: body.append(r'\midrule')
            body.append(r'\bottomrule\end{longtable}}'); continue
        m=re.match(r'(\s*)([-*]|\d+\.) (.*)',ln)
        if m:
            ind=len(m.group(1)); num=m.group(2)
            kind='enumerate' if num[0].isdigit() else 'itemize'
            while stack and stack[-1][0]>ind: body.append(r'\end{%s}'%stack.pop()[1])
            if stack and stack[-1][0]==ind and stack[-1][1]!=kind: body.append(r'\end{%s}'%stack.pop()[1])
            if not stack or stack[-1][0]<ind:
                if kind=='enumerate' and int(num[:-1])!=1: body.append(r'\begin{enumerate}[start=%d]'%int(num[:-1]))
                else: body.append(r'\begin{%s}'%kind)
                stack.append((ind,kind))
            text_=m.group(3); i+=1
            while i<len(lines) and lines[i].strip() and re.match(r'\s+\S',lines[i]) and not re.match(r'\s*([-*]|\d+\.) ',lines[i]) and not lines[i].strip().startswith('\ue002'):
                text_+=' '+lines[i].strip(); i+=1
            body.append(r'\item '+line_tex(text_)); continue
        close_to(0)
        body.append(line_tex(ln.strip())+'\n'); i+=1
    close_to(0)
    return title,dur,'\n'.join(body)

PRE=r'''\documentclass[11pt,a4paper,oneside]{ctexbook}
\usepackage[top=2.4cm,bottom=2.4cm,left=2.3cm,right=2.3cm]{geometry}
\usepackage{amsmath,amssymb}
\usepackage{graphicx}
\usepackage{booktabs,longtable,array}
\usepackage{enumitem}
\usepackage{fancyhdr}
\usepackage[hidelinks]{hyperref}
\usepackage{xcolor}
\allowdisplaybreaks
\setlist{itemsep=2pt,topsep=4pt,parsep=0pt}
\setlength{\parskip}{4pt}
\setcounter{tocdepth}{1}
\pagestyle{fancy}\fancyhf{}
\fancyhead[L]{\small\nouppercase{\leftmark}}\fancyhead[R]{\small\thepage}
\renewcommand{\headrulewidth}{0.4pt}
\newcommand{\lead}[1]{\begin{quote}\large\bfseries #1\end{quote}}
\newcommand{\meta}[1]{{\small\color{gray}#1\par}}
'''

CN={'零':0,'一':1,'二':2,'三':3,'四':4,'五':5,'六':6,'七':7,'八':8,'九':9}
def cn2n(s):
    if s=='十': return 10
    if s.startswith('十'): return 10+CN[s[1]]
    if '十' in s:
        a,b=s.split('十'); return CN[a]*10+(CN[b] if b else 0)
    return CN.get(s,0)


def front(title, subtitle, author):
    """Preamble + title page + TOC, ready for \\mainmatter content."""
    return PRE+('\n\\title{\\Huge\\bfseries %s\\\\[1em]\\Large %s}\n\\author{%s}\n\\date{}\n'
                '\\begin{document}\n\\frontmatter\n\\maketitle\n\\tableofcontents\n\\mainmatter\n'
                % (esc(title), esc(subtitle), esc(author)))


def shrink_jpeg(src, dst, max_w=1200, quality=72):
    """Copy src to dst as a JPEG at most max_w wide; keep the original when that is not smaller."""
    try:
        subprocess.run(['sips', '-s', 'format', 'jpeg', '-s', 'formatOptions', str(quality),
                        '-Z', str(max_w), str(src), '--out', str(dst)], check=True, capture_output=True)
        if os.path.getsize(dst) < os.path.getsize(src):
            return
    except Exception:
        pass
    shutil.copyfile(src, dst)


def compile_pdf(bdir):
    """tectonic book.tex in bdir -> bdir/book.pdf."""
    subprocess.run(['tectonic', 'book.tex'], cwd=bdir, check=True, capture_output=True)
    return os.path.join(bdir, 'book.pdf')


def set_pdf_meta(src, dst, title, author, subject='视频课程知识笔记'):
    """Copy src to dst with title/author metadata and the outline (TOC) panel open."""
    from pypdf import PdfReader, PdfWriter
    w = PdfWriter(clone_from=PdfReader(src))
    w.add_metadata({'/Title': title, '/Author': author, '/Subject': subject})
    w.page_mode = '/UseOutlines'
    with open(dst, 'wb') as f:
        w.write(f)


def merge_books(parts, out_dir, title, subtitle, author):
    """Join already-built books into one: parts = [(part title, book dir)].

    Each book's \\mainmatter body becomes a \\part; its images are copied with a
    per-part prefix so names never collide.
    """
    shutil.rmtree(out_dir, ignore_errors=True)
    os.makedirs(os.path.join(out_dir, 'img'))
    out = [front(title, subtitle, author)]
    for k, (ptitle, bdir) in enumerate(parts, 1):
        tex = open(os.path.join(bdir, 'book.tex'), encoding='utf-8').read()
        body = tex.split('\\mainmatter\n', 1)[1].rsplit('\\end{document}', 1)[0]
        pre = 'p%d' % k
        for name in os.listdir(os.path.join(bdir, 'img')):
            shutil.copyfile(os.path.join(bdir, 'img', name), os.path.join(out_dir, 'img', pre + '_' + name))
        body = re.sub(r'\{img/([^}]+)\}', lambda m: '{img/%s_%s}' % (pre, m.group(1)), body)
        out.append('\\part{%s}\n' % esc(ptitle) + body)
    out.append('\\end{document}\n')
    open(os.path.join(out_dir, 'book.tex'), 'w', encoding='utf-8').write('\n'.join(out))
    return os.path.join(out_dir, 'book.tex')

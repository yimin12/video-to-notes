import re, sys
src, dst = sys.argv[1], sys.argv[2]
lines = open(src, encoding='utf-8').read().split('\n')

SPECIAL = {'\\':r'\textbackslash{}','{':r'\{','}':r'\}','$':r'\$','&':r'\&','%':r'\%','#':r'\#','_':r'\_','^':r'\^{}','~':r'\~{}','<':r'\textless{}','>':r'\textgreater{}','|':r'\textbar{}'}
MAP={'①':'(1)','②':'(2)','③':'(3)','≈':r'$\approx$','≤':r'$\leq$','≥':r'$\geq$','→':r'$\rightarrow$','←':r'$\leftarrow$'}
def esc(s): return ''.join(SPECIAL.get(c,MAP.get(c,c)) for c in s)

def inline(s):
    out=[]; i=0
    # tokenise: `code`, **bold**, *italic*
    pat = re.compile(r'`([^`]+)`|\*\*(.+?)\*\*|(?<![\w*])\*([^*\s][^*]*?)\*(?![\w*])')
    pos=0
    for m in pat.finditer(s):
        out.append(esc(s[pos:m.start()]))
        if m.group(1) is not None: out.append(r'\texttt{'+esc(m.group(1))+'}')
        elif m.group(2) is not None: out.append(r'\textbf{'+inline(m.group(2))+'}')
        else: out.append(r'\emph{'+esc(m.group(3))+'}')
        pos=m.end()
    out.append(esc(s[pos:]))
    return ''.join(out)

body=[]; stack=[]  # list env stack: (indent, kind)
def close_to(indent):
    while stack and stack[-1][0] >= indent:
        body.append(r'\end{%s}' % stack.pop()[1])
def close_all(): close_to(-1)

i=0; title=''
while i < len(lines):
    ln = lines[i]
    if not ln.strip():
        i+=1; continue
    if ln.startswith('# '):
        close_all(); title=ln[2:].strip(); i+=1; continue
    m = re.match(r'(#{2,4}) (.*)', ln)
    if m:
        close_all(); lvl=len(m.group(1))
        cmd = {2:'section',3:'subsection',4:'subsubsection'}[lvl]
        body.append('\\%s{%s}' % (cmd, inline(m.group(2)))); i+=1; continue
    if ln.strip()=='---':
        close_all(); i+=1; continue
    if ln.startswith('>'):
        close_all()
        q=[]
        while i<len(lines) and lines[i].startswith('>'):
            q.append(lines[i].lstrip('> ').strip()); i+=1
        body.append(r'\begin{quote}'+inline(' '.join(q))+r'\end{quote}'); continue
    if ln.startswith('|'):
        close_all()
        rows=[]
        while i<len(lines) and lines[i].startswith('|'):
            cells=[c.strip() for c in lines[i].strip().strip('|').split('|')]
            if not all(re.fullmatch(r':?-+:?',c) for c in cells): rows.append(cells)
            i+=1
        n=len(rows[0])
        widths = ['0.22\\textwidth'] + ['%.2f\\textwidth' % (0.70/(n-1))]*(n-1) if n>1 else ['0.9\\textwidth']
        body.append(r'\begin{longtable}{'+''.join('p{%s}'%w for w in widths)+'}')
        body.append(r'\toprule')
        for k,r in enumerate(rows):
            cells=[(r'\textbf{'+inline(c)+'}') if k==0 else inline(c) for c in r]
            body.append(' & '.join(cells)+r' \\')
            if k==0: body.append(r'\midrule')
        body.append(r'\bottomrule'); body.append(r'\end{longtable}'); continue
    m = re.match(r'(\s*)([-*]|\d+\.) (.*)', ln)
    if m:
        ind=len(m.group(1)); kind='enumerate' if m.group(2)[0].isdigit() else 'itemize'
        close_to(ind+1) if stack and stack[-1][0]>ind else None
        if not stack or stack[-1][0] < ind:
            body.append(r'\begin{%s}' % kind); stack.append((ind,kind))
        text=m.group(3); i+=1
        # continuation lines (indented, non-list)
        while i<len(lines) and lines[i].strip() and re.match(r'\s+\S',lines[i]) and not re.match(r'\s*([-*]|\d+\.) ',lines[i]):
            text+=' '+lines[i].strip(); i+=1
        body.append(r'\item '+inline(text)); continue
    close_all()
    body.append(inline(ln.strip())+'\n'); i+=1
close_all()

pre = r'''\documentclass[11pt,a4paper]{ctexart}
\usepackage[margin=2.2cm]{geometry}
\usepackage{booktabs,longtable,array}
\usepackage{enumitem}
\usepackage[hidelinks]{hyperref}
\setlist{itemsep=2pt,topsep=4pt,parsep=0pt}
\setlength{\parskip}{4pt}
\title{%s}
\date{}
\begin{document}
\maketitle
\tableofcontents
\newpage
''' % inline(title)
open(dst,'w',encoding='utf-8').write(pre+'\n'.join(body)+'\n\\end{document}\n')

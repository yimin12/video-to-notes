import React, { useCallback, useEffect, useRef, useState } from "react";
import { marked } from "marked";
import markedKatex from "marked-katex-extension";
import "katex/dist/katex.min.css";

marked.use(markedKatex({ throwOnError: false }));

// CommonMark won't close "**……。**示例课程" (punctuation before, CJK letter after),
// so turn those pairs into <strong> ourselves. Skips anything containing $ (math).
function renderMd(md) {
  let inBlock = false;
  const CJK = "\\u3000-\\u303f\\uff00-\\uffef\\u4e00-\\u9fff";
  const fixed = (md || "").split("\n").map((line) => {
    const dd = (line.match(/\$\$/g) || []).length;
    const skip = inBlock || dd > 0;               // leave display-math lines alone
    if (dd % 2 === 1) inBlock = !inBlock;
    if (skip) return line;
    return line
      .replace(/\*\*([^*\n$]+?)\*\*/g, "<strong>$1</strong>")
      // inline $x$ only renders when it is set off by spaces/ASCII punctuation; with
      // Chinese text or full-width punctuation touching it, add the missing spaces.
      .replace(new RegExp(`([${CJK}])(?=\\$[^$\\s])`, "g"), "$1 ")
      .replace(new RegExp(`(\\$[^$\\n]+\\$)(?=(?![？！。，：])[${CJK}])`, "g"), "$1 ");
  }).join("\n");
  return marked.parse(fixed);
}

// 初级 -> 中级 -> 高级; anything else after, original order kept
const courseRank = (name) => {
  const i = ["初级", "中级", "高级"].findIndex((k) => name.includes(k));
  return i < 0 ? 9 : i;
};

const POLL_MS = 2500;

async function api(path, opts) {
  const res = await fetch(`/api${path}`, opts);
  if (!res.ok) throw new Error((await res.text()) || res.statusText);
  return res.status === 204 ? null : res.json();
}

function UploadForm({ onQueued }) {
  const [url, setUrl] = useState("");
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  const fileRef = useRef();

  const submit = async (e) => {
    e.preventDefault();
    const file = fileRef.current.files[0];
    if (!file && !url.trim()) return;
    setBusy(true);
    try {
      if (file) {
        const body = new FormData();
        body.append("file", file);
        await api("/videos", { method: "POST", body });
        setMsg("");
      } else {
        // YouTube video or playlist: downloaded into the input tree, then processed like an import
        const r = await api("/youtube", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ url: url.trim() }),
        });
        setMsg(`已加入下载：${r.title}（${r.queued} 个视频` +
          (r.skipped_existing ? `，${r.skipped_existing} 个已存在` : "") +
          `，预计 ${r.estimated_minutes} 分钟）→ ${r.folder}`);
      }
      setUrl("");
      fileRef.current.value = "";
      onQueued();
    } catch (err) {
      setMsg(`失败：${err.message}`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form className="upload" onSubmit={submit}>
      <input type="file" ref={fileRef} accept="video/*,audio/*" />
      <span className="or">or</span>
      <input
        id="youtube-url"
        type="url"
        placeholder="YouTube 视频或播放列表链接 https://youtube.com/watch?v=..."
        value={url}
        onChange={(e) => setUrl(e.target.value)}
      />
      <button disabled={busy}>{busy ? "Working…" : "Convert"}</button>
      {msg && <span className="or">{msg}</span>}
    </form>
  );
}

function ImportForm({ onQueued }) {
  const [path, setPath] = useState("");
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    setMsg("");
    try {
      const r = await api("/import", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path: path.trim() }),
      });
      setMsg(`Queued ${r.queued} videos` + (r.skipped_existing ? `, ${r.skipped_existing} already imported` : ""));
      onQueued();
    } catch (err) {
      setMsg(`Import failed: ${err.message}`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form className="upload" onSubmit={submit}>
      <input
        id="import-path"
        type="text"
        placeholder="Folder on this machine (leave empty for the configured input folder)"
        value={path}
        onChange={(e) => setPath(e.target.value)}
      />
      <button disabled={busy}>{busy ? "Scanning…" : "Import folder"}</button>
      {msg && <span className="or">{msg}</span>}
    </form>
  );
}

// folder "Course/Chapter" -> [[course, [[chapter, videos], ...]], ...]
function groupByCourse(videos) {
  const courses = new Map();
  for (const v of videos) {
    const [course = "", ...rest] = (v.folder || "").split("/");
    const chapter = rest.join(" / ");
    if (!courses.has(course)) courses.set(course, new Map());
    const chapters = courses.get(course);
    if (!chapters.has(chapter)) chapters.set(chapter, []);
    chapters.get(chapter).push(v);
  }
  // 初级 before 中级 before 高级; anything else keeps server order
  const rank = (c) => ["初级", "中级", "高级"].findIndex((k) => c.includes(k));
  return [...courses.entries()]
    .sort(([a], [b]) => rank(a) - rank(b))
    .map(([c, ch]) => [c, [...ch.entries()]]);
}

function Course({ course, chapters, children, force = null }) {
  const all = chapters.flatMap(([, items]) => items);
  const done = all.filter((v) => v.status === "done").length;
  const notes = all.filter((v) => v.has_note).length;
  const [openState, setOpenState] = useState(() => {
    try {
      const saved = localStorage.getItem(`course-open:${course}`);
      return saved === null ? true : saved !== "0";
    } catch { return true; }
  });
  const toggle = (e) => {
    setOpenState(e.target.open);
    try { localStorage.setItem(`course-open:${course}`, e.target.open ? "1" : "0"); } catch { /* ignore */ }
  };
  return (
    <details className="course-block" open={force === null ? openState : force} onToggle={toggle}>
      <summary className="course-head">
        <span className="course">{course || "其他（单独上传）"}</span>
        <span className="count">{chapters.length} 章 · {done}/{all.length} 已转写 · {notes} 篇笔记</span>
        <Bar pct={all.length ? all.reduce((n, v) => n + vpct(v), 0) / all.length : 0}
             active={all.some((v) => v.status === "processing")} className="wide" />
      </summary>
      {children}
    </details>
  );
}

function Bar({ pct, active, className = "" }) {
  return (
    <span className={`mini-bar ${active ? "active" : ""} ${className}`} title={`${Math.round(pct)}%`}>
      <span style={{ width: `${Math.max(0, Math.min(100, pct))}%` }} />
    </span>
  );
}

// 0-100 for one video: finished = 100, running = its own progress, waiting = 0
const vpct = (v) => (v.status === "done" ? 100 : (v.status === "processing" || v.status === "downloading") ? v.progress : 0);

const STATUS_LABEL = {
  downloading: "下载中",
  queued: "Queued",
  processing: "Processing",
  done: "Done",
  failed: "Failed",
};

function VideoRow({ v, onOpen, onRetry, onDelete }) {
  return (
    <div className={`v-row ${v.status}`}>
      <span className={`pill ${v.status}`}>{STATUS_LABEL[v.status]}</span>
      <button className="v-title" title={v.source} disabled={v.status !== "done"}
              onClick={() => onOpen(v.id)}>
        {(v.title || v.source).replace(/^\d+_/, "")}
      </button>
      <span className="v-meta">
        {v.language}{v.duration_seconds > 0 && ` · ${Math.round(v.duration_seconds / 60)} min`}
      </span>
      {(v.status === "processing" || v.status === "downloading") && (
        <span className="v-prog" title={v.stage}>
          <Bar pct={v.progress} active />
          <span className="v-pct">{v.progress}%</span>
        </span>
      )}
      {v.status === "failed" && <span className="error v-err" title={v.error}>{v.error}</span>}
      <span className="v-actions">
        {v.status === "done" && (
          <button onClick={() => onOpen(v.id)}>{v.has_note ? "笔记" : "逐字稿"}</button>
        )}
        {v.status === "failed" && <button onClick={() => onRetry(v.id)}>重试</button>}
        <button className="ghost" onClick={() => onDelete(v.id)} title="删除">✕</button>
      </span>
    </div>
  );
}

function Chapter({ title, items, force, children }) {
  const done = items.filter((v) => v.status === "done").length;
  const running = items.some((v) => v.status === "processing");
  return (
    <details className="t-chapter" open={force === null ? (running || undefined) : force}>
      <summary>
        <span>{title || "（无章节）"}</span>
        <Bar pct={items.reduce((n, v) => n + vpct(v), 0) / items.length} active={running} />
        <span className="count">{done}/{items.length}</span>
      </summary>
      {children}
    </details>
  );
}

const NO_NOTE_MD = `> **还没有笔记。** 转写已完成，但生成笔记需要在 \`.env\` 里配置 \`ANTHROPIC_API_KEY\`，
> 然后对该视频点 **Retry**（会复用缓存，不会重新转写）。逐字稿请看 **Transcript** 标签。`;

function NoteView({ video, onClose }) {
  const [tab, setTab] = useState(video.note_md ? "note" : "transcript");
  // Notes reference screenshots as frames/f-0001.jpg; point them at the API
  const md = tab === "note"
    ? (video.note_md || NO_NOTE_MD).replaceAll("](frames/", `](/api/videos/${video.id}/frames/`)
    : video.transcript_md;
  return (
    <div className="overlay" onClick={onClose}>
      <div className="sheet" onClick={(e) => e.stopPropagation()}>
        <div className="sheet-head">
          <div className="tabs">
            <button className={tab === "note" ? "on" : ""} onClick={() => setTab("note")}>
              Note{!video.note_md && " (none)"}
            </button>
            <button className={tab === "transcript" ? "on" : ""} onClick={() => setTab("transcript")}>Transcript</button>
          </div>
          <button className="ghost" onClick={onClose}>Close</button>
        </div>
        <article dangerouslySetInnerHTML={{ __html: renderMd(md || "*empty*") }} />
      </div>
    </div>
  );
}

// "# 课程 / ## 章 / ### 讲" markdown -> { title, chapters: [{ title, lectures: [{ title, body }] }] }
function parseCourse(md) {
  const course = { title: "", chapters: [] };
  let ch = null, lec = null;
  const buf = [];
  const flush = () => { if (lec) lec.body = buf.join("\n").trim(); buf.length = 0; };
  for (const line of md.split("\n")) {
    if (/^# /.test(line)) { course.title = line.slice(2).trim(); continue; }
    if (/^## /.test(line)) { flush(); lec = null; ch = { title: line.slice(3).trim(), lectures: [] }; course.chapters.push(ch); continue; }
    if (/^### /.test(line) && ch) { flush(); lec = { title: line.slice(4).trim(), body: "" }; ch.lectures.push(lec); continue; }
    if (lec) buf.push(line);
  }
  flush();
  return course;
}

function Lecture({ lec, forceOpen }) {
  const [open, setOpen] = useState(false);
  const shown = forceOpen !== null ? forceOpen : open;
  return (
    <details className="t-lec" open={shown} onToggle={(e) => setOpen(e.target.open)}>
      <summary>{lec.title}</summary>
      {shown && <article dangerouslySetInnerHTML={{ __html: renderMd(lec.body) }} />}
    </details>
  );
}

function CourseTree({ course, forceOpen }) {
  return (
    <>
      {course.chapters.map((ch) => (
        <details key={ch.title} className="t-chapter" open={forceOpen === null ? undefined : forceOpen}>
          <summary>
            <span>{ch.title}</span>
            <span className="count">{ch.lectures.length} 讲</span>
          </summary>
          {ch.lectures.map((lec) => <Lecture key={lec.title} lec={lec} forceOpen={forceOpen} />)}
        </details>
      ))}
    </>
  );
}

// ---- bookshelf ------------------------------------------------------------
const PALETTES = [   // [cover colour, ink colour] - dark and light covers, all with readable contrast
  ["#16324f", "#e9b44c"], ["#e9e2d0", "#7a2e2e"], ["#1d3b34", "#d9e4a3"], ["#c8553d", "#fbf1dc"],
  ["#2f2a4f", "#a5d8dd"], ["#f1d9a7", "#3d2c1f"], ["#3b1f2b", "#f2a65a"], ["#9db7a1", "#14302a"],
  ["#0f3d3e", "#f4a9a0"], ["#d6dbe6", "#1f2d5c"], ["#4a1c1c", "#f0d9a8"], ["#e7a8a0", "#3a1b2e"],
];
const hashOf = (str) => [...str].reduce((h, ch) => (h * 31 + ch.codePointAt(0)) >>> 0, 7);

// Each book keeps its colour as the shelf grows: start at the name's hash, step past colours already taken.
function assignPalettes(names) {
  const taken = new Set(), out = {};
  for (const n of [...names].sort()) {
    let i = hashOf(n) % PALETTES.length;
    for (let k = 0; k < PALETTES.length && taken.has(i); k++) i = (i + 1) % PALETTES.length;
    taken.add(i); out[n] = i;
  }
  return out;
}

function BookCover({ book, pal }) {
  const h = hashOf(book.name);
  const [bg, fg] = PALETTES[pal ?? h % PALETTES.length];
  const motif = (h >>> 3) % 3;                             // 0 rings, 1 stripes, 2 grid
  const art = [
    `radial-gradient(circle at 78% 22%, ${fg}33 0% 14%, transparent 14.5%), radial-gradient(circle at 78% 22%, ${fg}22 0% 26%, transparent 26.5%), radial-gradient(circle at 78% 22%, ${fg}14 0% 40%, transparent 40.5%)`,
    `repeating-linear-gradient(135deg, ${fg}1f 0 2px, transparent 2px 14px)`,
    `linear-gradient(${fg}1a 1px, transparent 1px) 0 0 / 22px 22px, linear-gradient(90deg, ${fg}1a 1px, transparent 1px) 0 0 / 22px 22px`,
  ][motif];
  if (book.cover) {
    return <div className="cover cover-img"><img alt={book.name} src={`/api/courses/${encodeURIComponent(book.name)}/cover`} /></div>;
  }
  return (
    <div className="cover" style={{ background: `${art}, linear-gradient(160deg, ${bg}, ${bg}dd 60%, #000000aa)`, color: fg }}>
      <span className="cover-kicker">学习笔记</span>
      <span className="cover-title">{book.name}</span>
      <span className="cover-rule" style={{ background: fg }} />
      <span className="cover-sub">{book.lectures} 讲 · {book.chapters} 章</span>
    </div>
  );
}

function Shelf({ books, onOpen }) {
  const sorted = [...books].sort((a, b) => courseRank(a.name) - courseRank(b.name) || a.name.localeCompare(b.name, "zh"));
  const pals = assignPalettes(books.map((b) => b.name));
  return (
    <div className="shelf">
      {sorted.map((b) => (
        <button key={b.name} className="book" onClick={() => onOpen(b.name)} title={b.name}>
          <BookCover book={b} pal={pals[b.name]} />
          <span className="book-name">{b.name}</span>
          {b.active > 0 && (
            <span className="book-prog">
              <Bar pct={(b.transcribed / Math.max(b.lectures, 1)) * 100} active />
              <span>转写中 {b.transcribed}/{b.lectures}</span>
            </span>
          )}
          <span className="book-meta">
            {b.lectures} 讲{b.with_notes < b.lectures && ` · ${b.with_notes} 篇有笔记`}
            {b.condensed && " · 精简版"}
          </span>
        </button>
      ))}
      {sorted.length === 0 && <p className="empty">书架是空的：在"视频任务"里导入一个文件夹，每个顶层文件夹会自动成为一本书。</p>}
    </div>
  );
}

function BookView({ name, meta, onBack }) {
  const [course, setCourse] = useState(null);
  const [force, setForce] = useState(null);
  const [query, setQuery] = useState("");

  useEffect(() => {
    setCourse(null);
    fetch(`/api/courses/${encodeURIComponent(name)}`, { cache: "no-cache" })
      .then((r) => r.text()).then((md) => setCourse(parseCourse(md))).catch(() => setCourse({ chapters: [] }));
  }, [name]);

  const q = query.trim().toLowerCase();
  const view = !course ? null : !q ? course : {
    ...course,
    chapters: course.chapters
      .map((ch) => ({ ...ch, lectures: ch.lectures.filter((l) => (l.title + l.body).toLowerCase().includes(q)) }))
      .filter((ch) => ch.lectures.length),
  };

  return (
    <section className="book-view">
      <div className="book-head">
        <button className="ghost" onClick={onBack}>← 书架</button>
        <div className="book-head-title">
          <h2>{name}</h2>
          <span className="count">{meta ? `${meta.chapters} 章 · ${meta.lectures} 讲` : ""}</span>
        </div>
        <a className="dl" href={`/api/courses/${encodeURIComponent(name)}?download=true`}>下载 .md</a>
      </div>
      <div className="tree-bar">
        <input id="tree-search" type="search" placeholder="在这本书里搜索讲标题或内容…" value={query}
               onChange={(e) => { setQuery(e.target.value); setForce(null); }} />
        <button className="ghost" onClick={() => setForce(true)}>展开全部</button>
        <button className="ghost" onClick={() => setForce(false)}>收起全部</button>
      </div>
      {!view && <p className="empty">加载中…</p>}
      {view && view.chapters.length === 0 && <p className="empty">{q ? "没有匹配的讲。" : "这本书还没有内容。"}</p>}
      {view && <CourseTree course={view} forceOpen={q ? true : force} />}
    </section>
  );
}

function CourseNotes() {
  const [books, setBooks] = useState(null);
  const [open, setOpen] = useState(() => {
    try { return localStorage.getItem("book") || null; } catch { return null; }
  });
  const pick = (n) => { setOpen(n); try { n ? localStorage.setItem("book", n) : localStorage.removeItem("book"); } catch { /* ignore */ } };

  useEffect(() => { api("/courses").then(setBooks).catch(() => setBooks([])); }, []);
  if (!books) return <p className="empty">加载中…</p>;
  const meta = books.find((b) => b.name === open);
  if (open && meta) return <BookView name={open} meta={meta} onBack={() => pick(null)} />;
  return <Shelf books={books} onOpen={pick} />;
}

function GlobalProgress({ videos: all }) {
  const live = all.filter((v) => v.status === "queued" || v.status === "processing");
  if (live.length === 0) return null;
  // the current batch = everything imported together with the earliest unfinished video
  const t0 = Math.min(...live.map((v) => Date.parse(v.created_at)));
  const videos = all.filter((v) => Date.parse(v.created_at) >= t0 - 60_000);
  const done = videos.filter((v) => v.status === "done").length;
  const running = videos.filter((v) => v.status === "processing");
  const pct = videos.reduce((n, v) => n + vpct(v), 0) / Math.max(videos.length, 1);
  return (
    <div className="global-prog">
      <div className="gp-top">
        <strong>转写进行中</strong>
        <span>{done}/{videos.length} 已完成 · {running.length} 个处理中 · {live.length - running.length} 个排队</span>
        <span className="gp-pct">{pct.toFixed(1)}%</span>
      </div>
      <Bar pct={pct} active className="big" />
      <div className="gp-now">
        {running.slice(0, 4).map((v) => (
          <span key={v.id} title={v.stage}>▸ {(v.title || "").replace(/^\d+_/, "").slice(0, 34)} · {v.progress}%</span>
        ))}
      </div>
    </div>
  );
}

export default function App() {
  const [videos, setVideos] = useState([]);
  const [open, setOpen] = useState(null);
  const [view, setView] = useState(() => {
    try { return localStorage.getItem("view2") || "courses"; } catch { return "courses"; }
  });
  const pick = (v) => { setView(v); try { localStorage.setItem("view2", v); } catch { /* ignore */ } };
  const [vforce, setVforce] = useState(null);   // expand/collapse all in the task tree

  const refresh = useCallback(async () => {
    try { setVideos(await api("/videos")); } catch { /* backend starting up */ }
  }, []);

  useEffect(() => {
    refresh();
    const t = setInterval(refresh, POLL_MS);
    return () => clearInterval(t);
  }, [refresh]);

  const openNote = async (id) => setOpen(await api(`/videos/${id}`));
  const retry = async (id) => { await api(`/videos/${id}/retry`, { method: "POST" }); refresh(); };
  const del = async (id) => { await api(`/videos/${id}`, { method: "DELETE" }); refresh(); };

  return (
    <main>
      <header>
        <h1>vconvert</h1>
        <p>Video → transcript → knowledge note. Drop a file or paste a URL; three run in parallel.</p>
      </header>
      <GlobalProgress videos={videos} />
      <nav className="views">
        <button className={view === "courses" ? "on" : ""} onClick={() => pick("courses")}>书架</button>
        <button className={view === "videos" ? "on" : ""} onClick={() => pick("videos")}>视频任务</button>
      </nav>
      {view === "courses" && <CourseNotes />}
      {view === "videos" && <>
      <UploadForm onQueued={refresh} />
      <ImportForm onQueued={refresh} />
      {videos.length === 0 && <p className="empty">Nothing yet — upload a video or import a folder.</p>}
      {videos.length > 0 && (
        <div className="tree-bar">
          <button className="ghost" onClick={() => setVforce(true)}>展开全部</button>
          <button className="ghost" onClick={() => setVforce(false)}>收起全部</button>
        </div>
      )}
      {groupByCourse(videos).map(([course, chapters]) => (
        <Course key={course} course={course} chapters={chapters} force={vforce}>
          {chapters.map(([chapter, items]) => (
            <Chapter key={chapter} title={chapter} items={items} force={vforce}>
              {items.map((v) => (
                <VideoRow key={v.id} v={v} onOpen={openNote} onRetry={retry} onDelete={del} />
              ))}
            </Chapter>
          ))}
        </Course>
      ))}
      </>}
      {open && <NoteView video={open} onClose={() => setOpen(null)} />}
    </main>
  );
}

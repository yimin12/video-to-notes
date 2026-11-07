# 设计：从 YouTube 链接直接生成知识笔记

_2026-10-18 · 基于现有 vconvert 流水线_

> **实施状态（2026-10-18 晚）**：M1、M2、M4 已完成并用 https://www.youtube.com/watch?v=wPYuRwz6Mcc 端到端验证；M3 做了简化版（URL 框直接入队并显示标题/预计耗时，没有确认卡片）；M5 的播放列表与 cookies 已实现，频道导入未做。
> 代码：`src/vconvert/youtube.py`、`server/api.py`（`/api/youtube`、`/api/youtube/preview`）、`server/tasks.py`（`download_video`）、`frames.py`（章节截帧 `add_frames_at`）、skill 的 `youtube` 子命令。测试 `tests/test_youtube.py`。
> 验证中学到的两点：① yt-dlp 太旧会在下载中途报 403，`brew upgrade yt-dlp` 后正常；② 白板讲解类视频画面渐变，场景检测只抓到 1 帧，因此按章节末尾和每 120 秒补截帧（见 3.5）。

## 1. 目标

给一个 YouTube 链接（单个视频或播放列表），系统自动：抓取视频 → 转文字 → 截帧 → 按 NOTE_GUIDE 写笔记（含一句话总结）→ 出现在书架上，并能用 `tools/mkbook.py` 编成 PDF。用法要和现在"导入文件夹"一样简单：

```
/convert-vedio https://www.youtube.com/playlist?list=PL…
```

## 2. 现状：已经有一半

| 环节 | 现状 | 结论 |
|---|---|---|
| 前端 URL 输入框 | 有（`App.jsx` 第 72 行），POST `/api/videos` 的 `url` 字段 | 可复用 |
| 下载 | `ingest.download()` 用 yt-dlp 拉 ≤720p 到 `.cache/<sha(url)>/source.*` | 可用，但位置不对（见 3.1） |
| 转文字 / 截帧 | 对 URL 和本地文件一视同仁 | 不用改 |
| 写笔记 | 没有 API key 时由 convert-vedio skill 的子代理写；skill 的 `status`/`prepare` 只认**本地文件路径** | **URL 视频永远得不到笔记**，这是最大的缺口 |
| 书架 | 只展示 `folder != ""` 的视频；URL 视频 folder 为空 | URL 视频不上架 |
| 标题 | 入库时 `title = url`，worker 跑完才改 | 列表里先显示一串 URL |
| 去重 | 缓存键是 URL 字符串的 hash | `youtu.be/x`、`?t=30`、播放列表参数都算不同视频 |
| 播放列表 / 字幕 / 章节 | 无 | 需要新增 |

## 3. 核心设计决定

### 3.1 把"YouTube 导入"做成"先下载进 input 目录，再走文件夹导入"

不给 URL 视频单独做一条流水线。下载完成后把文件放到

```
<VC_INPUT_DIR>/YouTube/<频道名 或 播放列表名>/<NN_标题>.mp4
```

然后调用现有的 `import_folder` 逻辑入库（`source` = 本地路径，`folder` = `YouTube/<…>`）。好处：

- skill 的 `status` / `prepare` / `load`、书架分组、`mkbook.py`、缓存按内容 hash 去重，**全部不用改**；
- 一个播放列表自然成为一本书（顶层目录 = 书名），视频顺序用 `NN_` 前缀保持；
- 以后视频被 YouTube 下架也不影响已有笔记和重跑。

下载目录里同时写一个 `source.json`（原始 URL、视频 id、频道、上传日期、时长、章节、字幕文件名），作为溯源和去重依据。

### 3.2 字幕优先，Whisper 兜底

yt-dlp 能拿到两种字幕：作者上传的（manual）和 YouTube 自动生成的（auto）。规则：

- 有作者上传的字幕（zh / en 任一）→ 存成 `<NN_标题>.<lang>.vtt`，转成 `transcript.md`，**跳过 Whisper**。NOTE_GUIDE 已规定"视频旁有官方文字稿以它为准"，这正好接上。
- 只有自动字幕 → 仍跑 Whisper medium（本地质量更稳），自动字幕只作为参考文件存下来。
- 参数 `transcript=auto|subs|whisper` 可强制。

一小时视频用字幕大约 10 秒，用 Whisper 约 17 分钟，所以这一条对播放列表最值钱。

### 3.3 章节写进 transcript.md

yt-dlp 的 `chapters` 字段（作者在简介里标的时间点）转成 transcript.md 里的 `## 章节名` 标题，并写进 prepare 生成的提示词。子代理分 `###` 小节时直接有骨架可用。

### 3.5 章节截帧补充场景检测

白板、屏幕录制这类视频画面是一笔一笔加上去的，相邻两秒的差异永远到不了场景检测阈值，整段视频只会留下最后一帧。有章节信息时额外在每个章节结束前 1 秒截一帧（画完的图），章节超过 4 分钟再每 120 秒截一帧（画到一半的图），和检测到的帧合并后一起进联络表。

### 3.4 下载和转写分开排队

新建 RQ 队列 `downloads`，固定 1～2 个 worker；下载完成后再把视频 id 投到现有的 `videos` 队列。原因：4 个 Whisper worker 同时下载会触发 YouTube 限流，而且下载是网络瓶颈、转写是 CPU 瓶颈，分开才能都跑满。

## 4. 模块与接口

### 4.1 `src/vconvert/youtube.py`（新）

```python
canonical(url) -> str                 # 任何形式 → https://www.youtube.com/watch?v=<id>；播放列表 → …/playlist?list=<id>
resolve(url) -> Source                # yt-dlp --dump-single-json --flat-playlist：
                                      #   kind: video|playlist, id, title, channel, entries[], duration, has_manual_subs
plan_entries(src) -> list[Entry]      # folder 名、NN_标题 文件名、目标路径、是否已存在
download(entry, dest, max_height=720, on_progress) -> Path
                                      # -f "bv*[height<=720]+ba/b[height<=720]" --merge-output-format mp4
                                      # --write-subs --sub-langs "zh.*,en.*" --write-auto-subs
                                      # --progress-template 解析百分比；cookies 见 6
subs_to_transcript(vtt_path, title, chapters) -> str   # 合并重复行、去掉时间戳格式化成现有 transcript.md 的样子
```

### 4.2 API（`server/api.py`）

| 方法 | 作用 |
|---|---|
| `GET /api/youtube/preview?url=` | 返回标题、视频数、总时长、字幕情况、**预计转写时间**（分钟 ÷ 3.5）、哪些已存在。前端确认前展示。 |
| `POST /api/youtube` `{url, folder?, transcript?, max_height?}` | 解析 → 为每个条目建 `Video(status="downloading", source=目标路径, folder=…, title=NN_标题, origin_url=…)` → 入 `downloads` 队列。返回 `{queued, skipped_existing, folder}`。 |
| 现有 `POST /api/videos` 的 `url` 分支 | 改为内部转调 `POST /api/youtube`，保持旧前端可用。 |

`Video` 表加两列：`origin_url`（规范化后的 URL，去重用）和 `download_progress`。`status` 多一个值 `downloading`。

### 4.3 Worker（`server/tasks.py`）

```
download_video(video_id):
    resolve 已缓存的 Entry → youtube.download(...) → 写 source.json、字幕
    若有作者字幕：直接写 transcript.md，标记 meta["transcript_source"]="subs"
    status = "queued" → enqueue process_video(video_id)
process_video:
    若 meta["transcript_source"]=="subs" 跳过 transcribe_all，其余不变
```

失败分类写进 `error`，前端按类型给提示：`需要登录/人机验证`、`私有或已删除`、`地区限制`、`直播不支持`、`磁盘不足`。

### 4.4 前端（`App.jsx`）

- URL 框改名"YouTube 链接（视频或播放列表）"，输入后先调 preview，显示卡片：标题、N 个视频、总时长、预计耗时、"已有 3 个会跳过"，再点"开始"。
- 进度条新增 `下载中 35%` 阶段（0～10%），其余沿用。
- 书架无需改：下载后自动出现在 `YouTube/<播放列表名>` 这本书里。

### 4.5 CLI 与 skill

- `vconvert run <url>`：改为先 `youtube.download` 到 `input/YouTube/…`，再按本地文件处理（行为和 UI 一致）。
- `/convert-vedio <url>`：`status` 识别 URL → 调 preview，把"预计耗时"告诉用户（超过 2 小时先问）→ `POST /api/youtube` → 之后把 `<VC_INPUT_DIR>/YouTube/<folder>` 当作输入路径继续原有循环。`core.classify` 把 `downloading` 归入 `running`。

## 5. 数据流（播放列表为例）

```
URL ──resolve──▶ 12 个条目 ──建 Video(downloading)──▶ downloads 队列（2 并发）
   ──下载到 input/YouTube/<列表名>/01_….mp4 + .vtt + source.json
   ──有作者字幕? ──是──▶ transcript.md 直接生成 ──▶ videos 队列：只截帧
                └─否──▶ videos 队列：Whisper + 截帧
   ──done, has_note=false ──▶ /convert-vedio 循环：prepare → 子代理按 NOTE_GUIDE 写 note.md → load
   ──书架自动出现《<列表名>》；python3 tools/mkbook.py 可编 PDF
```

## 6. 边界情况

- **人机验证 / 会员视频**：环境变量 `YTDLP_COOKIES_FROM_BROWSER=chrome` 时加 `--cookies-from-browser`；Docker 里改用挂载的 `cookies.txt`。错误信息里直接告诉用户设置方法。
- **限流**：`--sleep-interval 2 --max-sleep-interval 6 --retries 10`，并发固定 2。
- **去重**：同一视频 id 已在库（`origin_url`）→ 跳过；同一文件内容（缓存 hash）→ 转写秒回。
- **超长视频**（> 3 小时）和**直播**：preview 阶段标出，直播拒绝。
- **文件名**：标题里的 `/ : ? *` 等替换成 `_`，截到 80 字符；`NN_` 用播放列表序号，单个视频用上传日期 `YYYYMMDD_`。
- **磁盘**：下载前检查目标盘剩余空间 ≥ 预计大小 × 1.5（720p 约 0.5 GB/小时）。
- **合规**：只用于个人学习笔记，不对外分发视频文件；文档里写明。

## 7. 测试

- 单元：`canonical()` 各种 URL 形式；`plan_entries()` 命名与去重；`subs_to_transcript()` 把 VTT（含重叠行）转成和现有 transcript.md 一样的分段格式；进度解析。
- 集成（标 `network`，CI 默认跳过）：下载一条 30 秒的 CC 视频，走完整流水线，断言 transcript.md、frames、书架接口都出现。
- skill：`test_core.py` 加 `downloading` 状态归类。

## 8. 实施顺序

| 里程碑 | 内容 | 预估 |
|---|---|---|
| M1 | `youtube.py`（resolve / canonical / download 到 input）+ `POST /api/youtube` + `downloads` 队列；单视频可走通 | 半天 |
| M2 | 作者字幕直接当 transcript + 章节标题；跳过 Whisper | 2 小时 |
| M3 | 前端 preview 卡片 + 下载进度；`/api/videos` 的 url 分支转调 | 2 小时 |
| M4 | skill 支持 URL 输入（status / classify / 提示耗时） | 1 小时 |
| M5 | 播放列表与频道、cookies、限流、错误分类 | 半天 |

M1 + M4 做完就能用 `/convert-vedio <url>` 从头到尾跑出带截图和一句话总结的笔记。

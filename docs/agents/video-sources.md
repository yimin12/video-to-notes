# 三个平台的导入路线

先检查本机 `yt-dlp --version` 和 `yt-dlp --list-extractors`。编写本流程时，本机确有 `youtube`、`BiliBili`、`XiaoHongShu` extractor；这只是工具能力清单，不代表每个链接都能下载。无需用户提供新链接来安装 agent。

收到分享文本时提取实际 HTTP(S) URL；保留小红书 URL 的签名查询参数。先做元数据检查，遇到登录/验证/不可用即记录真实错误。用户已有 Cookie 配置时可按其授权使用，不把 Cookie 内容写进任何产物。遇到两次相同错误停止该项；记录所需登录或本地文件作为可继续条件。

## YouTube：优先现有导入器

现有 helper 的 `youtube <url>` 调用 `/api/youtube`，处理视频/播放列表，下载后接入本地任务并使用可用字幕。先检查服务；未启动时用 helper `services`。

单视频和播放列表的含义以用户请求为准。现有 canonical 会把带播放列表参数的单视频链接仍作为单视频；明确要求整个列表时应使用真正的 playlist URL。

```python
import json
import subprocess
from pathlib import Path

helper = Path.home() / '.claude/skills/convert-vedio/scripts/convert_vedio.py'
# url 是本次用户输入的 URL；subprocess 列表传参，不拼 shell 字符串。
result = subprocess.run(['python3', str(helper), 'youtube', url],
                        check=True, capture_output=True, text=True)
record = json.loads(result.stdout)
# 检查 record 的 input/任务信息；使用它返回的真实目录继续 status。
```

原作者字幕、原语言自动字幕、Whisper 转写要分别标注。当前工具究竟选了哪种，以任务/cache 元数据为准，不凭“下载了字幕”推断已使用。

## Bilibili / 小红书：下载到本地，再走文件导入

现有 `/api/youtube` 只面向 YouTube，其他平台不要发送到这个接口。用本机 yt-dlp 下载指定视频，检查本地文件后，调用 `/api/import` 与 helper 的本地路径流程。

默认单个链接只处理指定视频；用户明确要求分 P/合集时先列元数据再处理所需条目。图文帖没有视频时，按图文材料整理或报告类型，不将图片冒充视频。

以下是单视频命令构造示例；变量由 agent 从当前请求与实际路径填写：

```python
import json
import os
import subprocess
from pathlib import Path

# root 为用户选择的可写输入目录；platform 为 Bilibili 或 Xiaohongshu。
dest = Path(root) / platform
cookie_args = []
if os.environ.get('YTDLP_COOKIES_FILE'):
    cookie_args = ['--cookies', os.environ['YTDLP_COOKIES_FILE']]
elif os.environ.get('YTDLP_COOKIES_FROM_BROWSER'):
    cookie_args = ['--cookies-from-browser', os.environ['YTDLP_COOKIES_FROM_BROWSER']]
base = ['yt-dlp', '--ignore-config', '--no-playlist', *cookie_args]
meta = json.loads(subprocess.run(
    [*base, '--dump-single-json', '--skip-download', '--', url],
    check=True, capture_output=True, text=True, timeout=180).stdout)
# 只在元数据解析成功、输入目录可写后开始下载。
dest.mkdir(parents=True, exist_ok=True)
subprocess.run([
    *base, '--continue', '--no-overwrites',
    # Bilibili 的 CDN 对整段下载返回 HTTP 567，分段请求（Range）则正常；不是登录问题
    '--http-chunk-size', '5M',
    '-f', 'bv*[height<=720]+ba/b[height<=720]/b',
    '--merge-output-format', 'mp4',
    '--write-info-json', '--write-subs',
    '--sub-langs', 'zh.*,en.*', '--sub-format', 'vtt/best',
    '-o', str(dest / '%(id)s' / '%(id)s.%(ext)s'),
    '--', url,
], check=True)
```

遇到 `HTTP Error 567` 先确认带了 `--http-chunk-size`：这是 Bilibili CDN 拒绝整段下载，不需要登录（2026-11-06 验证）。只有元数据或字幕明确提示要登录时才考虑 Cookie。

视频 ID 子目录防止同名覆盖；确认音轨可读，并用 ffprobe 检查时长。目录已存在时复用文件，不强制清空。`info.json` 是工具元数据，不直接外发；另写最小 `sources.json`，只保存标题、平台、ID、访问所需以外的来源 URL、获取日期和本地文件路径。签名参数只在本机原始输入保留，分享版来源应移除鉴权参数。

下载的字幕作为独立来源材料保留。现有普通文件导入不会自动采用旁边的 VTT：生成笔记时显式读取并优先核对原作者字幕；原始转写若仍来自 Whisper，保留该标记，不声称管线使用了字幕。仅需字幕整理时可直接从可读字幕产出笔记，不启动不必要的音频转写。

## 验证与失败报告

下载结束检查指定 ID 子目录里实际的媒体文件；`.part`、元数据或字幕不能算下载成功。使用 `/api/import` 的返回值统计 queued/skipped；状态为 running 时交付进度而不是成功摘要。URL 调用失败后可继续处理已获得的其他材料，失败来源保留在清单。

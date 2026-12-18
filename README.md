# 音频下载器

[English](README.en.md) · 简体中文

一个跑在本机、用浏览器操作的音频工具：从 B站 / 网易云 / YouTube / 抖音 下载音频，自动分析 **BPM 与调式（Camelot）**，并写入 ID3 标签。面向 DJ 选曲和音乐整理。

—— 本机运行、浏览器操作，没有桌面程序，也不用装任何东西。

## 功能

- **多站点下载**：B站、网易云音乐、YouTube、抖音；音频存 MP3 / WAV，**视频存 MP4**（h264 + aac，通用性好）
- **BPM + 调式分析**：采用 [Essentia](https://essentia.upf.edu/) 官方分析引擎（RhythmExtractor2013 + KeyExtractor/edma），输出 BPM、调式、Camelot 编号
- **拖拽分析**：把本地音频拖进窗口即可测 BPM/调式，不下载也能用
- **ID3 标签**：自动写入标题、歌手、BPM、调式、封面
- **片段截取**：拖动滑块选一段再下载
- **Cookies 自动获取**：点击「自动获取」登录一次即可，不用装浏览器扩展；也支持手动上传

## 启动

本工具是**本地网页版**：服务跑在你自己的机器上，用浏览器操作界面。
不需要安装任何东西，也没有桌面程序。

```bash
pip install -r requirements.txt
python app.py --open        # 起服务 + 自动打开浏览器
```

浏览器访问 `http://127.0.0.1:8000`。

### 想要双击启动

打一个 8MB 的启动器（不是完整程序，只负责起服务 + 开浏览器）：

```bash
pyinstaller --noconfirm --onefile --windowed \
  --name "打开音频下载器" --icon app.ico launcher_gui.py
```

双击它即可。服务已经在跑的话，只会把浏览器打开，不会重复启动。

## 从源码运行

需要 Python 3.11+（建议 3.13）：

```bash
git clone https://github.com/gjh66699/audio-downloader.git
cd audio-downloader
pip install -r requirements.txt
python app.py --open
```

浏览器会自动打开 `http://127.0.0.1:8000`。

### 依赖说明

| 依赖 | 用途 |
|---|---|
| Flask + waitress | 本地 Web 服务 |
| yt-dlp | 多站点解析下载 |
| imageio-ffmpeg | 内置 FFmpeg |
| librosa / numpy / scipy | 备选分析引擎（Essentia 不可用时的兜底） |
| soundfile | 音频直读 |
| websocket-client | 自动获取 cookies 时与浏览器通信 |
| mutagen | 读写 ID3 标签 |

## 自己打包启动器

```bash
pip install pyinstaller
pyinstaller --noconfirm --onefile --windowed \
  --name "打开音频下载器" --icon app.ico launcher_gui.py
```

产物在 `dist/`。它只负责「起服务 + 开浏览器」，真正的下载/分析逻辑
跑在 `app.py` 里，所以体积只有 8MB 左右。

## Cookies 说明

YouTube 偶尔触发机器人验证，需要登录态。本工具提供两种方式：

1. **自动获取**（推荐）：点击界面上的「自动获取」，会弹出一个**独立的**浏览器窗口，登录 YouTube 后自动导出 cookies —— 不影响你正在用的浏览器，也不需要安装扩展。
2. **手动上传**：用浏览器扩展导出 Netscape 格式的 `cookies.txt` 后上传。

> ⚠️ `cookies.txt` 等同于账号凭证，**不要提交到 Git，也不要发给任何人**。本项目 `.gitignore` 已默认排除。

## 目录结构

```
app.py                  Web 服务 + 所有 API（入口，--open 自动开浏览器）
launcher_gui.py         双击启动器（8MB，起服务 + 开浏览器）
analyzer.py             BPM / 调式分析（Essentia 主 + librosa 兜底）
audio_downloader_mcp.py MCP Server（23 个工具，带 annotations）
cli.py                  命令行客户端（JSON 输出）
get_cookies.py          自动获取 cookies 脚本
tagger.py               ID3 标签读写
index.html              前端界面
start.bat               源码启动脚本
tools/mcp_install.py    通用 MCP 安装器（一条命令配到所有 agent）
tools/make_lnk.py       创建 Windows 快捷方式（COM 被拦时的替代方案）
docs/MCP-配置适配.md     各家 agent 的 MCP 格式对照与手动示例
tools/essentia/         Essentia 官方 Windows 二进制（BPM/调式分析）
tools/ffmpeg/           ffmpeg + ffprobe（需自行放入，见下文）
```

## 给 Agent 用：MCP 与命令行

除了图形界面，这个工具也能被 AI Agent 直接调用。

### MCP Server（推荐）

`audio_downloader_mcp.py` 是一个 stdio MCP server，共 **23 个工具**，
覆盖 web 界面的全部能力。每个工具都带 MCP annotations，
agent 能据此判断哪些操作需要先跟用户确认。

**只读（11 个，随便调）**

| 工具 | 作用 |
|---|---|
| `parse_link` | 解析链接：标题/时长/大小/站点，附带代理可用性 |
| `analyze_audio` | 分析 BPM / 调式 / Camelot（支持任意本地路径） |
| `list_library` | 列出已下载文件及 BPM/调式 |
| `get_tags` | 读 ID3 标签 |
| `get_queue` / `get_task_status` | 下载队列与任务进度 |
| `service_status` | 服务、引擎、ffmpeg、yt-dlp 版本 |
| `detect_proxy` | 探测可用代理并验证能否连通 YouTube |
| `play_file` / `reveal_file` / `open_download_folder` | 播放、定位文件、打开库目录 |

**写入（6 个）**

| 工具 | 作用 |
|---|---|
| `download_audio` | 下载为 MP3/WAV，内部等任务完成再返回；支持片段、码率、手动代理 |
| `download_batch` | 批量入队，串行下载不并发 |
| `export_file` | 把库内文件复制到指定位置 |
| `set_tags` | 写 ID3 标签（只改传入的字段） |
| `auto_cookies` / `upload_cookies` | 自动获取 / 手动上传 cookies |

**破坏性（6 个，调用前应先跟用户确认）**

| 工具 | 作用 |
|---|---|
| `delete_file` | 永久删除库内文件，不可恢复 |
| `rename_file` | 重命名，同名会覆盖 |
| `cancel_task` | 取消排队中的任务 |
| `clear_cookies` | 清除 cookies，之后需重新登录 |
| `update_ytdlp` | 联网更新 yt-dlp |
| `restart_service` | 重启服务，进行中的任务会中断 |

### 一条命令配到所有 agent

各家 agent 的 MCP 配置格式并不一致（根键 `mcpServers` / `servers`、
stdio 写 `type:"stdio"` / `transport:"stdio"` / `type:"local"`，
Codex 还用的是 TOML）。`tools/mcp_install.py` 用适配器表统一处理：

```bash
python tools/mcp_install.py list      # 看本机装了哪些 agent
python tools/mcp_install.py add \
    --name audio-downloader \
    --command "<python.exe 绝对路径>" \
    --args "<仓库目录>/audio_downloader_mcp.py"
```

会自动备份、幂等写入，只改自己那一个 key。
**各家格式对照表和手动配置示例见 [docs/MCP-配置适配.md](docs/MCP-配置适配.md)。**

服务没起时会自动拉起，不需要手动开程序。

### 命令行

```bash
python cli.py status                 # 服务状态
python cli.py info <url>             # 解析链接
python cli.py dl <url> --clip 0:10-0:40
python cli.py analyze <文件>         # 测 BPM + 调式
python cli.py ls
python cli.py cookies
```

全部输出 JSON，方便脚本或 Agent 解析。

## 依赖说明补充：ffmpeg 与 ffprobe

程序需要 **ffmpeg + ffprobe 两个程序**。`tools/ffmpeg/` 目录里应放：

```
tools/ffmpeg/ffmpeg.exe
tools/ffmpeg/ffprobe.exe
```

为什么不直接用 imageio-ffmpeg：它只提供 ffmpeg，**不含 ffprobe**。
处理 YouTube 的 webm/opus 音频时，yt-dlp 必须用 ffprobe 探测源编码，
缺了会报 `unable to obtain file audio codec with ffprobe` 直接失败。

获取方式：从 [BtbN/FFmpeg-Builds](https://github.com/BtbN/FFmpeg-Builds/releases)
下载 Windows LGPL 构建，解压后把 `bin/` 下的两个 exe 拷进 `tools/ffmpeg/`。

> 因为 ffprobe 单文件约 128MB，超过 GitHub 单文件限制，仓库不收录，需自行放入。

## 许可证

本项目代码采用 [MIT License](LICENSE)。

第三方组件各有自己的许可证，随程序分发的二进制请遵守其原始协议：

- [Essentia](https://essentia.upf.edu/) — AGPLv3
- [yt-dlp](https://github.com/yt-dlp/yt-dlp) — Unlicense
- [FFmpeg](https://ffmpeg.org/) — LGPL/GPL（取决于构建）
- [librosa](https://librosa.org/) — ISC

## 致谢

- Essentia / Music Technology Group, UPF —— BPM 与调式分析引擎
- yt-dlp —— 多站点解析
- librosa —— 备选分析引擎

# 音频下载器

[English](README.en.md) · 简体中文

一个 Windows 桌面小工具：从 B站 / 网易云 / YouTube / 抖音 下载音频，自动分析 **BPM 与调式（Camelot）**，并写入 ID3 标签。面向 DJ 选曲和音乐整理。

—— 不用装 Python、不用配环境，下载安装包双击即用。

## 功能

- **多站点下载**：B站、网易云音乐、YouTube、抖音
- **BPM + 调式分析**：采用 [Essentia](https://essentia.upf.edu/) 官方分析引擎（RhythmExtractor2013 + KeyExtractor/edma），输出 BPM、调式、Camelot 编号
- **拖拽分析**：把本地音频拖进窗口即可测 BPM/调式，不下载也能用
- **ID3 标签**：自动写入标题、歌手、BPM、调式、封面
- **片段截取**：拖动滑块选一段再下载
- **Cookies 自动获取**：点击「自动获取」登录一次即可，不用装浏览器扩展；也支持手动上传

## 下载与安装

到 [Releases](../../releases) 下载：

| 文件 | 说明 |
|---|---|
| `audio-downloader-setup-v1.0.1.exe` | **推荐**。单文件安装包（236MB），双击安装，自动建桌面/开始菜单快捷方式，可在「设置 → 应用」卸载 |
| `audio-downloader-portable-v1.0.1.zip` | 免安装版，解压到任意目录双击 `音频下载器.exe` |

安装到 `%LOCALAPPDATA%\Programs\音频下载器`，**不需要管理员权限**。

## 从源码运行

需要 Python 3.11+（建议 3.13）：

```bash
git clone https://github.com/gjh66699/audio-downloader.git
cd audio-downloader
pip install -r requirements.txt
python app.py
```

然后浏览器打开 `http://127.0.0.1:8000`。

或者运行桌面窗口版：

```bash
python desktop.py
```

### 依赖说明

| 依赖 | 用途 |
|---|---|
| Flask + waitress | 本地 Web 服务 |
| pywebview | 原生桌面窗口 |
| yt-dlp | 多站点解析下载 |
| imageio-ffmpeg | 内置 FFmpeg |
| librosa / numpy / scipy | 备选分析引擎（Essentia 不可用时的兜底） |
| soundfile | 音频直读 |
| websocket-client | 自动获取 cookies 时与浏览器通信 |
| mutagen | 读写 ID3 标签 |

## 自己打包

```bash
pip install pyinstaller
pyinstaller desktop.spec --noconfirm
python upx_pack.py          # 可选，压缩体积
```

生成的程序在 `dist/`（或按 spec 中配置的输出目录）。

### 网页版启动器（8MB，推荐）

```bash
pyinstaller --noconfirm --onefile --windowed \
  --name "打开音频下载器" --icon app.ico launcher_gui.py
```

双击产物即可：后台起服务 + 自动打开浏览器。

### 单文件安装包

`installer.py` 是自制的轻量安装向导（不依赖 Inno Setup / tkinter）：

```bash
# 1) 先把 release 目录打成 data.zip
#    内含：音频下载器.exe、_internal/、tools/、README.md
# 2) 打包安装程序（data.zip 会内嵌进去）
pyinstaller --noconfirm --onefile --windowed \
  --name "音频下载器_Setup" --add-data "data.zip;." installer.py
```

安装到 `%LOCALAPPDATA%\Programs\音频下载器`，不需要管理员权限，
自动建桌面/开始菜单快捷方式，并写卸载注册表项。
支持 `--silent` 静默安装（自动化部署用）。

> 也保留了 `installer.iss`（Inno Setup 脚本），装了
> [Inno Setup](https://jrsoftware.org/isinfo.php) 可以用 `ISCC.exe installer.iss` 出包。

## Cookies 说明

YouTube 偶尔触发机器人验证，需要登录态。本工具提供两种方式：

1. **自动获取**（推荐）：点击界面上的「自动获取」，会弹出一个**独立的**浏览器窗口，登录 YouTube 后自动导出 cookies —— 不影响你正在用的浏览器，也不需要安装扩展。
2. **手动上传**：用浏览器扩展导出 Netscape 格式的 `cookies.txt` 后上传。

> ⚠️ `cookies.txt` 等同于账号凭证，**不要提交到 Git，也不要发给任何人**。本项目 `.gitignore` 已默认排除。

## 目录结构

```
app.py                  Web 服务 + 所有 API（入口，--open 自动开浏览器）
desktop.py              桌面窗口封装
launcher_gui.py         网页版启动器（8MB，双击起服务 + 开浏览器）
analyzer.py             BPM / 调式分析（Essentia 主 + librosa 兜底）
audio_downloader_mcp.py MCP Server（23 个工具，带 annotations）
cli.py                  命令行客户端（JSON 输出）
get_cookies.py          自动获取 cookies 脚本
tagger.py               ID3 标签读写
index.html              前端界面
desktop.spec            PyInstaller 打包配置（桌面版）
installer.py            自制安装向导（单文件安装包）
installer.iss           Inno Setup 脚本（备选）
upx_pack.py             体积压缩脚本
tools/essentia/         Essentia 官方 Windows 二进制（BPM/调式分析）
tools/ffmpeg/           ffmpeg + ffprobe（需自行放入，见上文）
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

配置（`~/.workbuddy/mcp.json` 或等价位置）：

```json
"audio-downloader": {
  "type": "stdio",
  "command": "<python.exe 绝对路径>",
  "args": ["<仓库目录>/audio_downloader_mcp.py"]
}
```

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
- [pywebview](https://pywebview.flowrl.com/) — BSD

## 致谢

- Essentia / Music Technology Group, UPF —— BPM 与调式分析引擎
- yt-dlp —— 多站点解析
- librosa —— 备选分析引擎

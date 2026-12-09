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

到 [Releases](../../releases) 任选其一：

| 形式 | 文件 | 说明 |
|---|---|---|
| **绿色版**（推荐） | `音频下载器_1.0.1_绿色版.zip` | 解压到任意目录，双击 `音频下载器.exe` 即用。含 ffprobe，YouTube 可直接下载 |
| 安装版 | `audio-downloader-setup-v1.0.0.exe` | 旧版安装包（v1.0.0），不含 ffprobe，YouTube 可能失败 |

绿色版解压后建议双击 `创建桌面快捷方式.cmd` 生成桌面图标。

> 安装版 v1.0.1 暂未提供：打包需要 Inno Setup，当前构建环境无法安装。
> 想自己出安装包的话，装好 [Inno Setup](https://jrsoftware.org/isinfo.php) 后执行 `ISCC.exe installer.iss` 即可。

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

如需生成 Windows 安装包，安装 [Inno Setup 6](https://jrsoftware.org/isinfo.php) 后执行：

```bash
ISCC.exe installer.iss
```

产物在 `installer_output/音频下载器_Setup.exe`。

## Cookies 说明

YouTube 偶尔触发机器人验证，需要登录态。本工具提供两种方式：

1. **自动获取**（推荐）：点击界面上的「自动获取」，会弹出一个**独立的**浏览器窗口，登录 YouTube 后自动导出 cookies —— 不影响你正在用的浏览器，也不需要安装扩展。
2. **手动上传**：用浏览器扩展导出 Netscape 格式的 `cookies.txt` 后上传。

> ⚠️ `cookies.txt` 等同于账号凭证，**不要提交到 Git，也不要发给任何人**。本项目 `.gitignore` 已默认排除。

## 目录结构

```
app.py              Web 服务 + 所有 API
desktop.py          桌面窗口封装
analyzer.py         BPM / 调式分析（Essentia 主 + librosa 兜底）
get_cookies.py      自动获取 cookies 脚本
tagger.py           ID3 标签读写
index.html          前端界面
desktop.spec        PyInstaller 打包配置
installer.iss       Inno Setup 安装包脚本
upx_pack.py         体积压缩脚本
tools/essentia/     Essentia 官方 Windows 二进制（BPM/调式分析）
```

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

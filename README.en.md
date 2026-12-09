# Audio Downloader

English · [简体中文](README.md)

A small Windows desktop tool that downloads audio from **Bilibili / NetEase Cloud Music / YouTube / Douyin**, automatically analyzes **BPM and musical key (Camelot)**, and writes ID3 tags. Built for DJ track selection and music library organization.

No Python installation, no environment setup — just download the installer and double-click.

## Features

- **Multi-site downloading** — Bilibili, NetEase Cloud Music, YouTube, Douyin
- **BPM + key detection** — Powered by the official [Essentia](https://essentia.upf.edu/) engine (RhythmExtractor2013 + KeyExtractor/edma), outputs BPM, key, and Camelot code
- **Drag & drop analysis** — Drop a local audio file into the window to get BPM/key without downloading anything
- **ID3 tagging** — Automatically writes title, artist, BPM, key, and cover art
- **Clip selection** — Drag the slider to pick a segment before downloading
- **Automatic cookies** — Click "Auto" and sign in once; no browser extension needed. Manual upload is also supported.

## Download & Install

Pick one from [Releases](../../releases):

| File | Notes |
|---|---|
| `audio-downloader-setup-v1.0.1.exe` | **Recommended**. Single-file installer (236 MB). Creates desktop / Start-menu shortcuts; uninstall via Settings → Apps |
| `audio-downloader-portable-v1.0.1.zip` | Portable build — unzip anywhere and run `音频下载器.exe` |

Installs to `%LOCALAPPDATA%\Programs\音频下载器` — **no admin rights required**.

## Run from source

Requires Python 3.11+ (3.13 recommended):

```bash
git clone https://github.com/gjh66699/audio-downloader.git
cd audio-downloader
pip install -r requirements.txt
python app.py
```

Then open `http://127.0.0.1:8000` in a browser.

Or launch the native desktop window:

```bash
python desktop.py
```

### Dependencies

| Package | Purpose |
|---|---|
| Flask + waitress | Local web server |
| pywebview | Native desktop window |
| yt-dlp | Multi-site parsing and downloading |
| imageio-ffmpeg | Bundled FFmpeg |
| librosa / numpy / scipy | Fallback analysis engine (used when Essentia is unavailable) |
| soundfile | Direct audio decoding |
| websocket-client | Browser communication for automatic cookies |
| mutagen | ID3 tag reading/writing |

## Build your own

```bash
pip install pyinstaller
pyinstaller desktop.spec --noconfirm
python upx_pack.py          # optional, reduces size
```

The executable will be in `dist/` (or the output directory configured in the spec).

### Web-mode launcher (8 MB, recommended)

```bash
pyinstaller --noconfirm --onefile --windowed \
  --name "打开音频下载器" --icon app.ico launcher_gui.py
```

Double-click the result: starts the service in the background and opens the browser.

### Single-file installer

`installer.py` is a lightweight self-contained installer (no Inno Setup / tkinter needed):

```bash
# 1) Zip the release directory into data.zip
#    containing: 音频下载器.exe, _internal/, tools/, README.md
# 2) Build the installer (data.zip gets embedded)
pyinstaller --noconfirm --onefile --windowed \
  --name "音频下载器_Setup" --add-data "data.zip;." installer.py
```

Installs to `%LOCALAPPDATA%\Programs\音频下载器` with no admin rights,
creates desktop / Start-menu shortcuts, and writes the uninstall registry entry.
Supports `--silent` for automated deployment.

> `installer.iss` (Inno Setup script) is kept as an alternative:
> `ISCC.exe installer.iss` once [Inno Setup](https://jrsoftware.org/isinfo.php) is installed.

## About cookies

YouTube occasionally triggers bot verification, which requires a signed-in session. Two options are provided:

1. **Automatic** (recommended): Click "Auto" in the UI. A **separate** browser window opens — sign in there and cookies are exported automatically. Your regular browser is unaffected and no extension is needed.
2. **Manual upload**: Export a Netscape-format `cookies.txt` with a browser extension and upload it.

> ⚠️ `cookies.txt` is equivalent to your account credentials — **never commit it to Git or share it with anyone**. It is excluded by `.gitignore` by default.

## Project structure

```
app.py                  Web server and all API endpoints (entry, --open launches browser)
desktop.py              Native desktop window wrapper
launcher_gui.py         Web-mode launcher (8 MB, starts service + opens browser)
analyzer.py             BPM / key detection (Essentia primary + librosa fallback)
audio_downloader_mcp.py MCP Server (23 tools, annotated)
cli.py                  CLI client (JSON output)
get_cookies.py          Automatic cookie acquisition script
tagger.py               ID3 tag reading/writing
index.html              Frontend UI
desktop.spec            PyInstaller build config (desktop build)
installer.py            Self-contained installer wizard (single-file installer)
installer.iss           Inno Setup script (alternative)
upx_pack.py             Binary size reduction script
tools/essentia/         Official Essentia Windows binary (BPM/key analysis)
tools/ffmpeg/           ffmpeg + ffprobe (supply your own, see above)
```

## For AI Agents: MCP & CLI

Besides the GUI, this tool can be driven directly by AI agents.

### MCP Server (recommended)

`audio_downloader_mcp.py` is a stdio MCP server exposing **23 tools**,
covering everything the web UI can do. Every tool carries MCP annotations
so an agent knows which operations need user confirmation first.

**Read-only (11)**

| Tool | Purpose |
|---|---|
| `parse_link` | Resolve link: title / duration / size / site, plus proxy availability |
| `analyze_audio` | BPM / key / Camelot (accepts any local path) |
| `list_library` | List downloaded files with BPM/key |
| `get_tags` | Read ID3 tags |
| `get_queue` / `get_task_status` | Download queue and task progress |
| `service_status` | Service, engine, ffmpeg, yt-dlp version |
| `detect_proxy` | Probe proxies and verify YouTube reachability |
| `play_file` / `reveal_file` / `open_download_folder` | Play, locate file, open library folder |

**Write (6)**

| Tool | Purpose |
|---|---|
| `download_audio` | Download as MP3/WAV, waits for completion; supports clips, bitrate, manual proxy |
| `download_batch` | Enqueue many links, serial (no concurrency) |
| `export_file` | Copy a library file elsewhere |
| `set_tags` | Write ID3 tags (only the fields you pass) |
| `auto_cookies` / `upload_cookies` | Acquire / upload cookies |

**Destructive (6 — confirm with the user first)**

| Tool | Purpose |
|---|---|
| `delete_file` | Permanently delete a library file, unrecoverable |
| `rename_file` | Rename, overwrites on collision |
| `cancel_task` | Cancel a queued task |
| `clear_cookies` | Clear cookies, re-login required afterwards |
| `update_ytdlp` | Update yt-dlp over the network |
| `restart_service` | Restart the service, in-flight tasks are interrupted |

Config (e.g. `~/.workbuddy/mcp.json`):

```json
"audio-downloader": {
  "type": "stdio",
  "command": "<absolute path to python.exe>",
  "args": ["<repo>/audio_downloader_mcp.py"]
}
```

The service is started automatically if it is not running.

### CLI

```bash
python cli.py status
python cli.py info <url>
python cli.py dl <url> --clip 0:10-0:40
python cli.py analyze <file>
python cli.py ls
python cli.py cookies
```

All commands output JSON.

## Note on ffmpeg / ffprobe

The app needs **both** `ffmpeg` and `ffprobe`. Place them in `tools/ffmpeg/`:

```
tools/ffmpeg/ffmpeg.exe
tools/ffmpeg/ffprobe.exe
```

imageio-ffmpeg only ships `ffmpeg` — **no `ffprobe`**. For YouTube's webm/opus
audio, yt-dlp requires ffprobe to detect the source codec, otherwise it fails
with `unable to obtain file audio codec with ffprobe`.

Grab them from [BtbN/FFmpeg-Builds](https://github.com/BtbN/FFmpeg-Builds/releases)
(Windows LGPL build) and copy the two executables from `bin/`.

> ffprobe is ~128 MB, above GitHub's single-file limit, so the repo does not include it.

## License

The project code is released under the [MIT License](LICENSE).

Bundled third-party components keep their own licenses:

- [Essentia](https://essentia.upf.edu/) — AGPLv3
- [yt-dlp](https://github.com/yt-dlp/yt-dlp) — Unlicense
- [FFmpeg](https://ffmpeg.org/) — LGPL/GPL (depending on build)
- [librosa](https://librosa.org/) — ISC
- [pywebview](https://pywebview.flowrl.com/) — BSD

## Credits

- Essentia / Music Technology Group, UPF — BPM and key analysis engine
- yt-dlp — multi-site parsing
- librosa — fallback analysis engine

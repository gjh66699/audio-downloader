# Audio & Video Downloader

English · [简体中文](README.md)

A local web app that runs on your own machine and downloads audio from **Bilibili / NetEase Cloud Music / YouTube / Douyin**, automatically analyzes **BPM and musical key (Camelot)**, and writes ID3 tags. Built for DJ track selection and music library organization.

Runs locally, driven from your browser — no desktop app, nothing to install.

## Features

- **Multi-site downloading** — Bilibili, NetEase Cloud Music, YouTube, Douyin; saves audio as MP3 / WAV and **video as MP4** (h264 + aac for maximum compatibility)
- **BPM + key detection** — Powered by the official [Essentia](https://essentia.upf.edu/) engine (RhythmExtractor2013 + KeyExtractor/edma), outputs BPM, key, and Camelot code
- **Drag & drop analysis** — Drop a local audio file into the window to get BPM/key without downloading anything
- **ID3 tagging** — Automatically writes title, artist, BPM, key, and cover art
- **Clip selection** — Drag the slider to pick a segment before downloading
- **Automatic cookies** — Click "Auto" and sign in once; no browser extension needed. Manual upload is also supported.

## Quick start

This is a **local web app**: the service runs on your own machine and you
operate it through the browser. Nothing to install, no desktop program.

```bash
pip install -r requirements.txt
python app.py --open        # starts the service and opens the browser
```

Then visit `http://127.0.0.1:8000`.

### Prefer double-click?

Build an 8 MB launcher (not the full app — it only starts the service and
opens the browser):

```bash
pyinstaller --noconfirm --onefile --windowed \
  --name "打开音频下载器" --icon app.ico launcher_gui.py
```

Double-click it. If the service is already running it just opens the browser
without starting a second instance.

## Run from source

Requires Python 3.11+ (3.13 recommended):

```bash
git clone https://github.com/gjh66699/audio-downloader.git
cd audio-downloader
pip install -r requirements.txt
python app.py
```

Then open `http://127.0.0.1:8000` in a browser.

### Dependencies

| Package | Purpose |
|---|---|
| Flask + waitress | Local web server |
| yt-dlp | Multi-site parsing and downloading |
| imageio-ffmpeg | Bundled FFmpeg |
| librosa / numpy / scipy | Fallback analysis engine (used when Essentia is unavailable) |
| soundfile | Direct audio decoding |
| websocket-client | Browser communication for automatic cookies |
| mutagen | ID3 tag reading/writing |

## Build the launcher

```bash
pip install pyinstaller
pyinstaller --noconfirm --onefile --windowed \
  --name "打开音频下载器" --icon app.ico launcher_gui.py
```

The result is in `dist/`. It only handles "start service + open browser" —
the actual download/analysis logic lives in `app.py`, hence the ~8 MB size.

## About cookies

YouTube occasionally triggers bot verification, which requires a signed-in session. Two options are provided:

1. **Automatic** (recommended): Click "Auto" in the UI. A **separate** browser window opens — sign in there and cookies are exported automatically. Your regular browser is unaffected and no extension is needed.
2. **Manual upload**: Export a Netscape-format `cookies.txt` with a browser extension and upload it.

> ⚠️ `cookies.txt` is equivalent to your account credentials — **never commit it to Git or share it with anyone**. It is excluded by `.gitignore` by default.

## Project structure

```
app.py                  Web server and all API endpoints (entry, --open launches browser)
launcher_gui.py         Double-click launcher (8 MB, starts service + opens browser)
analyzer.py             BPM / key detection (Essentia primary + librosa fallback)
audio_downloader_mcp.py MCP Server (23 tools, annotated)
cli.py                  CLI client (JSON output)
get_cookies.py          Automatic cookie acquisition script
tagger.py               ID3 tag reading/writing
index.html              Frontend UI
start.bat               Source launch script
tools/mcp_install.py    Universal MCP installer (one command for every agent)
tools/make_lnk.py       Create Windows shortcuts (fallback when COM is blocked)
docs/MCP-配置适配.md      Agent MCP format matrix and manual examples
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

### Configure every agent with one command

Agent MCP config formats differ (root key `mcpServers` vs `servers`,
stdio written as `type:"stdio"` / `transport:"stdio"` / `type:"local"`,
Codex uses TOML). `tools/mcp_install.py` handles them via an adapter table:

```bash
python tools/mcp_install.py list      # which agents does this machine have
python tools/mcp_install.py add \
    --name audio-downloader \
    --command "<absolute path to python.exe>" \
    --args "<repo>/audio_downloader_mcp.py"
```

Backs up before writing, idempotent, only touches its own key.
**See [docs/MCP-配置适配.md](docs/MCP-配置适配.md) for the format matrix and manual examples.**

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

## Credits

- Essentia / Music Technology Group, UPF — BPM and key analysis engine
- yt-dlp — multi-site parsing
- librosa — fallback analysis engine

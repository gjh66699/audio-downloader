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

Pick either from [Releases](../../releases):

| Form | File | Notes |
|---|---|---|
| **Portable** (recommended) | `audio-downloader-1.0.1-portable.zip` | Unzip anywhere, run `音频下载器.exe`. Ships with ffprobe, YouTube works out of the box |
| Installer | `audio-downloader-setup-v1.0.0.exe` | Older installer (v1.0.0), no ffprobe — YouTube may fail |

> The v1.0.1 installer is not published: building it requires Inno Setup, which
> cannot be installed in the current build environment. To build one yourself,
> install [Inno Setup](https://jrsoftware.org/isinfo.php) then run `ISCC.exe installer.iss`.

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

To produce a Windows installer, install [Inno Setup 6](https://jrsoftware.org/isinfo.php) and run:

```bash
ISCC.exe installer.iss
```

The result is `installer_output/audio-downloader-setup-v1.0.0.exe`.

## About cookies

YouTube occasionally triggers bot verification, which requires a signed-in session. Two options are provided:

1. **Automatic** (recommended): Click "Auto" in the UI. A **separate** browser window opens — sign in there and cookies are exported automatically. Your regular browser is unaffected and no extension is needed.
2. **Manual upload**: Export a Netscape-format `cookies.txt` with a browser extension and upload it.

> ⚠️ `cookies.txt` is equivalent to your account credentials — **never commit it to Git or share it with anyone**. It is excluded by `.gitignore` by default.

## Project structure

```
app.py              Web server and all API endpoints
desktop.py          Native desktop window wrapper
analyzer.py         BPM / key detection (Essentia primary + librosa fallback)
get_cookies.py      Automatic cookie acquisition script
tagger.py           ID3 tag reading/writing
index.html          Frontend UI
desktop.spec        PyInstaller build config
installer.iss       Inno Setup installer script
upx_pack.py         Binary size reduction script
tools/essentia/     Official Essentia Windows binary (BPM/key analysis)
```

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

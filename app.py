#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
YouTube 音频本地下载器（个人本地使用）
粘贴链接 -> 选择 MP3/WAV -> 下载到 downloads/ 目录
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import urlparse

# 分析用的 librosa/numpy 走 BLAS 多线程，默认会吃满所有核，
# 和下载线程抢 CPU 导致下载变慢。这里限制到 2 线程（必须在 import numpy 之前设）。
# 宿主（WorkBuddy 桌面壳）会往 NODE_OPTIONS 里塞 --require=...node-language-shim.cjs。
# yt-dlp 启动 node 解 YouTube n 签名时带 --experimental-permission（默认拒绝一切文件读取），
# 这个注入的 --require 会让 node 直接 ERR_ACCESS_DENIED 退出 →
# 「n challenge solving failed」→ 带 cookies 时反而报 "The page needs to be reloaded."。
# 只摘掉带强加载开关的 NODE_OPTIONS，其它环境变量一律不动。
_nopt = os.environ.get("NODE_OPTIONS") or ""
if any(f in _nopt for f in ("--require", "--import", "--loader", "--experimental-loader")):
    os.environ.pop("NODE_OPTIONS", None)

os.environ.setdefault("OMP_NUM_THREADS", "2")
os.environ.setdefault("MKL_NUM_THREADS", "2")
os.environ.setdefault("NUMEXPR_NUM_THREADS", "2")

from flask import Flask, jsonify, request, send_from_directory, Response

# 打包成 windowed exe 后父进程没有控制台，子进程（ffmpeg / pip）会被 Windows
# 分配一个新控制台 —— 用户看到的就是"怎么还调用终端"。统一加这个标志。
NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0

# yt-dlp 模块级导入实测 1.31s，是启动耗时的大头，而首屏根本用不到它。
# 改成延迟导入：只有真要解析/下载时才加载，窗口和首屏都不用等。
yt_dlp = None
_YTDLP_VER = None


def get_ytdlp():
    """取 yt_dlp 模块（首次调用时才真正导入）"""
    global yt_dlp
    if yt_dlp is None:
        import yt_dlp as _m
        yt_dlp = _m
    return yt_dlp


def ytdlp_version() -> str:
    """只拿版本号，尽量不触发完整导入

    打包版没有 yt-dlp 的 dist-info，importlib.metadata 会失败，此时才回退
    到真导入。走这条路径的只有 /api/config（页面加载后的异步请求），
    不挡启动。
    """
    global _YTDLP_VER
    if _YTDLP_VER is None:
        try:
            from importlib.metadata import version as _ver
            _YTDLP_VER = _ver("yt-dlp")
        except Exception:
            try:
                _YTDLP_VER = get_ytdlp().version.__version__
            except Exception:
                _YTDLP_VER = "未知"
    return _YTDLP_VER

# ---- 路径解析：兼容"源码运行"与"PyInstaller 打包"两种形态 ----
FROZEN = bool(getattr(sys, "frozen", False))


def _resolve_res_dir() -> Path:
    """资源目录（index.html、tools/ 等只读内容）

    不依赖 sys.frozen —— 实测 PyInstaller 6.x 的 onedir 模式下
    _MEIPASS / frozen 都不一定按预期存在，而 __file__ 会指向**打包机器的
    源码目录**，导致装到别人电脑上找不到 index.html 和 tools。

    改为按 exe 位置反查：exe 同级有 _internal/index.html 就认为打包版。
    """
    mp = getattr(sys, "_MEIPASS", None)
    if mp:
        p = Path(mp)
        if (p / "index.html").exists():
            return p
    try:
        exe_dir = Path(sys.executable).resolve().parent
        for c in (exe_dir / "_internal", exe_dir):
            if (c / "index.html").exists():
                return c
    except Exception:
        pass
    return Path(__file__).resolve().parent


# _MEIPASS：PyInstaller 解包出的临时只读资源目录（index.html 等）
RES_DIR = _resolve_res_dir()
# APP_DIR：exe/脚本 所在目录，用来放 downloads / cookies / tools 这些可写文件
APP_DIR = (Path(sys.executable).resolve().parent if FROZEN
           else Path(__file__).resolve().parent)

BASE_DIR = APP_DIR

# ---- 用户设置（目前只有下载目录）----
SETTINGS_FILE = BASE_DIR / "settings.json"
SETTINGS = {}


def load_settings() -> dict:
    try:
        import json as _json
        if SETTINGS_FILE.is_file():
            d = _json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                return d
    except Exception:
        pass
    return {}


def save_settings(**kw) -> bool:
    """合并写入 settings.json"""
    SETTINGS.update(kw)
    try:
        import json as _json
        SETTINGS_FILE.write_text(
            _json.dumps(SETTINGS, ensure_ascii=False, indent=2), encoding="utf-8")
        return True
    except Exception:
        return False


def _default_download_dir() -> Path:
    env = os.environ.get("YT_AUDIO_DOWNLOAD_DIR")
    if env:
        return Path(env)
    saved = SETTINGS.get("download_dir")
    if saved:
        p = Path(saved)
        # 用户可能删了/换了盘；不可用就退回默认
        try:
            p.mkdir(parents=True, exist_ok=True)
            return p
        except Exception:
            pass
    return BASE_DIR / "downloads"


SETTINGS = load_settings()
DOWNLOAD_DIR = _default_download_dir()
DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
COOKIE_FILE = BASE_DIR / "cookies.txt"

# pythonw（无控制台）启动时 sys.stdout 是 None，任何 print() 都会直接抛异常。
# 网页版就是用 pythonw 起的，所以这里把输出接到 web.log，既能跑又留排查线索。
if sys.stdout is None:
    try:
        _logf = open(BASE_DIR / "web.log", "a", encoding="utf-8", buffering=1)
        sys.stdout = _logf
        if sys.stderr is None:
            sys.stderr = _logf
        print("\n" + "=" * 40)
    except Exception:
        class _Silent:
            def write(self, *_a, **_k):
                pass

            def flush(self):
                pass
        sys.stdout = _Silent()
        sys.stderr = sys.stdout

# --- JS 运行时（yt-dlp 解 YouTube n-challenge 必需）---
# 优先级：随包 tools/ > WorkBuddy 托管的 node > PATH 里的 deno/node
TOOLS_DIR = BASE_DIR / "tools"
if TOOLS_DIR.is_dir() and str(TOOLS_DIR) not in os.environ.get("PATH", ""):
    os.environ["PATH"] = str(TOOLS_DIR) + os.pathsep + os.environ.get("PATH", "")

# JS 运行时优先用随包 tools/node.exe；也可用 YT_NODE_DIR 环境变量指定。
# 不写死任何本机路径 —— 开源出去别人也需要能跑。
NODE_DIR = os.environ.get("YT_NODE_DIR", "")
if NODE_DIR and os.path.isdir(NODE_DIR) and NODE_DIR not in os.environ.get("PATH", ""):
    os.environ["PATH"] = NODE_DIR + os.pathsep + os.environ.get("PATH", "")


def resolve_js_runtime():
    """返回 (runtime_name, exe_path) ；找不到就 (None, None)

    优先级说明：
      node 排第一 —— bgutil 的 PO Token 只认 node / deno（见
      yt_dlp_plugins/extractor/getpot_bgutil_script.py），且 node.exe 用 UPX
      压完只有 21MB，比 deno.exe 的 93MB 小得多，两个需求一次满足。
      deno 仍保留在候选里，方便以后想换回去。
    """
    cands = [
        ("node", TOOLS_DIR / "node.exe"),
        ("deno", TOOLS_DIR / "deno.exe"),
        ("quickjs", TOOLS_DIR / "qjs.exe"),
        ("node", Path(NODE_DIR) / "node.exe"),
    ]
    for name, p in cands:
        if p.exists():
            return name, str(p)
    for name in ("node", "deno"):
        p = shutil.which(name)
        if p:
            return name, p
    return None, None


JS_RUNTIME, JS_RUNTIME_PATH = resolve_js_runtime()

# ---- 清掉外部注入的代理环境变量 ----
# 本程序自己做代理探测（pick_proxy），但 yt-dlp / urllib 会自动继承
# http_proxy / https_proxy / all_proxy，导致"直连"的站点（网易云、B站）
# 被强行塞进一个不可用的代理，报 "Unable to connect to proxy"。
# 这里统一剥离，让直连就是真直连。
for _v in ("http_proxy", "https_proxy", "all_proxy", "ftp_proxy",
           "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "FTP_PROXY"):
    os.environ.pop(_v, None)
os.environ.setdefault("NO_PROXY", "127.0.0.1,localhost")
os.environ.setdefault("no_proxy", "127.0.0.1,localhost")


# bgutil-ytdlp-pot-provider（GitHub 成熟 PO Token 方案，解 SABR/风控）
# 优先用 esbuild 打包出的单文件（快、无 node_modules 依赖）
_BGUTIL_CANDIDATES = [
    TOOLS_DIR / "bgutil-ytdlp-pot-provider" / "server" / "build" / "bgutil_bundle.mjs",
    TOOLS_DIR / "bgutil-ytdlp-pot-provider" / "server" / "build" / "generate_once.js",
]
BGUTIL_SCRIPT = next((p for p in _BGUTIL_CANDIDATES if p.exists()),
                     _BGUTIL_CANDIDATES[-1])


def yt_hardening_opts():
    """YouTube 风控加固：显式指定 JS 运行时 + EJS challenge + bgutil PO Token"""
    o = {"remote_components": ["ejs:github"]}
    if JS_RUNTIME and JS_RUNTIME_PATH:
        o["js_runtimes"] = {JS_RUNTIME: {"path": JS_RUNTIME_PATH}}
    if BGUTIL_SCRIPT.exists():
        o["extractor_args"] = {
            "youtubepot-bgutilscript": {"script_path": str(BGUTIL_SCRIPT)}}
    return o


def resolve_ffmpeg():
    """返回 ffmpeg 所在位置：目录（含 ffmpeg+ffprobe）或 None（用 PATH）

    为什么优先返回随包的完整目录：
      imageio-ffmpeg 只给 ffmpeg.exe，**不含 ffprobe**。
      处理 YouTube 的 webm/opus 时 yt-dlp 必须用 ffprobe 探测源编码，
      缺了会报 `unable to obtain file audio codec with ffprobe` 直接失败。
      所以 tools/ffmpeg/ 里同时放 ffmpeg + ffprobe，把**目录**交给 yt-dlp，
      它会自己在目录里找这两个程序。

    为什么不单独传 ffmpeg.exe 文件路径：
      传文件时 yt-dlp 只认那一个程序；传目录才会连 ffprobe 一起找。
    """
    # 1) 随包的完整组合（ffmpeg + ffprobe 都在才算数）
    #    返回 **ffmpeg.exe 的文件路径**，不返回目录 ——
    #    yt-dlp 从文件路径能自动在同目录找到 ffprobe；
    #    传目录在部分版本/调用路径下会被判定成「ffmpeg 未安装」。
    for d in (RES_DIR / "tools" / "ffmpeg",
              RES_DIR.parent / "tools" / "ffmpeg"):
        if (d / "ffmpeg.exe").exists() and (d / "ffprobe.exe").exists():
            return str(d / "ffmpeg.exe")

    # 2) PATH 里有 ffmpeg 就用 PATH 的
    if shutil.which("ffmpeg"):
        return None

    # 3) 只有 imageio-ffmpeg 的裸 ffmpeg（没有 ffprobe，只能处理 m4a 这类）
    bins = [RES_DIR / "imageio_ffmpeg" / "binaries"]
    try:
        import imageio_ffmpeg as _iff
        bins.append(Path(_iff.__file__).parent / "binaries")
    except Exception:
        pass
    for d in bins:
        if d.is_dir():
            for p in sorted(d.glob("ffmpeg-*.exe")):
                return str(p)
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


FFMPEG = resolve_ffmpeg()

# 浏览器 UA：部分站点（如 B站 wbi 接口）对非浏览器 UA 直接返回风控挑战
BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
              "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

app = Flask(__name__)

TASKS = {}
LOCK = threading.Lock()
RUNNING = False          # 兼容旧字段，实际由 QUEUE 控制
QUEUE = []               # 待跑任务 tid 列表（FIFO）
QWORKER = None           # 队列消费线程
# BPM/调式结果缓存：key = "文件名:mtime:size"，文件改名或重新下载自动失效
ANALYZE_CACHE = {}
ANALYZE_CACHE_FILE = APP_DIR / "analyze_cache.json"


def set_task(tid, **kw):
    with LOCK:
        TASKS.setdefault(tid, {}).update(kw)


def get_task(tid):
    with LOCK:
        return dict(TASKS.get(tid, {}))


def queue_position(tid):
    with LOCK:
        try:
            return QUEUE.index(tid)
        except ValueError:
            return -1


def analyze_cached(p: Path) -> dict:
    """带缓存的分析：同一文件不重复算

    缓存落盘（analyze_cache.json）：以前只在内存里，每次重启程序都要把
    整个列表重算一遍 —— 20 个文件 × 3.5 秒 = 70 秒，用户感知就是"分析好慢"。
    """
    try:
        st = p.stat()
    except OSError:
        return {}
    key = f"{p.name}:{int(st.st_mtime)}:{st.st_size}"
    hit = ANALYZE_CACHE.get(key)
    if hit:
        return hit
    import analyzer
    res = analyzer.analyze(p, FFMPEG or "ffmpeg")
    ANALYZE_CACHE[key] = res
    # 只留最近 300 条，避免长期运行内存涨
    if len(ANALYZE_CACHE) > 300:
        for k in list(ANALYZE_CACHE)[:100]:
            ANALYZE_CACHE.pop(k, None)
    _save_analyze_cache()
    return res


def _load_analyze_cache():
    try:
        with open(ANALYZE_CACHE_FILE, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            ANALYZE_CACHE.update(data)
    except Exception:
        pass


def _save_analyze_cache():
    try:
        tmp = ANALYZE_CACHE_FILE.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(ANALYZE_CACHE, f, ensure_ascii=False)
        tmp.replace(ANALYZE_CACHE_FILE)
    except Exception:
        pass


_load_analyze_cache()      # 启动时把上次的结果捡回来，别重算


def make_progress_hook(tid):
    def hook(d):
        if d["status"] == "downloading":
            pct = d.get("_percent_str", "").replace("%", "").strip()
            try:
                set_task(tid, percent=float(pct))
            except ValueError:
                pass
            set_task(tid, speed=d.get("_speed_str", "").strip(),
                     eta=d.get("_eta_str", "").strip())
        elif d["status"] == "finished":
            set_task(tid, percent=100.0)
    return hook


def run_task(tid, url, fmt, quality, proxy, start=None, end=None):
    set_task(tid, status="parsing")
    # yt-dlp 的 FFmpegFD.available() 是类级别检查，拿不到 opts 里的 ffmpeg_location，
    # 片段裁剪（download_ranges）会走到这个检查；在worker线程里设置 contextvar 让它认识 imageio-ffmpeg
    if FFMPEG:
        try:
            from yt_dlp.postprocessor.ffmpeg import FFmpegPostProcessor
            FFmpegPostProcessor._ffmpeg_location.set(FFMPEG)
            # 预热 ffmpeg 版本探测：yt-dlp 的 FFmpegFD.available() 依赖一次
            # `ffmpeg -bsfs` 子进程探测；冷启动时第一次可能瞬时失败（被安全软件
            # 拦一下之类），失败结果会被 yt-dlp 的类级缓存记住 → 后续一直判 False。
            # 这里先探一次，失败就再试，把结果稳住，免得第一次下载报
            # "ffmpeg is not installed"。
            try:
                FFmpegPostProcessor()._version  # noqa: B018 — 触发探测
            except Exception:
                pass
        except Exception:
            pass
    # 可重试的错误特征：CDN 抽风 / 网络抖动 / ffmpeg 读取中断等瞬时问题
    RETRYABLE = ("ffmpeg exited", "HTTP Error 5", "Connection", "timed out",
                 "reset by peer", "Incomplete read", "Read timed out", "403 Forbidden")

    def _clean_partials():
        """清理失败尝试的残留：孤立缩略图 + .part 等中间文件"""
        try:
            for p in DOWNLOAD_DIR.iterdir():
                if not p.is_file():
                    continue
                if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"):
                    if not any((DOWNLOAD_DIR / (p.stem + ext)).exists()
                               for ext in (".mp3", ".wav")):
                        p.unlink()
                elif p.suffix.lower() in (".part", ".ytdl", ".temp"):
                    p.unlink()
        except Exception:
            pass

    last_err = None
    for attempt in (1, 2):
        if attempt == 2:
            set_task(tid, status="retrying")
            time.sleep(2)
        try:
            # 片段裁剪：文件名加时间段后缀（避免覆盖完整版），并只下载指定范围
            seg_suffix = ""
            if start is not None or end is not None:
                lo = start or 0.0
                seg_suffix = " [%s-%s]" % (fmt_clip(lo, True), fmt_clip(end, True))
            is_video = fmt == "mp4"
            opts = {
                # 视频：优先 mp4 视频轨 + m4a 音轨，用 ffmpeg 合并成一个 mp4
                # 视频：优先 H.264(avc1) 的 mp4 —— 兼容性最好（Windows 自带播放器/剪辑软件都认）；
                # av01/vp9 虽然在 mp4 里也能装，但很多播放器放不了。
                "format": ("bestvideo[ext=mp4][vcodec^=avc1]+bestaudio[ext=m4a]/"
                           "bestvideo[ext=mp4]+bestaudio[ext=m4a]/bestvideo+bestaudio/best[ext=mp4]/best"
                           if is_video else "bestaudio/best"),
                "outtmpl": str(DOWNLOAD_DIR / ("%(title)s" + seg_suffix + ".%(ext)s")),
                # 不用 restrictfilenames：否则中文标题会被替换成下划线；
                # yt-dlp 默认仍会清除 Windows 非法字符
                "restrictfilenames": False,
                "noplaylist": True,
                "quiet": True,
                "no_warnings": True,
                "socket_timeout": 30,
                "retries": 10,
                "fragment_retries": 10,
                "concurrent_fragment_downloads": 4,
                "overwrites": True,  # 重试时允许覆盖上次失败残留
                "writethumbnail": fmt == "mp3",
                "http_headers": {"User-Agent": BROWSER_UA},
                "progress_hooks": [make_progress_hook(tid)],
                "postprocessors": (
                    # 视频：只合并音视频轨 + 写元数据，不做音频提取。
                    # 裁片段时要关掉章节写入 —— 否则 YouTube 的章节（整条视频的时间轴）
                    # 会被写成一条 bin_data 章节轨，mvhd 时长变成原视频总长
                    # （播放器显示好几十分钟，实际内容只有 20 秒）。
                    [{"key": "FFmpegMetadata", "add_metadata": True,
                      "add_chapters": False}]
                    if is_video and (start is not None or end is not None) else
                    [{"key": "FFmpegMetadata", "add_metadata": True}]
                    if is_video else
                    [
                        {
                            "key": "FFmpegExtractAudio",
                            "preferredcodec": fmt,
                            "preferredquality": quality if fmt == "mp3" else "0",
                        },
                        {"key": "FFmpegMetadata", "add_metadata": True},
                    ] + ([{"key": "EmbedThumbnail"}] if fmt == "mp3" else [])
                ),
            }
            if is_video:
                opts["merge_output_format"] = "mp4"
            # 显式设置 proxy：未填写时空字符串表示强制直连，
            # 避免继承环境变量里可能连不通的代理
            opts["proxy"] = proxy or ""
            if start is not None or end is not None:
                lo = start or 0.0
                hi = end if end is not None else float("inf")
                opts["download_ranges"] = lambda info, ydl: [
                    {"start_time": lo, "end_time": hi}]
                # 精确切割（片段很短，重编码开销可忽略）
                opts["force_keyframes_at_cuts"] = True
            if FFMPEG:
                opts["ffmpeg_location"] = FFMPEG
            if COOKIE_FILE.exists():
                opts["cookiefile"] = str(COOKIE_FILE)
            opts.update(yt_hardening_opts())

            with get_ytdlp().YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=True)
                title = info.get("title", "")
                set_task(tid, title=title,
                         extractor=info.get("extractor_key") or info.get("extractor") or "",
                         duration=fmt_duration(info.get("duration")))

                final = None
                try:
                    rd = info.get("requested_downloads") or []
                    if rd and rd[0].get("filepath"):
                        final = Path(rd[0]["filepath"])
                except Exception:
                    pass
                if (final is None or not final.exists()) and title:
                    cand = DOWNLOAD_DIR / (title + "." + fmt)
                    if cand.exists():
                        final = cand
                if final and final.exists():
                    set_task(tid, file=final.name, size=final.stat().st_size)

            # 清理缩略图等中间产物（EmbedThumbnail 嵌入后残留的同名图片）
            try:
                for p in DOWNLOAD_DIR.iterdir():
                    if (p.is_file() and final and p != final
                            and p.stem == final.stem
                            and p.suffix.lower() not in (".mp3", ".wav")):
                        p.unlink()
            except Exception:
                pass

            set_task(tid, status="done", percent=100.0)

            # 分析 BPM / 调式（失败不影响下载结果）
            if final and final.exists():
                try:
                    set_task(tid, status="analyzing")
                    a = analyze_cached(final)
                    set_task(tid, bpm=a.get("bpm"), music_key=a.get("key"),
                             camelot=a.get("camelot"), key_confidence=a.get("confidence"),
                             bpm_candidates=a.get("bpm_candidates"),
                             loudness_db=a.get("loudness_db"),
                             status="done")
                except Exception as e:
                    set_task(tid, analyze_error=str(e)[:200], status="done")
            return
        except Exception as e:
            last_err = str(e)[:600]
            try:
                import traceback
                traceback.print_exc()
            except Exception:
                pass
            _clean_partials()
            if attempt == 2 or not any(k in last_err for k in RETRYABLE):
                set_task(tid, status="error", error=last_err)
                return


@app.route("/")
def index():
    # 打包后 index.html 在只读资源目录里
    return send_from_directory(RES_DIR, "index.html")


def choose_folder_native(title="选择下载目录") -> str | None:
    """弹 Windows 原生「浏览文件夹」对话框，返回选中的路径

    为什么不用 tkinter：这个打包环境没编译 tkinter（import 直接失败）。
    改用 shell32 的 SHBrowseForFolderW，零依赖。
    注意：必须在当前线程初始化 COM（waitress 的工作线程默认没初始化）。
    """
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        ole32 = ctypes.windll.ole32
        try:
            ole32.CoInitialize(None)
        except Exception:
            pass

        class BROWSEINFOW(ctypes.Structure):
            _fields_ = [
                ("hwndOwner", wintypes.HWND),
                ("pidlRoot", ctypes.c_void_p),
                ("pszDisplayName", wintypes.LPWSTR),
                ("lpszTitle", wintypes.LPCWSTR),
                ("ulFlags", ctypes.c_uint),
                ("lpfn", ctypes.c_void_p),
                ("lParam", wintypes.LPARAM),
                ("iImage", ctypes.c_int),
            ]

        BIF_RETURNONLYFSDIRS = 0x0001
        BIF_NEWDIALOGSTYLE = 0x0040
        BIF_EDITBOX = 0x0010

        name_buf = ctypes.create_unicode_buffer(260)
        bi = BROWSEINFOW()
        bi.hwndOwner = None
        bi.pidlRoot = None
        bi.pszDisplayName = name_buf
        bi.lpszTitle = title
        bi.ulFlags = BIF_RETURNONLYFSDIRS | BIF_NEWDIALOGSTYLE | BIF_EDITBOX

        pidl = ctypes.windll.shell32.SHBrowseForFolderW(ctypes.byref(bi))
        if not pidl:
            return None
        path_buf = ctypes.create_unicode_buffer(1024)
        ok = ctypes.windll.shell32.SHGetPathFromIDListW(pidl, path_buf)
        try:
            ole32.CoTaskMemFree(pidl)
        except Exception:
            pass
        return path_buf.value if ok and path_buf.value else None
    except Exception:
        return None


@app.route("/api/config/download-dir", methods=["POST"])
def api_set_download_dir():
    """改下载目录

    两种用法：
      {"choose": true}         弹原生对话框让用户选
      {"path": "D:/Music"}     直接指定
    可写、可建目录才接受；已下载的文件不搬，只影响后续下载。
    """
    global DOWNLOAD_DIR
    data = request.get_json(force=True, silent=True) or {}

    path = None
    if data.get("choose"):
        path = choose_folder_native()
        if not path:
            return jsonify({"ok": False, "error": "没有选择目录"}), 200
    else:
        raw = (data.get("path") or "").strip()
        if not raw:
            return jsonify({"ok": False, "error": "路径不能为空"}), 400
        path = raw

    p = Path(path).expanduser()
    try:
        p.mkdir(parents=True, exist_ok=True)
        # 真写一下，确认有权限
        probe = p / ".write_test"
        probe.write_bytes(b"1")
        probe.unlink()
    except Exception as e:
        return jsonify({"ok": False,
                        "error": f"这个目录不可写：{type(e).__name__}: {str(e)[:120]}"}), 400

    DOWNLOAD_DIR = p.resolve()
    save_settings(download_dir=str(DOWNLOAD_DIR))
    return jsonify({"ok": True, "dir": str(DOWNLOAD_DIR)})


@app.route("/api/config")
def api_config():
    return jsonify({
        "ok": True,
        "ffmpeg": shutil.which("ffmpeg") or FFMPEG,
        "download_dir": str(DOWNLOAD_DIR),
        "yt_dlp": ytdlp_version(),
        "cookies": COOKIE_FILE.exists(),
        # 打包环境诊断：确认资源目录解析对不对
        "res_dir": str(RES_DIR),
        "app_dir": str(APP_DIR),
        "sys_exe": sys.executable,
        "meipass": getattr(sys, "_MEIPASS", None),
        "frozen": FROZEN,
    })


@app.route("/api/cookies", methods=["POST"])
def api_cookies_upload():
    """上传 cookies.txt（Netscape 格式，用于通过 YouTube 机器人验证）"""
    f = request.files.get("file")
    if not f or not f.filename:
        return jsonify({"ok": False, "error": "未收到文件"}), 400
    data = f.read(2 * 1024 * 1024)  # 上限 2MB
    head = data[:600]
    if b"# Netscape HTTP Cookie File" not in head and b"\t" not in head:
        return jsonify({"ok": False, "error": "格式不像 cookies.txt（需 Netscape 格式）"}), 400
    COOKIE_FILE.write_bytes(data)
    return jsonify({"ok": True, "size": len(data)})


@app.route("/api/cookies", methods=["DELETE"])
def api_cookies_delete():
    try:
        COOKIE_FILE.unlink()
    except FileNotFoundError:
        pass
    return jsonify({"ok": True})


_cookie_job = {"running": False, "status": "", "result": None}


@app.route("/api/cookies/auto", methods=["POST"])
def api_cookies_auto():
    """自动获取 cookie：弹独立浏览器窗口引导登录，再导出 cookies.txt

    异步执行 —— 登录可能要几分钟，不能堵住 HTTP 请求。
    """
    if _cookie_job["running"]:
        return jsonify({"ok": False, "error": "已在获取中"})
    _cookie_job.update(running=True, status="准备中", result=None)

    def work():
        def on_status(stage, msg):
            _cookie_job["status"] = msg
        try:
            from get_cookies import fetch_cookies
            out = fetch_cookies(output=COOKIE_FILE, timeout=600,
                                on_status=on_status)
            _cookie_job["result"] = bool(out and COOKIE_FILE.exists())
            _cookie_job["status"] = "完成" if _cookie_job["result"] else "失败"
        except Exception as e:
            _cookie_job["result"] = False
            _cookie_job["status"] = f"{type(e).__name__}: {str(e)[:120]}"
        finally:
            _cookie_job["running"] = False

    threading.Thread(target=work, daemon=True).start()
    return jsonify({"ok": True})


@app.route("/api/cookies/auto", methods=["GET"])
def api_cookies_auto_status():
    return jsonify({"running": _cookie_job["running"],
                    "status": _cookie_job["status"],
                    "done": _cookie_job["result"],
                    "cookies": COOKIE_FILE.exists()})


def youtube_reachable(timeout=5):
    """快速探测 YouTube 443 端口是否可达（直连场景）"""
    import socket
    try:
        socket.create_connection(("www.youtube.com", 443), timeout=timeout)
        return True
    except OSError:
        return False


def is_radio_url(url):
    """是不是 YouTube Radio（无限电台）链接

    `watch?v=X&list=RDX&start_radio=1` 这种：list 是 RD 开头（Radio），
    内容是无限动态推荐的，不该当播放列表整锅拉下来。
    """
    low = (url or "").lower()
    return ("start_radio" in low) or ("list=rd" in low)


def host_reachable(url, timeout=3):
    """探测目标站点能否真正直连：TCP 通 **且** TLS 握手成功才算通

    为什么不能只测 TCP：
      YouTube 的 443 端口 TCP 是能连上的（连接建立只要几十毫秒），
      但随后的 TLS 握手会被中间设备重置。只测 TCP 会误判成"可以直连"，
      于是不去走代理，最后把 yt-dlp 的
      `SSL: UNEXPECTED_EOF_WHILE_READING` / `ConnectionResetError 10054`
      原样抛给用户 —— 用户根本看不出来是"该开代理了"。
    """
    import socket
    import ssl
    from urllib.parse import urlparse
    try:
        parsed = urlparse(url)
        host = parsed.hostname
        if not host:
            return False
        port = parsed.port or (443 if parsed.scheme != "http" else 80)
        sock = socket.create_connection((host, port), timeout=timeout)
        try:
            if port == 443 or parsed.scheme == "https":
                # 真实 TLS 握手，能识别中间设备干扰
                ctx = ssl.create_default_context()
                ctx.wrap_socket(sock, server_hostname=host).close()
            else:
                sock.close()
            return True
        except Exception:
            try:
                sock.close()
            except Exception:
                pass
            return False
    except OSError:
        return False


def pick_proxy(url, manual=""):
    """决定用直连还是代理：手动指定 > 站点可达则直连 > 自动探测代理"""
    manual = (manual or "").strip()
    if manual:
        return manual, "手动填写"
    if host_reachable(url):
        return "", "直连"
    return detect_proxy()


COMMON_PROXY_PORTS = [7890, 7891, 7897, 10809, 10808, 1080, 8080, 8888]
SOCKS_PORTS = {1080, 10808, 10809, 10810, 7891}
PROXY_CACHE = {"proxy": None, "source": None, "ts": 0.0}
PROXY_TTL = 60


def get_system_proxy():
    """读取 Windows 系统代理设置（Clash 等开启系统代理时会写入注册表）"""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings") as key:
            try:
                enabled, _ = winreg.QueryValueEx(key, "ProxyEnable")
                server, _ = winreg.QueryValueEx(key, "ProxyServer")
            except FileNotFoundError:
                return None
            if not enabled or not server:
                return None
            if "=" in server:  # "http=127.0.0.1:7890;https=..." 形式
                for part in server.split(";"):
                    k, _, v = part.partition("=")
                    if k.lower() in ("http", "https") and v:
                        return "http://" + v
                return None
            return "http://" + server
    except Exception:
        return None


def probe_port(port, timeout=0.8):
    import socket
    try:
        socket.create_connection(("127.0.0.1", port), timeout=timeout)
        return True
    except OSError:
        return False


def verify_proxy(proxy, timeout=8):
    """验证代理能否真正连通 YouTube（能收到 4xx 以下响应即算通）"""
    import urllib.request
    import urllib.error
    try:
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
        req = urllib.request.Request("https://www.youtube.com/", method="HEAD")
        with opener.open(req, timeout=timeout) as r:
            return r.status < 400
    except urllib.error.HTTPError as e:
        return e.code < 400
    except Exception:
        return False


def detect_proxy(force=False):
    """自动探测可用代理：系统代理设置 -> 常见本地端口 -> 环境变量，验证可用即返回"""
    now = time.time()
    if not force and now - PROXY_CACHE["ts"] < PROXY_TTL:
        return PROXY_CACHE["proxy"], PROXY_CACHE["source"]

    from concurrent.futures import ThreadPoolExecutor, as_completed

    # 并行探测本地端口（本机关闭端口可能丢包不即时拒绝，必须并行）
    open_ports = []
    with ThreadPoolExecutor(max_workers=len(COMMON_PROXY_PORTS)) as ex:
        fut_map = {ex.submit(probe_port, p): p for p in COMMON_PROXY_PORTS}
        for fut in as_completed(fut_map):
            if fut.result():
                open_ports.append(fut_map[fut])
    open_ports.sort(key=COMMON_PROXY_PORTS.index)

    candidates = []
    reg = get_system_proxy()
    if reg:
        candidates.append((reg, "系统代理设置"))
        candidates.append((reg.replace("http://", "socks5://", 1), "系统代理设置(socks5)"))
    for port in open_ports:
        candidates.append((f"http://127.0.0.1:{port}", f"本地端口 {port}"))
        if port in SOCKS_PORTS:
            candidates.append((f"socks5://127.0.0.1:{port}", f"本地端口 {port}"))
    for var in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
        v = os.environ.get(var)
        if v:
            candidates.append((v, f"环境变量 {var}"))
            break

    # 分两组：http 优先，socks 兜底。
    # 为什么不是一锅并行：ffmpeg 只认 http 代理（片段切割时 yt-dlp 会把 URL
    # 交给 ffmpeg 自己下载），socks5 到了 ffmpeg 那层就用不了。
    # 一锅并行时 socks5 常常先验证成功，反而选了个 ffmpeg 用不了的。
    http_cands = [c for c in candidates if not c[0].startswith("socks")]
    socks_cands = [c for c in candidates if c[0].startswith("socks")]

    result = (None, None)
    for group in (http_cands, socks_cands):
        if not group or result[0]:
            continue
        with ThreadPoolExecutor(max_workers=len(group)) as ex:
            futs = {ex.submit(verify_proxy, p): (p, s) for p, s in group}
            for fut in as_completed(futs):
                if fut.result():
                    result = futs[fut]
                    break

    PROXY_CACHE.update(proxy=result[0], source=result[1], ts=now)
    proxy, source = result
    # socks5:// 本地解析 DNS，国内解析不到 youtube.com；
    # socks5h:// 由代理解析（yt-dlp 与 bgutil PO token 脚本都支持）
    if proxy and proxy.startswith("socks5://"):
        proxy = proxy.replace("socks5://", "socks5h://", 1)
    return proxy, source


@app.route("/api/detect-proxy")
def api_detect_proxy():
    force = request.args.get("force") == "1"
    proxy, source = detect_proxy(force=force)
    return jsonify({"ok": True, "proxy": proxy, "source": source})


def fmt_duration(d):
    if not d:
        return ""
    d = int(d)
    m, s = divmod(d, 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def fmt_size(n):
    if not n:
        return ""
    if n < 1024 * 1024:
        return f"{n / 1024:.0f} KB"
    if n < 1024 * 1024 * 1024:
        return f"{n / 1048576:.1f} MB"
    return f"{n / 1073741824:.2f} GB"


def parse_time(s):
    """解析 '90' / '1:30' / '1:02:03' 为秒；空返回 None，非法抛 ValueError"""
    s = (s or "").strip()
    if not s:
        return None
    if not re.fullmatch(r"\d+(?::\d{1,2}){0,2}", s):
        raise ValueError("时间格式不正确，支持 90 / 1:30 / 1:02:03")
    parts = [float(p) for p in s.split(":")]
    if len(parts) == 3:
        h, m, sec = parts
    elif len(parts) == 2:
        h, m, sec = 0.0, parts[0], parts[1]
    else:
        h, m, sec = 0.0, 0.0, parts[0]
    if m >= 60 or sec >= 60:
        raise ValueError("时间格式不正确，分和秒需小于 60")
    return h * 3600 + m * 60 + sec


def fmt_clip(seconds, fullwidth=False):
    """秒 -> 'm:ss' / 'h:mm:ss'；None 表示到结尾。
    fullwidth=True 用全角冒号（Windows 文件名不允许 ASCII 冒号，会被洗成 #）"""
    if seconds is None:
        return "结尾"
    seconds = int(round(seconds))
    h, sec = divmod(seconds, 3600)
    m, sec = divmod(sec, 60)
    colon = "：" if fullwidth else ":"
    return f"{h}{colon}{m:02d}{colon}{sec:02d}" if h else f"{m}{colon}{sec:02d}"


THUMB_CACHE = {}


@app.route("/api/thumb")
def api_thumb():
    """代理转发缩略图（避免浏览器直连图床失败）"""
    import urllib.request
    url = request.args.get("url", "")
    if not re.match(r"https?://", url):
        return "", 400
    now = time.time()
    hit = THUMB_CACHE.get(url)
    if hit and now - hit[2] < 1800:
        return Response(hit[0], mimetype=hit[1])
    # 与下载一致的分流：图床可达则直连（B站等国内图床），不通才走代理
    proxy, _ = pick_proxy(url)
    try:
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": proxy, "https": proxy} if proxy else {}))
        req = urllib.request.Request(url, headers={
            "User-Agent": BROWSER_UA,
            "Referer": f"{urlparse(url).scheme}://{urlparse(url).netloc}/",
        })
        with opener.open(req, timeout=15) as r:
            data = r.read(5 * 1024 * 1024)
            ctype = r.headers.get("Content-Type", "image/jpeg")
        THUMB_CACHE[url] = (data, ctype, now)
        return Response(data, mimetype=ctype)
    except Exception:
        return "", 502


@app.route("/api/info", methods=["POST"])
def api_info():
    """下载前解析：标题 / 时长 / 大小 / 站点 / 缩略图"""
    data = request.get_json(force=True, silent=True) or {}
    url = (data.get("url") or "").strip()
    if not re.match(r"https?://", url, re.I):
        return jsonify({"ok": False, "error": "链接格式不正确"}), 400

    proxy, _ = pick_proxy(url, data.get("proxy") or "")

    opts = {
        "quiet": True,
        "no_warnings": True,
        # YouTube Radio（list=RD… / start_radio=1）是无限动态列表，
        # 当播放列表解析会去拉 youtube:tab API，既慢又容易失败。
        # 这种链接一律按单视频处理 —— 用户粘的本来也就是那一个视频。
        "noplaylist": is_radio_url(url),
        "extract_flat": "in_playlist",  # 播放列表只取列表，不逐个解析
        "socket_timeout": 30,
        "http_headers": {"User-Agent": BROWSER_UA},
        "proxy": proxy,
    }
    if COOKIE_FILE.exists():
        opts["cookiefile"] = str(COOKIE_FILE)
    if FFMPEG:
        opts["ffmpeg_location"] = FFMPEG
    opts.update(yt_hardening_opts())

    try:
        with get_ytdlp().YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as e:
        msg = str(e)
        if "Unsupported URL" in msg:
            msg = "这个链接不支持（yt-dlp 支持 YouTube / B站 / SoundCloud 等 1000+ 站点）"
        return jsonify({"ok": False, "error": msg[:300]})

    if info.get("_type") == "playlist" or "entries" in info:
        entries = [e for e in (info.get("entries") or []) if e]
        return jsonify({
            "ok": True,
            "playlist": True,
            "title": info.get("title") or "播放列表",
            "count": len(entries),
            "extractor": info.get("extractor_key") or info.get("extractor") or "",
            "webpage_url": info.get("webpage_url") or url,
        })

    size = info.get("filesize") or info.get("filesize_approx")
    return jsonify({
        "ok": True,
        "playlist": False,
        "title": info.get("title") or "",
        "uploader": info.get("uploader") or info.get("channel") or info.get("uploader") or "",
        "duration": fmt_duration(info.get("duration")),
        "duration_sec": info.get("duration") or 0,
        "size": size,
        "size_str": fmt_size(size),
        "thumbnail": info.get("thumbnail") or "",
        "extractor": info.get("extractor_key") or info.get("extractor") or "",
        "webpage_url": info.get("webpage_url") or url,
        "is_live": bool(info.get("is_live")),
    })


@app.route("/api/download", methods=["POST"])
def api_download():
    global RUNNING
    data = request.get_json(force=True, silent=True) or {}
    url = (data.get("url") or "").strip()
    fmt = data.get("format", "mp3")
    quality = str(data.get("quality", "192"))
    proxy = (data.get("proxy") or "").strip()
    clip_start = (data.get("clip_start") or "").strip()
    clip_end = (data.get("clip_end") or "").strip()

    if not url:
        return jsonify({"ok": False, "error": "请输入视频链接"}), 400
    if fmt not in ("mp3", "wav", "mp4"):
        return jsonify({"ok": False, "error": "格式仅支持 mp3 / wav / mp4"}), 400
    if not re.match(r"https?://", url, re.I):
        return jsonify({"ok": False, "error": "链接格式不正确（需以 http(s):// 开头）"}), 400

    # 片段裁剪时间（可选）
    try:
        start = parse_time(clip_start)
        end = parse_time(clip_end)
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    if start is not None and end is not None and start >= end:
        return jsonify({"ok": False, "error": "片段起始时间需早于结束时间"}), 400

    # 没填代理就智能选择：站点可达则直连，不通则自动探测代理
    proxy, proxy_source = pick_proxy(url, proxy)
    if not proxy and not host_reachable(url):
        return jsonify({
            "ok": False,
            "error": f"连不上 {urlparse(url).hostname}，也未自动检测到可用代理。"
                     "请启动代理工具后重试，或手动填写代理地址",
        }), 400

    # 不再拒绝并发：直接进队列，由单个消费者串行执行
    tid = str(int(time.time() * 1000)) + "-" + str(len(QUEUE))
    seg_disp = None
    if start is not None or end is not None:
        seg_disp = "%s – %s" % (fmt_clip(start or 0), fmt_clip(end))
    set_task(tid, url=url, format=fmt, quality=quality, status="queued", percent=0,
             proxy=proxy, proxy_source=proxy_source, segment=seg_disp,
             enqueued=time.time(), _start=start, _end=end)

    with LOCK:
        QUEUE.append(tid)
    _ensure_worker(_run_one)
    return jsonify({"ok": True, "task_id": tid, "queued": len(QUEUE)})


@app.route("/api/batch", methods=["POST"])
def api_batch():
    """批量入队：一次贴多行链接，逐个跑（不并发，免得被封）"""
    data = request.get_json(force=True, silent=True) or {}
    raw = data.get("urls") or ""
    if isinstance(raw, str):
        urls = [u.strip() for u in re.split(r"[\r\n]+", raw) if u.strip()]
    else:
        urls = [str(u).strip() for u in raw if str(u).strip()]
    fmt = data.get("format", "mp3")
    quality = str(data.get("quality", "192"))

    if not urls:
        return jsonify({"ok": False, "error": "没有可下载的链接"}), 400
    if fmt not in ("mp3", "wav", "mp4"):
        return jsonify({"ok": False, "error": "格式仅支持 mp3 / wav / mp4"}), 400

    added, skipped = [], []
    for u in urls:
        if not re.match(r"https?://", u, re.I):
            skipped.append(u)
            continue
        tid = str(int(time.time() * 1000)) + "-" + str(len(QUEUE) + len(added))
        set_task(tid, url=u, format=fmt, quality=quality, status="queued",
                 percent=0, enqueued=time.time())
        with LOCK:
            QUEUE.append(tid)
        added.append(tid)

    if added:
        _ensure_worker(_run_one)
    return jsonify({"ok": True, "task_ids": added, "skipped": skipped,
                    "queued": len(QUEUE)})


def _run_one():
    """队列消费者：串行执行，一次一个"""
    global RUNNING
    with LOCK:
        RUNNING = True
    try:
        while True:
            with LOCK:
                tid = QUEUE.pop(0) if QUEUE else None
            if not tid:
                return
            t = get_task(tid)
            if not t or t.get("canceled"):
                set_task(tid, status="canceled")
                continue
            url = t.get("url", "")
            fmt = t.get("format", "mp3")
            quality = t.get("quality", "192")
            # 每个任务单独选代理（有的站点直连、有的要代理）
            proxy, proxy_source = pick_proxy(url, t.get("proxy") or "")
            set_task(tid, proxy=proxy, proxy_source=proxy_source, status="parsing")
            start = t.get("_start")
            end = t.get("_end")
            try:
                run_task(tid, url, fmt, quality, proxy, start, end)
            except Exception as e:
                set_task(tid, status="error", error=str(e)[:400])
    finally:
        with LOCK:
            RUNNING = False


def _ensure_worker(fn):
    """保证只有一个消费线程在跑"""
    global QWORKER
    with LOCK:
        alive = QWORKER is not None and QWORKER.is_alive()
        if not alive:
            QWORKER = threading.Thread(target=fn, daemon=True, name="qworker")
            QWORKER.start()


@app.route("/api/queue")
def api_queue():
    """队列快照：给前端画列表用"""
    with LOCK:
        q = list(QUEUE)
    items = []
    for i, tid in enumerate(q):
        t = get_task(tid)
        items.append({
            "task_id": tid, "index": i + 1,
            "url": t.get("url", ""), "format": t.get("format", ""),
            "quality": t.get("quality", ""), "status": t.get("status", ""),
            "percent": t.get("percent", 0), "title": t.get("title", ""),
        })
    return jsonify({"ok": True, "running": RUNNING, "queue": items})


@app.route("/api/cancel/<tid>", methods=["POST"])
def api_cancel(tid):
    """取消排队中的任务（正在跑的不杀，等它跑完）"""
    with LOCK:
        if tid in QUEUE:
            QUEUE.remove(tid)
            set_task(tid, status="canceled")
            return jsonify({"ok": True, "removed": True})
    t = get_task(tid)
    if not t:
        return jsonify({"ok": False, "error": "任务不存在"}), 404
    return jsonify({"ok": False, "error": "任务已在执行，无法取消"}), 409


@app.route("/api/status/<tid>")
def api_status(tid):
    t = get_task(tid)
    if not t:
        return jsonify({"ok": False, "error": "任务不存在"}), 404
    return jsonify({"ok": True, "task": t})


@app.route("/api/files")
def api_files():
    files = []
    if DOWNLOAD_DIR.is_dir():
        for p in sorted(DOWNLOAD_DIR.glob("*"), key=lambda x: x.stat().st_mtime, reverse=True):
            if p.is_file():
                st = p.stat()
                item = {"name": p.name, "size": st.st_size, "mtime": st.st_mtime}
                # 附带已缓存的分析结果（analyze=0 时跳过，避免首屏卡顿）
                if request.args.get("analyze") != "0" and p.suffix.lower() in (".mp3", ".wav", ".m4a", ".aac"):
                    key = f"{p.name}:{int(st.st_mtime)}:{st.st_size}"
                    hit = ANALYZE_CACHE.get(key)
                    if hit:
                        item["bpm"] = hit.get("bpm")
                        item["key"] = hit.get("key")
                        item["camelot"] = hit.get("camelot")
                files.append(item)
    return jsonify({"ok": True, "files": files, "dir": str(DOWNLOAD_DIR)})


@app.route("/api/delete/<path:name>", methods=["POST"])
def api_delete(name):
    p = (DOWNLOAD_DIR / name).resolve()
    base = DOWNLOAD_DIR.resolve()
    if not str(p).startswith(str(base)) or not p.is_file():
        return jsonify({"ok": False, "error": "文件不存在"}), 404
    p.unlink()
    return jsonify({"ok": True})


def _open_in_explorer(path: Path, select: bool = True):
    """在资源管理器里打开（select=True 时定位并选中该文件）"""
    if not path.exists():
        raise FileNotFoundError(str(path))
    if sys.platform != "win32":
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open",
                          str(path.parent)])
        return
    if select and path.is_file():
        # /select 会让资源管理器打开父目录并选中该文件
        subprocess.Popen(["explorer", "/select,", str(path)])
    else:
        os.startfile(str(path))       # noqa: S606  本地个人工具，路径来自自己的下载目录


@app.route("/api/reveal/<path:name>", methods=["POST"])
def api_reveal(name):
    """在资源管理器中定位文件"""
    p = (DOWNLOAD_DIR / name).resolve()
    base = DOWNLOAD_DIR.resolve()
    if not str(p).startswith(str(base)):
        return jsonify({"ok": False, "error": "非法路径"}), 400
    try:
        _open_in_explorer(p, select=True)
        return jsonify({"ok": True})
    except FileNotFoundError:
        return jsonify({"ok": False, "error": "文件不存在"}), 404
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:200]}), 500


@app.route("/api/open-folder", methods=["POST"])
def api_open_folder():
    """打开 downloads 目录"""
    try:
        _open_in_explorer(DOWNLOAD_DIR, select=False)
        return jsonify({"ok": True, "dir": str(DOWNLOAD_DIR)})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:200]}), 500


@app.route("/api/play/<path:name>")
def api_play(name):
    """返回可内联播放的音频（不带 attachment，浏览器可直接 <audio> 播）"""
    p = (DOWNLOAD_DIR / name).resolve()
    base = DOWNLOAD_DIR.resolve()
    if not str(p).startswith(str(base)) or not p.is_file():
        return jsonify({"ok": False, "error": "文件不存在"}), 404
    return send_from_directory(DOWNLOAD_DIR, name, as_attachment=False)


@app.route("/api/rename/<path:name>", methods=["POST"])
def api_rename(name):
    """重命名文件（只改文件名，保持在 downloads 内）"""
    data = request.get_json(force=True, silent=True) or {}
    new = (data.get("new_name") or "").strip()
    if not new:
        return jsonify({"ok": False, "error": "新文件名不能为空"}), 400
    # 不允许路径分隔符，防越界
    if any(c in new for c in '\\/:*?"<>|'):
        return jsonify({"ok": False, "error": "文件名不能包含 \\ / : * ? \" < > |"}), 400
    p = (DOWNLOAD_DIR / name).resolve()
    base = DOWNLOAD_DIR.resolve()
    if not str(p).startswith(str(base)) or not p.is_file():
        return jsonify({"ok": False, "error": "文件不存在"}), 404
    if not Path(new).suffix:
        new += p.suffix
    dst = (DOWNLOAD_DIR / new).resolve()
    if not str(dst).startswith(str(base)):
        return jsonify({"ok": False, "error": "非法路径"}), 400
    if dst.exists():
        return jsonify({"ok": False, "error": "同名文件已存在"}), 409
    p.rename(dst)
    return jsonify({"ok": True, "name": dst.name})


@app.route("/api/tags/<path:name>")
def api_tags(name):
    """读取音频标签（标题/艺术家/专辑/时长/封面有无）"""
    p = (DOWNLOAD_DIR / name).resolve()
    base = DOWNLOAD_DIR.resolve()
    if not str(p).startswith(str(base)) or not p.is_file():
        return jsonify({"ok": False, "error": "文件不存在"}), 404
    try:
        from tagger import read_tags
        return jsonify({"ok": True, "tags": read_tags(p)})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:200]}), 500


@app.route("/api/tags/<path:name>", methods=["POST"])
def api_tags_write(name):
    """写入音频标签"""
    data = request.get_json(force=True, silent=True) or {}
    p = (DOWNLOAD_DIR / name).resolve()
    base = DOWNLOAD_DIR.resolve()
    if not str(p).startswith(str(base)) or not p.is_file():
        return jsonify({"ok": False, "error": "文件不存在"}), 404
    try:
        from tagger import write_tags
        write_tags(p, data)
        return jsonify({"ok": True, "tags": read_tags_safe(p)})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:300]}), 500


def read_tags_safe(p):
    try:
        from tagger import read_tags
        return read_tags(p)
    except Exception:
        return {}


@app.route("/api/analyze/<path:name>", methods=["POST"])
def api_analyze(name):
    """单独分析 BPM / 调式（文件列表里手动触发）"""
    p = (DOWNLOAD_DIR / name).resolve()
    base = DOWNLOAD_DIR.resolve()
    if not str(p).startswith(str(base)) or not p.is_file():
        return jsonify({"ok": False, "error": "文件不存在"}), 404
    try:
        return jsonify({"ok": True, "result": analyze_cached(p)})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:300]}), 500


@app.route("/downloads/<path:name>")
def downloads(name):
    return send_from_directory(DOWNLOAD_DIR, name, as_attachment=True)


# ---------------- 拖拽分析：上传音频 → 出 BPM / 调式 ----------------
# 独立于 downloads 目录，文件只在临时目录里活一次，不落盘到用户工作区
ANALYZE_UP_DIR = Path(os.environ.get(
    "YT_AUDIO_TMP_DIR", Path(tempfile.gettempdir()) / "audio-analyzer"))
ANALYZE_UP_DIR.mkdir(parents=True, exist_ok=True)
UP_EXTS = (".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus",
           ".wma", ".aiff", ".aif", ".mp4", ".webm")
UP_MAX_MB = 200


@app.route("/api/analyze-upload", methods=["POST"])
def api_analyze_upload():
    """接收上传的音频 -> 分析 BPM / 调式 / Camelot -> 删临时文件

    和 /api/analyze/<name> 的区别：那个读 downloads 里的已有文件，
    这个接收任意拖进来的文件，不写进 downloads，分析完就清掉。
    """
    f = request.files.get("file")
    if not f or not f.filename:
        return jsonify({"ok": False, "error": "未收到文件"}), 400

    name = Path(f.filename).name          # 去掉客户端可能带的路径
    ext = Path(name).suffix.lower()
    if ext not in UP_EXTS:
        return jsonify({
            "ok": False,
            "error": f"不支持的格式 {ext or '（无扩展名）'}，"
                     f"支持 {' / '.join(e.lstrip('.') for e in UP_EXTS)}",
        }), 400

    tmp = ANALYZE_UP_DIR / f"{uuid.uuid4().hex}{ext}"
    try:
        f.save(str(tmp))
        size = tmp.stat().st_size
        if size > UP_MAX_MB * 1024 * 1024:
            return jsonify({"ok": False,
                            "error": f"文件超过 {UP_MAX_MB}MB 上限"}), 413
        if size < 4096:
            return jsonify({"ok": False, "error": "文件太小或为空"}), 400

        import analyzer
        res = analyzer.analyze(tmp, FFMPEG or "ffmpeg")
        res["filename"] = name
        res["size"] = size
        return jsonify({"ok": True, "result": res})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:300]}), 500
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass


@app.route("/api/analyzer-status")
def api_analyzer_status():
    """前端进来时探一下 librosa 是否就绪（用于显示引擎版本）

    ?diag=1 时额外返回 soundfile 直读的探测结果 —— 打包环境下
    libsndfile 的定位路径容易出问题，这个字段用来确认走的是哪条解码路径。
    """
    try:
        import librosa
        out = {"ok": True, "engine": "librosa", "version": librosa.__version__}
        if request.args.get("diag"):
            import analyzer
            d = {"last_decoder": getattr(analyzer, "_last_decoder", "")}
            d["essentia_dir"] = str(analyzer._essentia_dir())
            d["essentia_available"] = bool(analyzer._essentia_available())
            d["essentia_err"] = getattr(analyzer, "_ESSENTIA_ERR", "")
            try:
                import _soundfile_data
                d["soundfile_data_file"] = getattr(_soundfile_data, "__file__", None)
            except Exception as e:
                d["soundfile_data_err"] = f"{type(e).__name__}: {e}"
            try:
                import soundfile
                d["soundfile_file"] = soundfile.__file__
                d["soundfile_ver"] = soundfile.__version__
                d["soundfile_formats"] = "MP3" in soundfile.available_formats()
            except Exception as e:
                d["soundfile_err"] = f"{type(e).__name__}: {e}"
            out["diag"] = d
        return jsonify(out)
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:200]})


@app.route("/api/update", methods=["POST"])
def api_update():
    """更新 yt-dlp 到最新版（YouTube 改版频繁，失效时点这个）"""
    try:
        r = subprocess.run(
            [sys.executable, "-m", "pip", "install", "-U", "yt-dlp"],
            capture_output=True, text=True, timeout=300,
            creationflags=NO_WINDOW,
        )
        return jsonify({
            "ok": r.returncode == 0,
            "output": (r.stdout + r.stderr)[-1500:],
        })
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)})


@app.route("/api/restart", methods=["POST"])
def api_restart():
    """重启服务（更新 yt-dlp 后调用，使新版本生效）"""
    def _restart():
        time.sleep(1.0)
        os.execv(sys.executable, [sys.executable] + sys.argv)
    threading.Thread(target=_restart, daemon=True).start()
    return jsonify({"ok": True, "message": "正在重启…"})


@app.after_request
def _cors(resp):
    # 允许 index.html 以 file:// 直接打开时调用本服务（本地个人工具，无敏感数据外泄面）
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
    return resp


def _probe_own_service(port, timeout=1.5):
    """8000 端口上跑的是不是本程序（用于单实例复用）

    注意：必须显式禁用代理。urllib 默认会读系统代理设置，
    本机回环地址一旦被塞进代理就会连不上，导致"明明有实例却探测不到"，
    于是新进程继续往下走、绑端口失败、挂成一个僵尸进程。
    """
    import json
    import urllib.request
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{port}/api/config", timeout=timeout) as r:
            if r.status != 200:
                return False
            d = json.loads(r.read().decode("utf-8", "ignore"))
            return bool(d.get("ok")) and "yt_dlp" in d
    except Exception:
        return False


if __name__ == "__main__":
    import socket
    import webbrowser

    OPEN_BROWSER = "--open" in sys.argv

    print(" * 下载目录:", DOWNLOAD_DIR)
    print(" * ffmpeg:", shutil.which("ffmpeg") or FFMPEG or "未找到!")
    print(" * yt-dlp:", ytdlp_version())

    # ---- 已有实例就直接复用，别再起第二个 ----
    # 网页版双击快捷方式时经常已经有一个服务在跑，这时候只要把浏览器打开就行。
    PORT_BASE, PORT_TRIES = 8000, 20
    if _probe_own_service(PORT_BASE):
        url = f"http://127.0.0.1:{PORT_BASE}"
        print(f" * 已有实例在运行，直接复用：{url}")
        if OPEN_BROWSER:
            webbrowser.open(url)
        sys.exit(0)

    # ---- 单实例保护 + 端口自动顺延 ----
    # Windows 的 SO_REUSEADDR 允许两个进程同时绑定同一端口（waitress 默认会设），
    # 双实例并存会导致连接被随机分走、页面报 "Failed to fetch"。
    # 这里先手动绑定（不设 SO_REUSEADDR，重复绑定必失败），从根上杜绝双开；
    # 8000 被别的程序占了就往后顺延，不再直接退出。
    sock = None
    port = PORT_BASE
    for _p in range(PORT_BASE, PORT_BASE + PORT_TRIES):
        _s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            _s.bind(("127.0.0.1", _p))
            sock, port = _s, _p
            break
        except OSError:
            _s.close()
    if sock is None:
        print(f" * 端口 {PORT_BASE}-{PORT_BASE + PORT_TRIES - 1} 全部被占用，无法启动")
        sys.exit(0)
    if port != PORT_BASE:
        print(f" * 端口 {PORT_BASE} 被其他程序占用，改用 {port}")
    sock.listen(128)

    url = f"http://127.0.0.1:{port}"
    print(f" * 打开 {url}")

    # 网页版：服务就绪前 2 秒再把浏览器叫起来，免得打开是空白页
    if OPEN_BROWSER:
        threading.Timer(2.0, lambda: webbrowser.open(url)).start()

    # 后台预热 librosa 的 numba JIT：不预热的话第一次分析要多等 8 秒。
    # 先让 serve 把循环跑起来再预热，别跟首屏抢 CPU。
    def _warm():
        time.sleep(2.5)
        try:
            import analyzer
            if analyzer.warmup():
                print(" * 分析引擎已预热（librosa）")
        except Exception as e:
            print(" * 分析引擎预热失败:", e)
    threading.Thread(target=_warm, daemon=True, name="warmup").start()

    # waitress：生产级 WSGI 服务器（Windows 下比 Flask 自带开发服务器更稳）
    # 传入预绑定 socket，避免 waitress 自己再设 SO_REUSEADDR 造成双实例抢端口
    try:
        from waitress import serve
        serve(app, sockets=[sock], threads=8)
    except ImportError:
        sock.close()
        app.run(host="127.0.0.1", port=port, debug=False, threaded=True)

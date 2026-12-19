# -*- coding: utf-8 -*-
"""音视频下载 MCP Server

把本地「音视频下载」的 HTTP API 完整包成 MCP 工具，覆盖 web 界面的全部能力。

工具分三类（agent 可据此决定是否需要用户确认）：
  - 只读（read_only）：查状态/列表/标签，随便调
  - 写入：下载、改标签、导出文件
  - **破坏性（destructive）**：删除文件、重命名、取消任务、重启服务、
    更新 yt-dlp、清除 cookies —— 调用前应先跟用户确认

服务没起时会自动拉起。

运行方式（stdio）：
    python audio_downloader_mcp.py

MCP 配置（~/.workbuddy/mcp.json）：
    "audio-downloader": {
      "type": "stdio",
      "command": "<python.exe>",
      "args": ["<本文件绝对路径>"]
    }
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import requests
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

API = "http://127.0.0.1:8000"
TIMEOUT = 30            # 普通请求超时
LONG_TIMEOUT = 300      # 慢操作（更新 yt-dlp、代理探测）
DOWNLOAD_TIMEOUT = 900  # 单个下载任务最长等待

server = MCPServer(
    name="audio-downloader",
    title="音视频下载",
    version="1.1.0",
    instructions=(
        "本地音频下载与分析工具（Windows）。可以从 B站/网易云/YouTube/抖音 下载音频，"
        "用 Essentia 分析 BPM 与调式（Camelot），读写 ID3 标签，管理已下载的库。\n\n"
        "工具带 annotations：只读的（read_only）可以随便调；"
        "标了 destructive 的（删除文件、重命名、取消任务、重启服务、更新 yt-dlp、"
        "清除 cookies）调用前应该先跟用户确认。\n\n"
        "YouTube 需要本机代理软件在运行；程序会自动探测，也可用 proxy 参数手动指定。"
    ),
)

# 常用 annotation 预设
RO = ToolAnnotations(read_only_hint=True, destructive_hint=False,
                     idempotent_hint=True)
RO_OPEN = ToolAnnotations(read_only_hint=True, destructive_hint=False,
                          idempotent_hint=True, open_world_hint=True)
WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False,
                        idempotent_hint=False)
WRITE_IDEM = ToolAnnotations(read_only_hint=False, destructive_hint=False,
                             idempotent_hint=True)
DANGER = ToolAnnotations(read_only_hint=False, destructive_hint=True,
                         idempotent_hint=True)
DANGER_NIDEM = ToolAnnotations(read_only_hint=False, destructive_hint=True,
                               idempotent_hint=False)


# ---------------- 服务发现与自启 ----------------

def _exe_candidates() -> list[Path]:
    cands = []
    for env in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        base = os.environ.get(env)
        if base:
            cands.append(Path(base) / "音频下载器" / "音频下载器.exe")
    here = Path(__file__).resolve().parent
    for rel in ("release/音频下载器/音频下载器.exe",
                "../youtube-audio-downloader/release/音频下载器/音频下载器.exe"):
        cands.append((here / rel).resolve())
    cands.append(Path.home() / "Desktop" / "音频下载器" / "音频下载器.exe")
    return cands


def _running() -> bool:
    try:
        r = requests.get(f"{API}/api/config", timeout=2,
                         proxies={"http": None, "https": None})
        return r.status_code == 200 and bool(r.json().get("ok"))
    except Exception:
        return False


def _clean_env() -> dict:
    """给服务进程一份干净的代理环境

    为什么必须显式清：MCP server 常被 agent 拉起，而 agent 自己的进程里
    可能带着 http_proxy/https_proxy（沙箱、IDE 注入等）。app.py 顶部虽然
    也会清，但 yt-dlp 的 socks 支持是导入时初始化的，清晚了仍会继承，
    结果连 B站这种国内站都被塞进代理，报 `Unable to download video: [Errno 22]`。
    所以这里在**起进程之前**就把环境擦干净。
    """
    env = dict(os.environ)
    for k in ("http_proxy", "https_proxy", "all_proxy", "ftp_proxy",
              "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "FTP_PROXY"):
        env.pop(k, None)
    env.setdefault("NO_PROXY", "127.0.0.1,localhost,::1")
    env.setdefault("no_proxy", "127.0.0.1,localhost,::1")
    return env


def _ensure_service(wait: float = 25.0) -> bool:
    if _running():
        return True
    exe = next((p for p in _exe_candidates() if p.exists()), None)
    if exe:
        cmd = [str(exe)]
        cwd = str(exe.parent)
    else:
        # 没装安装版：退回源码模式（开发机）
        pyw = Path(sys.executable).with_name("pythonw.exe")
        app = Path(__file__).resolve().parent / "app.py"
        if not app.exists():
            app = (Path(__file__).resolve().parent.parent
                   / "youtube-audio-downloader" / "app.py")
        if not app.exists():
            return False
        cmd = [str(pyw if pyw.exists() else sys.executable), str(app)]
        cwd = str(app.parent)
    try:
        subprocess.Popen(cmd, cwd=cwd, env=_clean_env(),
                         creationflags=0x00000008 | 0x00000200,
                         stdin=subprocess.DEVNULL)
    except Exception:
        return False
    t0 = time.time()
    while time.time() - t0 < wait:
        if _running():
            return True
        time.sleep(0.5)
    return False


def _call(method: str, path: str, **kw) -> dict:
    """统一请求封装，失败时给出可读错误"""
    if not _ensure_service():
        return {"ok": False,
                "error": "音视频下载服务没在运行，且找不到程序文件。请先手动启动一次。"}
    try:
        # trust_env=False：忽略环境里的 http_proxy 等，127.0.0.1 必须直连
        r = requests.request(method, API + path, timeout=kw.pop("timeout", TIMEOUT),
                             proxies={"http": None, "https": None}, **kw)
    except requests.exceptions.Timeout:
        return {"ok": False, "error": "请求超时"}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    try:
        return r.json()
    except Exception:
        return {"ok": False, "error": f"返回不是 JSON (HTTP {r.status_code})",
                "text": r.text[:300]}


def _fmt_size(n) -> str:
    try:
        n = int(n)
    except Exception:
        return "?"
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def _lib_dir() -> Path | None:
    d = _call("GET", "/api/files").get("dir")
    return Path(d) if d else None


def _q(s: str) -> str:
    return requests.utils.quote(s, safe="")


# ============================================================
# 一、解析与下载
# ============================================================

@server.tool(
    description=(
        "解析链接信息：标题、上传者、时长、大小、站点。下载前先调这个确认。"
        "返回里附带 proxy_info，能看出当前代理是否可用（YouTube 需要代理）。"
    ),
    annotations=RO_OPEN,
)
def parse_link(url: str) -> dict:
    """解析链接

    Args:
        url: 视频链接（B站/网易云/YouTube/抖音 等 yt-dlp 支持的站点）
    """
    r = _call("POST", "/api/info", json={"url": url}, timeout=60)
    if r.get("ok"):
        try:
            px = _call("GET", "/api/detect-proxy", timeout=LONG_TIMEOUT)
            r["proxy_info"] = {"proxy": px.get("proxy"), "source": px.get("source")}
        except Exception:
            pass
    return r


@server.tool(
    description=(
        "下载音频为 MP3/WAV。内部等任务跑完再返回，不需要自己轮询。"
        "YouTube 需要本机代理在运行（自动探测常见端口），也可用 proxy 参数手动指定。"
    ),
    annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False,
                                idempotent_hint=False, open_world_hint=True),
)
def download_audio(
    url: str,
    format: str = "mp3",
    quality: str = "192",
    clip_start: str = "",
    clip_end: str = "",
    proxy: str = "",
    timeout_sec: int = 600,
) -> dict:
    """下载音频

    Args:
        url: 视频链接
        format: mp3 / wav（音频）或 mp4（视频，最高画质）
        quality: mp3 码率 128/192/320
        clip_start: 片段起点，如 "1:30"，留空表示整段
        clip_end: 片段终点，如 "2:00"
        proxy: 手动指定代理，如 "http://127.0.0.1:7890"；留空则自动探测
        timeout_sec: 最长等待秒数
    """
    body = {"url": url, "format": format, "quality": quality}
    if clip_start:
        body["clip_start"] = clip_start
    if clip_end:
        body["clip_end"] = clip_end
    if proxy:
        body["proxy"] = proxy

    r = _call("POST", "/api/download", json=body)
    if not r.get("ok"):
        return r
    tid = r.get("task_id")
    if not tid:
        return {"ok": False, "error": "没拿到任务 ID"}

    t0 = time.time()
    last = None
    while time.time() - t0 < min(timeout_sec, DOWNLOAD_TIMEOUT):
        s = _call("GET", f"/api/status/{tid}")
        task = s.get("task") or {}
        last = task
        status = task.get("status")
        if status in ("done", "error", "canceled", "cancelled"):
            if status == "done":
                name = task.get("file") or task.get("filename")
                path = task.get("path")
                if not path and name:
                    d = _lib_dir()
                    if d:
                        path = str(d / name)
                return {"ok": True, "file": name, "title": task.get("title"),
                        "path": path, "size": task.get("size"),
                        "proxy_used": task.get("proxy"),
                        "elapsed_sec": round(time.time() - t0, 1)}
            return {"ok": False, "status": status,
                    "error": task.get("error") or f"任务状态: {status}"}
        time.sleep(1.5)

    return {"ok": False, "error": f"等待超时（{timeout_sec}s），任务仍在跑",
            "task_id": tid, "last_status": (last or {}).get("status"),
            "hint": "可用 get_task_status 继续查，或 cancel_task 取消"}


@server.tool(
    description=(
        "批量下载：一次传多个链接，逐个串行跑（不并发，免得被封）。"
        "返回任务 ID 列表；用 get_queue / get_task_status 跟踪进度。"
        "注意：只入队，不等完成。"
    ),
    annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False,
                                idempotent_hint=False, open_world_hint=True),
)
def download_batch(
    urls: list[str],
    format: str = "mp3",
    quality: str = "192",
    proxy: str = "",
) -> dict:
    """批量下载

    Args:
        urls: 链接列表
        format: mp3 / wav（音频）或 mp4（视频，最高画质）
        quality: mp3 码率
        proxy: 手动指定代理；留空自动探测
    """
    if not urls:
        return {"ok": False, "error": "urls 不能为空"}
    body = {"urls": urls, "format": format, "quality": quality}
    if proxy:
        body["proxy"] = proxy
    return _call("POST", "/api/batch", json=body)


# ============================================================
# 二、任务管理
# ============================================================

@server.tool(description="查看下载队列快照：正在跑的、排队中的任务及进度。",
              annotations=RO)
def get_queue() -> dict:
    return _call("GET", "/api/queue")


@server.tool(description="查询单个任务的状态和进度（排队中/下载中/完成/失败）。",
              annotations=RO)
def get_task_status(task_id: str) -> dict:
    """查任务状态

    Args:
        task_id: download_audio 或 download_batch 返回的任务 ID
    """
    return _call("GET", f"/api/status/{_q(task_id)}")


@server.tool(
    description=(
        "【破坏性】取消任务。只能取消还在排队的；已经在执行的会返回 409，"
        "等它自己跑完。调用前请跟用户确认。"
    ),
    annotations=DANGER,
)
def cancel_task(task_id: str) -> dict:
    """取消排队中的任务

    Args:
        task_id: 任务 ID
    """
    return _call("POST", f"/api/cancel/{_q(task_id)}")


# ============================================================
# 三、音频分析
# ============================================================

@server.tool(
    description=(
        "分析音频的 BPM 与调式。file 可以是已下载库里的文件名，"
        "也可以是任意本地绝对路径（会自动上传分析，不落盘）。"
        "返回 bpm、key、camelot、confidence、loudness_db。"
    ),
    annotations=RO,
)
def analyze_audio(file: str) -> dict:
    """分析 BPM / 调式

    Args:
        file: 库内文件名，或本地文件的绝对路径
    """
    r = _call("POST", f"/api/analyze/{_q(file)}", timeout=120)
    if r.get("ok"):
        return r
    p = Path(file).expanduser()
    if not p.is_file():
        return {"ok": False, "error": f"文件不存在: {file}"}
    try:
        with open(p, "rb") as f:
            return _call("POST", "/api/analyze-upload",
                         files={"file": (p.name, f)}, timeout=180)
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


# ============================================================
# 四、文件库管理
# ============================================================

@server.tool(description="列出已下载的音频文件，附带已缓存的 BPM/调式。",
              annotations=RO)
def list_library(limit: int = 50) -> dict:
    """列出库文件

    Args:
        limit: 最多返回多少个
    """
    r = _call("GET", "/api/files")
    files = (r.get("files") or [])[:limit]
    for f in files:
        f["size_str"] = _fmt_size(f.get("size"))
    return {"ok": r.get("ok", False), "dir": r.get("dir"),
            "count": len(files), "files": files}


@server.tool(
    description=(
        "把库里的文件复制到指定位置（如桌面）。"
        "dest 给完整路径，或 dest_dir 只给目录（文件名保持不变）。"
    ),
    annotations=WRITE,
)
def export_file(file: str, dest: str = "", dest_dir: str = "") -> dict:
    """导出/复制库内文件到别处

    Args:
        file: 库内文件名
        dest: 目标完整路径（含文件名），优先使用
        dest_dir: 目标目录（只给目录时文件名保持不变）
    """
    d = _lib_dir()
    if not d:
        return {"ok": False, "error": "拿不到库目录"}
    src = d / file
    if not src.is_file():
        return {"ok": False, "error": f"库内没有这个文件: {file}"}

    if dest:
        target = Path(dest).expanduser()
    elif dest_dir:
        target = Path(dest_dir).expanduser() / src.name
    else:
        return {"ok": False, "error": "dest 和 dest_dir 至少给一个"}

    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, target)
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    return {"ok": True, "path": str(target), "size": target.stat().st_size,
            "size_str": _fmt_size(target.stat().st_size)}


@server.tool(
    description=(
        "【破坏性】永久删除库里的文件，不可恢复。"
        "调用前务必跟用户确认文件名。"
    ),
    annotations=DANGER,
)
def delete_file(file: str) -> dict:
    """删除库内文件（不可恢复）

    Args:
        file: 库内文件名
    """
    return _call("POST", f"/api/delete/{_q(file)}")


@server.tool(
    description=(
        "【破坏性】重命名库内文件，同名会被覆盖。"
        "只在 downloads 目录内改文件名，不能跨目录移动。"
    ),
    annotations=DANGER_NIDEM,
)
def rename_file(file: str, new_name: str) -> dict:
    """重命名库内文件

    Args:
        file: 原文件名
        new_name: 新文件名（不能含 \\ / : * ? \" < > |）
    """
    return _call("POST", f"/api/rename/{_q(file)}", json={"new_name": new_name})


@server.tool(
    description=(
        "在资源管理器里定位并选中某个文件（只开窗口，不改文件）。"
        "需要用户在电脑前看，无界面环境下意义不大。"
    ),
    annotations=RO,
)
def reveal_file(file: str) -> dict:
    """在资源管理器中显示文件

    Args:
        file: 库内文件名
    """
    return _call("POST", f"/api/reveal/{_q(file)}")


@server.tool(description="打开 downloads 目录（只开窗口，不改文件）。",
              annotations=RO)
def open_download_folder() -> dict:
    return _call("POST", "/api/open-folder")


@server.tool(
    description=(
        "用系统默认播放器播放库内文件（只开播放器，不改文件）。"
        "返回 play_url，也可以直接在浏览器里听。"
    ),
    annotations=RO,
)
def play_file(file: str) -> dict:
    """播放库内文件

    Args:
        file: 库内文件名
    """
    if not _ensure_service():
        return {"ok": False, "error": "服务没在运行"}
    url = f"{API}/api/play/{_q(file)}"
    # 这个接口返回的是音频二进制，不是 JSON，不能走 _call
    try:
        r = requests.get(url, timeout=TIMEOUT,
                         proxies={"http": None, "https": None})
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    if r.status_code != 200:
        try:
            return r.json()
        except Exception:
            return {"ok": False, "error": f"HTTP {r.status_code}"}
    return {"ok": True, "play_url": url,
            "content_type": r.headers.get("Content-Type"),
            "size": len(r.content), "size_str": _fmt_size(len(r.content))}


# ============================================================
# 五、ID3 标签
# ============================================================

@server.tool(
    description="读取音频文件的 ID3 标签（标题/歌手/专辑/年份/流派/BPM/调式）。",
    annotations=RO,
)
def get_tags(file: str) -> dict:
    """读 ID3 标签

    Args:
        file: 库内文件名
    """
    return _call("GET", f"/api/tags/{_q(file)}")


@server.tool(
    description=(
        "写入音频文件的 ID3 标签。只需传要改的字段，其余保持不变。"
        "会覆盖原值，不确定的话先用 get_tags 看一眼。"
    ),
    annotations=WRITE,
)
def set_tags(
    file: str,
    title: str = "",
    artist: str = "",
    album: str = "",
    albumartist: str = "",
    date: str = "",
    genre: str = "",
    bpm: str = "",
    key: str = "",
) -> dict:
    """写 ID3 标签

    Args:
        file: 库内文件名
        title: 标题
        artist: 歌手
        album: 专辑
        albumartist: 专辑艺术家
        date: 年份/日期
        genre: 流派
        bpm: BPM（数字字符串）
        key: 调式，如 "G# major"
    """
    body = {}
    for k, v in (("title", title), ("artist", artist), ("album", album),
                 ("albumartist", albumartist), ("date", date), ("genre", genre),
                 ("bpm", bpm), ("key", key)):
        if v:
            body[k] = v
    if not body:
        return {"ok": False, "error": "没有要修改的字段"}
    return _call("POST", f"/api/tags/{_q(file)}", json=body)


# ============================================================
# 六、Cookies
# ============================================================

@server.tool(
    description=(
        "自动获取 cookies（YouTube 触发机器人验证时需要）。"
        "会弹出一个独立浏览器窗口，用户在里面登录一次即可。"
        "这是交互操作，必须提醒用户配合。"
    ),
    annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False,
                                idempotent_hint=False, open_world_hint=True),
)
def auto_cookies(timeout_sec: int = 300) -> dict:
    """自动获取 cookies

    Args:
        timeout_sec: 等用户登录的最长秒数
    """
    r = _call("POST", "/api/cookies/auto")
    if not r.get("ok"):
        return r
    t0 = time.time()
    while time.time() - t0 < timeout_sec:
        s = _call("GET", "/api/cookies/auto")
        if not s.get("running"):
            return {"ok": bool(s.get("cookies")), "status": s.get("status")}
        time.sleep(2)
    return {"ok": False, "error": "等待登录超时"}


@server.tool(
    description="上传 cookies.txt（Netscape 格式），用浏览器扩展导出后用这个上传。",
    annotations=WRITE_IDEM,
)
def upload_cookies(content: str) -> dict:
    """上传 cookies

    Args:
        content: cookies.txt 的完整文本内容（Netscape 格式，以
                 "# Netscape HTTP Cookie File" 开头)
    """
    if not content or not content.strip():
        return {"ok": False, "error": "content 不能为空"}
    head = content[:600]
    if "# Netscape HTTP Cookie File" not in head and "\t" not in head:
        return {"ok": False,
                "error": "格式不像 cookies.txt（需 Netscape 格式）"}
    # 服务端接口收的是 multipart 文件，不是 JSON
    return _call("POST", "/api/cookies",
                 files={"file": ("cookies.txt", content.encode("utf-8"))})


@server.tool(
    description=(
        "【破坏性】清除已保存的 cookies。清除后 YouTube 需要重新登录。"
        "调用前跟用户确认。"
    ),
    annotations=DANGER,
)
def clear_cookies() -> dict:
    return _call("DELETE", "/api/cookies")


# ============================================================
# 七、服务与运维
# ============================================================

@server.tool(
    description=(
        "服务状态总览：分析引擎（Essentia/librosa）、ffmpeg、yt-dlp 版本、"
        "cookies 是否存在、库目录。只读。"
    ),
    annotations=RO,
)
def service_status() -> dict:
    cfg = _call("GET", "/api/config")
    eng = _call("GET", "/api/analyzer-status?diag=1")
    return {"ok": bool(cfg.get("ok")) and bool(eng.get("ok")),
            "config": cfg, "analyzer": eng}


@server.tool(
    description=(
        "探测可用代理：读系统代理设置、扫常见本地端口（7890/7897/10809/1080 等），"
        "并验证能否真正连通 YouTube。约 1-10 秒。"
    ),
    annotations=RO_OPEN,
)
def detect_proxy(force: bool = True) -> dict:
    """探测代理

    Args:
        force: True 忽略缓存重新探测
    """
    return _call("GET", f"/api/detect-proxy?force={'1' if force else '0'}",
                 timeout=LONG_TIMEOUT)


@server.tool(
    description=(
        "【破坏性】更新 yt-dlp 到最新版（pip install -U）。"
        "YouTube 改版导致解析失败时用。更新完建议调 restart_service 生效。"
        "会联网下载，约 1-5 分钟。"
    ),
    annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True,
                                idempotent_hint=True, open_world_hint=True),
)
def update_ytdlp() -> dict:
    return _call("POST", "/api/update", timeout=LONG_TIMEOUT + 60)


@server.tool(
    description=(
        "【破坏性】重启服务进程（更新 yt-dlp 后让新版本生效）。"
        "重启期间进行中的下载任务会中断，可能留下残缺文件。调用前跟用户确认。"
    ),
    annotations=DANGER_NIDEM,
)
def restart_service() -> dict:
    return _call("POST", "/api/restart")


if __name__ == "__main__":
    server.run("stdio")

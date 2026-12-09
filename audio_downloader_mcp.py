# -*- coding: utf-8 -*-
"""音频下载器 MCP Server

把本地「音频下载器」的 HTTP API 包成 MCP 工具，让 agent 可以直接调用：
解析链接 → 下载 → 分析 BPM/调式 → 写标签，一条链走完。

服务没起时会自动拉起（找已安装的程序 exe）。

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

API = "http://127.0.0.1:8000"
TIMEOUT = 30          # 普通请求超时
DOWNLOAD_TIMEOUT = 900  # 单个下载任务最长等待

server = MCPServer(
    name="audio-downloader",
    title="音频下载器",
    version="1.0.0",
    instructions=(
        "本地音频下载与分析工具。可以从 B站/网易云/YouTube/抖音 下载音频，"
        "并用 Essentia 分析 BPM 与调式（Camelot），写入 ID3 标签。"
        "需要服务在跑；如果没在跑会自动拉起。"
    ),
)


# ---------------- 服务发现与自启 ----------------

def _exe_candidates() -> list[Path]:
    """程序可能出现的位置"""
    cands = []
    for env in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        base = os.environ.get(env)
        if base:
            cands.append(Path(base) / "音频下载器" / "音频下载器.exe")
    # 开发机 / 绿色版常见位置
    here = Path(__file__).resolve().parent
    for rel in ("release/音频下载器/音频下载器.exe", "_install_test/音频下载器.exe"):
        cands.append(here / rel)
    cands.append(Path.home() / "Desktop" / "音频下载器" / "音频下载器.exe")
    return cands


def _running() -> bool:
    try:
        requests.get(f"{API}/api/analyzer-status", timeout=2)
        return True
    except Exception:
        return False


def _ensure_service(wait: float = 25.0) -> bool:
    """确保服务在跑；没跑就拉起来"""
    if _running():
        return True
    exe = next((p for p in _exe_candidates() if p.exists()), None)
    if not exe:
        return False
    try:
        subprocess.Popen([str(exe)], cwd=str(exe.parent),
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
                "error": "音频下载器服务没在运行，且找不到程序文件。请先手动启动一次。"}
    try:
        r = requests.request(method, API + path, timeout=kw.pop("timeout", TIMEOUT), **kw)
    except requests.exceptions.Timeout:
        return {"ok": False, "error": "请求超时"}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    try:
        return r.json()
    except Exception:
        return {"ok": False, "error": f"返回不是 JSON (HTTP {r.status_code})"}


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


# ---------------- 工具 ----------------

@server.tool(description="解析链接信息：标题、上传者、时长、大小、站点。下载前先调这个确认。")
def parse_link(url: str) -> dict:
    r = _call("POST", "/api/info", json={"url": url}, timeout=60)
    return r


@server.tool(description=(
    "下载音频为 MP3/WAV。内部会等任务跑完再返回，不需要自己轮询。"
    "支持 B站/网易云/YouTube/抖音 等 1000+ 站点。"
    "YouTube 需要本机代理软件在运行（程序会自动探测常见端口）。"
))
def download_audio(
    url: str,
    format: str = "mp3",
    quality: str = "192",
    clip_start: str = "",
    clip_end: str = "",
    timeout_sec: int = 600,
) -> dict:
    """下载音频

    Args:
        url: 视频链接
        format: mp3 或 wav
        quality: mp3 码率 128/192/320
        clip_start: 片段起点，如 "1:30"，留空表示整段
        clip_end: 片段终点，如 "2:00"
        timeout_sec: 最长等待秒数
    """
    body = {"url": url, "format": format, "quality": quality}
    if clip_start:
        body["clip_start"] = clip_start
    if clip_end:
        body["clip_end"] = clip_end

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
        if status in ("done", "error", "cancelled"):
            if status == "done":
                name = task.get("file") or task.get("filename")
                path = task.get("path")
                if not path and name:
                    # 任务里没存绝对路径，用库目录拼出来
                    info = _call("GET", "/api/files")
                    d = info.get("dir")
                    if d:
                        path = str(Path(d) / name)
                return {"ok": True, "file": name,
                        "title": task.get("title"), "path": path,
                        "elapsed_sec": round(time.time() - t0, 1)}
            return {"ok": False, "status": status,
                    "error": task.get("error") or f"任务状态: {status}"}
        time.sleep(1.5)

    return {"ok": False, "error": f"等待超时（{timeout_sec}s）",
            "task_id": tid, "last_status": (last or {}).get("status")}


@server.tool(description=(
    "分析音频的 BPM 与调式。file 可以是已下载库里的文件名，"
    "也可以是任意本地绝对路径（会自动上传分析）。"
    "返回 bpm、key、camelot、confidence。"
))
def analyze_audio(file: str) -> dict:
    r = _call("POST", f"/api/analyze/{requests.utils.quote(file, safe='')}", timeout=120)
    if r.get("ok"):
        return r

    # 不在库里 → 当作本地绝对路径上传分析
    p = Path(file).expanduser()
    if not p.is_file():
        return {"ok": False, "error": f"文件不存在: {file}"}
    try:
        with open(p, "rb") as f:
            up = _call("POST", "/api/analyze-upload",
                       files={"file": (p.name, f)}, timeout=180)
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    return up


@server.tool(description="列出已下载的音频文件，附带已缓存的 BPM/调式。")
def list_library(limit: int = 50) -> dict:
    r = _call("GET", "/api/files")
    files = (r.get("files") or [])[:limit]
    for f in files:
        f["size_str"] = _fmt_size(f.get("size"))
    return {"ok": r.get("ok", False), "dir": r.get("dir"), "count": len(files),
            "files": files}


@server.tool(description="读取音频文件的 ID3 标签（标题/歌手/专辑/年份/流派等）。")
def get_tags(file: str) -> dict:
    return _call("GET", f"/api/tags/{requests.utils.quote(file, safe='')}")


@server.tool(description=(
    "写入音频文件的 ID3 标签。只需传要改的字段，其余保持不变。"
    "bpm 和 key 也支持写入。"
))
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
    body = {}
    for k, v in (("title", title), ("artist", artist), ("album", album),
                 ("albumartist", albumartist), ("date", date), ("genre", genre),
                 ("bpm", bpm), ("key", key)):
        if v:
            body[k] = v
    if not body:
        return {"ok": False, "error": "没有要修改的字段"}
    return _call("POST", f"/api/tags/{requests.utils.quote(file, safe='')}", json=body)


@server.tool(description=(
    "自动获取 cookies（YouTube 触发机器人验证时需要）。"
    "会弹出一个独立浏览器窗口，用户在里面登录一次即可。"
    "这是交互操作，需用户配合。"
))
def auto_cookies(timeout_sec: int = 300) -> dict:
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


@server.tool(description="查看服务与分析引擎状态（Essentia 是否可用、代理探测等）。")
def service_status() -> dict:
    return _call("GET", "/api/analyzer-status?diag=1")


if __name__ == "__main__":
    server.run("stdio")

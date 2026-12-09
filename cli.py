#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""adl —— 音频下载器命令行客户端

给 agent / 脚本用的轻量封装，只依赖 requests。
服务没起会自动拉起。

用法：
    adl status
    adl info <url>
    adl dl <url> [--format mp3] [--quality 192] [--clip 0:10-0:40]
    adl analyze <文件>            # 库内文件名或任意本地路径
    adl ls [--limit 20]
    adl tags <文件>
    adl cookies                   # 自动获取 cookies（会弹浏览器）
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import quote

try:
    import requests
except ImportError:
    print("需要 requests：pip install requests", file=sys.stderr)
    raise SystemExit(1)

API = "http://127.0.0.1:8000"


def _exe_candidates():
    cands = []
    for env in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        base = os.environ.get(env)
        if base:
            cands.append(Path(base) / "音频下载器" / "音频下载器.exe")
    here = Path(__file__).resolve().parent
    for rel in ("../../../../youtube-audio-downloader/release/音频下载器/音频下载器.exe",):
        cands.append((here / rel).resolve())
    cands.append(Path.home() / "Desktop" / "音频下载器" / "音频下载器.exe")
    return cands


def running():
    try:
        requests.get(f"{API}/api/analyzer-status", timeout=2)
        return True
    except Exception:
        return False


def ensure_service(wait=25.0):
    if running():
        return True
    exe = next((p for p in _exe_candidates() if p.exists()), None)
    if not exe:
        return False
    subprocess.Popen([str(exe)], cwd=str(exe.parent),
                     creationflags=0x00000008 | 0x00000200,
                     stdin=subprocess.DEVNULL)
    t0 = time.time()
    while time.time() - t0 < wait:
        if running():
            return True
        time.sleep(0.5)
    return False


def call(method, path, **kw):
    if not ensure_service():
        return {"ok": False, "error": "服务没在运行，也找不到程序文件"}
    try:
        r = requests.request(method, API + path, timeout=kw.pop("timeout", 30), **kw)
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    try:
        return r.json()
    except Exception:
        return {"ok": False, "error": f"HTTP {r.status_code}"}


def out(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def cmd_status(_a):
    out(call("GET", "/api/analyzer-status?diag=1"))


def cmd_info(a):
    out(call("POST", "/api/info", json={"url": a.url}, timeout=60))


def cmd_dl(a):
    body = {"url": a.url, "format": a.format, "quality": a.quality}
    if a.clip:
        lo, _, hi = a.clip.partition("-")
        if lo:
            body["clip_start"] = lo
        if hi:
            body["clip_end"] = hi
    for k in ("clip_start", "clip_end"):
        if getattr(a, k, None):
            body[k] = getattr(a, k)

    r = call("POST", "/api/download", json=body, timeout=60)
    if not r.get("ok"):
        out(r)
        return 1
    tid = r.get("task_id")
    t0 = time.time()
    while time.time() - t0 < a.timeout:
        s = call("GET", f"/api/status/{tid}")
        t = s.get("task") or {}
        st = t.get("status")
        if st == "done":
            name = t.get("file")
            path = None
            if name:
                d = call("GET", "/api/files").get("dir")
                path = str(Path(d) / name) if d else None
            out({"ok": True, "file": name, "path": path,
                 "title": t.get("title"), "elapsed_sec": round(time.time() - t0, 1)})
            return 0
        if st in ("error", "cancelled"):
            out({"ok": False, "status": st, "error": t.get("error")})
            return 1
        time.sleep(1.5)
    out({"ok": False, "error": "超时", "task_id": tid})
    return 1


def cmd_analyze(a):
    r = call("POST", f"/api/analyze/{quote(a.file, safe='')}", timeout=120)
    if r.get("ok"):
        out(r)
        return 0
    p = Path(a.file).expanduser()
    if not p.is_file():
        out({"ok": False, "error": f"文件不存在: {a.file}"})
        return 1
    with open(p, "rb") as f:
        r2 = call("POST", "/api/analyze-upload", files={"file": (p.name, f)}, timeout=180)
    out(r2)
    return 0 if r2.get("ok") else 1


def cmd_ls(a):
    out(call("GET", "/api/files"))


def cmd_tags(a):
    out(call("GET", f"/api/tags/{quote(a.file, safe='')}"))


def cmd_cookies(a):
    r = call("POST", "/api/cookies/auto")
    if not r.get("ok"):
        out(r)
        return 1
    print("已弹出浏览器，请在里面登录 YouTube…", file=sys.stderr)
    t0 = time.time()
    while time.time() - t0 < a.timeout:
        s = call("GET", "/api/cookies/auto")
        if s.get("status"):
            print(f"  {s['status']}", file=sys.stderr)
        if not s.get("running"):
            out({"ok": bool(s.get("cookies")), "status": s.get("status")})
            return 0 if s.get("cookies") else 1
        time.sleep(2)
    out({"ok": False, "error": "超时"})
    return 1


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(prog="adl", description="音频下载器命令行")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="服务与引擎状态").set_defaults(fn=cmd_status)

    p = sub.add_parser("info", help="解析链接信息")
    p.add_argument("url")
    p.set_defaults(fn=cmd_info)

    p = sub.add_parser("dl", help="下载音频")
    p.add_argument("url")
    p.add_argument("--format", default="mp3", choices=["mp3", "wav"])
    p.add_argument("--quality", default="192", choices=["128", "192", "320"])
    p.add_argument("--clip", default="", help="片段，如 0:10-0:40")
    p.add_argument("--clip-start", dest="clip_start", default="")
    p.add_argument("--clip-end", dest="clip_end", default="")
    p.add_argument("--timeout", type=int, default=600)
    p.set_defaults(fn=cmd_dl)

    p = sub.add_parser("analyze", help="分析 BPM/调式")
    p.add_argument("file")
    p.set_defaults(fn=cmd_analyze)

    p = sub.add_parser("ls", help="列出已下载文件")
    p.set_defaults(fn=cmd_ls)

    p = sub.add_parser("tags", help="读取 ID3 标签")
    p.add_argument("file")
    p.set_defaults(fn=cmd_tags)

    p = sub.add_parser("cookies", help="自动获取 cookies")
    p.add_argument("--timeout", type=int, default=300)
    p.set_defaults(fn=cmd_cookies)

    a = ap.parse_args()
    return a.fn(a)


if __name__ == "__main__":
    raise SystemExit(main() or 0)

# -*- coding: utf-8 -*-
"""音频下载器 网页版启动器

双击这个 exe：
  1. 已在运行 → 直接打开浏览器
  2. 没在跑 → 后台启动服务，2 秒后自动打开浏览器

它只有几 MB，不是一个完整的程序 —— 真正的下载/分析逻辑跑在本机的
Python 服务里（用的是项目目录的 app.py）。

打包：
    pyinstaller --noconfirm --onefile --windowed --name "打开音频下载器" \
        --icon app.ico launcher_gui.py
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

URL = "http://127.0.0.1:8000"

PYW = r"C:\Users\gjh66\.workbuddy\binaries\python\envs\default\Scripts\pythonw.exe"
APP_PY = r"D:\WorkBuddydata\2026-10-13-00-15-56\youtube-audio-downloader\app.py"


def msg(text: str, title: str = "音频下载器", flags: int = 0x40) -> None:
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, text, title, flags)
    except Exception:
        pass


def running() -> bool:
    try:
        with urllib.request.urlopen(f"{URL}/api/config", timeout=1.5) as r:
            if r.status != 200:
                return False
            d = json.loads(r.read().decode("utf-8", "ignore"))
            return bool(d.get("ok"))
    except Exception:
        return False


def main() -> int:
    # 1) 已经在跑，直接开浏览器
    if running():
        webbrowser.open(URL)
        return 0

    # 2) 检查依赖是否就位
    if not Path(PYW).exists():
        msg(f"找不到 Python 运行时：\n{PYW}\n\n请确认 WorkBuddy 环境完好。", "启动失败", 0x10)
        return 1
    if not Path(APP_PY).exists():
        msg(f"找不到程序文件：\n{APP_PY}", "启动失败", 0x10)
        return 1

    # 3) 后台起服务
    try:
        subprocess.Popen([PYW, APP_PY, "--open"],
                         cwd=str(Path(APP_PY).parent),
                         creationflags=0x00000008 | 0x00000200,
                         stdin=subprocess.DEVNULL)
    except Exception as e:
        msg(f"启动服务失败：\n{type(e).__name__}: {e}", "启动失败", 0x10)
        return 1

    # 4) 等它就绪，再兜底开一次浏览器（app.py 自己也会开，双保险无副作用）
    for _ in range(40):
        if running():
            webbrowser.open(URL)
            return 0
        time.sleep(0.5)

    msg("服务启动超时。\n可以查看项目目录下的 web.log 排查。", "启动失败", 0x30)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

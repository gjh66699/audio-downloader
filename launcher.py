#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
音频下载器 · 桌面启动器

双击即用：
  1) 探测 127.0.0.1:8000 是否已有服务在跑
  2) 没有 -> 用后台无窗口方式拉起 app.py
  3) 服务就绪后，开一个原生桌面窗口（WebView2）
  4) 若 WebView 不可用，自动降级为默认浏览器打开

打包成 exe 后放在项目根目录（与 app.py 同级）即可。
"""
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

PORT = 8000
BASE_URL = f"http://127.0.0.1:{PORT}"


def project_root() -> Path:
    """定位项目根目录：exe/脚本 所在目录，且必须能找到 app.py"""
    candidates = []
    if getattr(sys, "frozen", False):
        # PyInstaller 打包后：优先 exe 所在目录
        candidates.append(Path(sys.executable).resolve().parent)
    candidates.append(Path(__file__).resolve().parent)
    for c in candidates:
        if (c / "app.py").exists():
            return c
    # 兜底：都找不到就返回第一个候选（错误信息靠下层报）
    return candidates[0]


ROOT = project_root()
APP_PY = ROOT / "app.py"


def find_pythonw() -> str | None:
    """找一个用来跑 app.py 的 pythonw.exe（无控制台窗口）"""
    cands = [
        # 当前解释器（未打包时就是它自己）
        Path(sys.executable).with_name("pythonw.exe"),
        # 环境变量指定的 pythonw（自定义环境用）
        Path(os.environ["YT_PYTHONW"]) if os.environ.get("YT_PYTHONW") else None,
    ]
    for c in cands:
        if c and c.exists():
            return str(c)
    # PATH 里找
    import shutil
    for name in ("pythonw.exe", "pythonw", "python.exe"):
        p = shutil.which(name)
        if p:
            return p
    return None


def service_alive(timeout: float = 1.5) -> bool:
    """端口通了 + /api/config 返回我们的特征字段，才算服务活着"""
    try:
        with urllib.request.urlopen(f"{BASE_URL}/api/config", timeout=timeout) as r:
            return r.status == 200 and b"download_dir" in r.read(4000)
    except Exception:
        return False


def port_busy() -> bool:
    """端口是否有程序占用（不看是不是我们的）"""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(0.6)
    try:
        return s.connect_ex(("127.0.0.1", PORT)) == 0
    finally:
        s.close()


def start_service() -> bool:
    """后台启动 app.py，返回是否成功拉起进程"""
    py = find_pythonw()
    if not py:
        return False
    if not APP_PY.exists():
        return False
    # DETACHED_PROCESS + CREATE_NO_WINDOW：完全脱离父进程，关掉启动器也不影响服务
    flags = 0
    if os.name == "nt":
        flags = 0x00000008 | 0x08000000  # DETACHED_PROCESS | CREATE_NO_WINDOW
    try:
        subprocess.Popen(
            [py, str(APP_PY)],
            cwd=str(ROOT),
            creationflags=flags,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
        )
        return True
    except Exception:
        return False


def wait_ready(seconds: float = 25.0) -> bool:
    """轮询等服务起来（首次启动要加载 yt-dlp，稍慢）"""
    deadline = time.time() + seconds
    while time.time() < deadline:
        if service_alive(timeout=1.0):
            return True
        time.sleep(0.35)
    return False


def open_window() -> bool:
    """用 WebView2 开一个原生窗口；失败返回 False 由调用方降级"""
    try:
        import webview
    except Exception:
        return False
    try:
        webview.create_window(
            "音频下载器",
            BASE_URL,
            width=1180,
            height=860,
            min_size=(900, 640),
            text_select=True,
        )
        webview.start()  # 阻塞到窗口关闭
        return True
    except Exception:
        return False


def main():
    # 1) 已有服务：直接开窗
    if not service_alive():
        # 2) 端口被别的程序占着，且不是我们的 -> 给出提示后仍然尝试打开（可能用户自己改了服务）
        if port_busy():
            print(f"端口 {PORT} 被其他程序占用，请先关闭它。")
            # 不直接退出，浏览器可能有旧服务
        else:
            if not start_service():
                print("启动服务失败：找不到 pythonw.exe 或 app.py 不存在。")
                print(f"项目目录: {ROOT}")
                try:
                    input("按回车退出…")
                except Exception:
                    pass
                return
            if not wait_ready():
                print("服务启动超时，请稍后重试，或手动运行 启动服务.cmd 查看报错。")
                try:
                    input("按回车退出…")
                except Exception:
                    pass
                return

    # 3) 开窗口，失败降级浏览器
    if not open_window():
        import webbrowser
        webbrowser.open(BASE_URL)
        # 浏览器模式下等待用户确认，避免双击后黑框一闪而过
        try:
            time.sleep(1.0)
        except Exception:
            pass


if __name__ == "__main__":
    main()

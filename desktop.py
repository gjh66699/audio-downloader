#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
音频下载器 · 桌面程序入口（单进程）

双击即用，不需要单独起服务：
  ┌─ 后台线程：waitress 监听 127.0.0.1:8000（被占则自动顺延）
  └─ 主线程：WebView2 原生窗口显示界面

启动顺序经过专门优化（2026-11-15）：
  1. 单实例互斥量 —— 连点多次只会有一个真服务，其余直接连上去
  2. 先起 waitress（端口立即可响应），numba 预热丢到它后面
     ← 以前预热挡在 serve 前面，导致端口已 bind 但 6-9 秒不响应 HTTP，
       用户以为没反应又点一次，第二个进程 bind 失败就弹"端口被占用"
  3. 端口被别的程序占了 → 自动换下一个可用端口，不再弹错误框

若已有本程序的服务在跑，就直接连上去开窗，不再重复启动。
"""
import ctypes
import os
import socket
import sys
import threading
import time
import urllib.request
from pathlib import Path

PORT = 8000
PORT_TRIES = 20          # 8000 被占时，往后最多试 20 个端口
APP_TITLE = "音频下载器"
MUTEX_NAME = "AudioDownloader_SingleInstance_v1"


def app_dir() -> Path:
    """exe / 脚本 所在目录（可写：downloads、cookies、tools 都在这）"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


APP_DIR = app_dir()
LOG_FILE = APP_DIR / "desktop.log"

# numba 的 JIT 缓存：源码模式设了这一项能把 warmup 从 10.4s 降到 4.4s。
# 打包模式不生效 —— librosa 的 .py 在 PyInstaller 的 PYZ 里，numba 的
# cache=True 需要磁盘上的源文件才能写缓存，frozen 下只能靠 OS 文件缓存
# （实测二次启动 warmup 15.8s → 4.2s，就是这么来的）。留着无害。
_NB_CACHE = APP_DIR / "_nbcache"
try:
    _NB_CACHE.mkdir(exist_ok=True)
    os.environ.setdefault("NUMBA_CACHE_DIR", str(_NB_CACHE))
except OSError:
    pass

# 运行时端口（服务真起来后由 start_server_thread 写成实际值）
_ACTUAL_PORT = PORT


def log(msg: str):
    """写日志到 desktop.log（windowed 模式没有控制台，靠它排查）"""
    try:
        import datetime
        ts = datetime.datetime.now().strftime("%H:%M:%S")
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"[{ts}] {msg}\n")
    except Exception:
        pass


def base_url(port: int | None = None) -> str:
    return f"http://127.0.0.1:{port or _ACTUAL_PORT}"


def service_alive(port: int | None = None, timeout: float = 1.2) -> bool:
    try:
        with urllib.request.urlopen(f"{base_url(port)}/api/config", timeout=timeout) as r:
            return r.status == 200 and b"download_dir" in r.read(4000)
    except Exception:
        return False


def port_open(port: int, timeout: float = 0.05) -> bool:
    """裸 TCP 探测：端口上有没有人在监听（比直接发 HTTP 快得多）

    Windows 上连一个空端口要 ~60ms 才返回 ECONNREFUSED，发 HTTP 还要再叠一层
    header 解析，20 个端口能拖到 7 秒。这里先探通再发请求。
    """
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        return s.connect_ex(("127.0.0.1", port)) == 0
    except Exception:
        return False
    finally:
        s.close()


def find_running_instance(limit: int = PORT_TRIES) -> int | None:
    """扫一遍端口，看哪个是我们自己的服务（换端口/旧版实例留驻后用）

    只对"确实有人在监听"的端口发 HTTP —— 空端口一个都不碰。
    """
    for p in range(PORT, PORT + limit):
        if port_open(p) and service_alive(p, timeout=0.6):
            return p
    return None


# ---------------- 单实例：命名互斥量 ----------------
# 比"探测端口"可靠得多：探测在服务还没 ready 时会误判成"端口被别人占了"，
# 这正是之前连点两下就弹错误框的根因。
_MUTEX_HANDLE = None


def acquire_mutex() -> bool:
    """拿到互斥量返回 True；已被别的实例持有返回 False"""
    global _MUTEX_HANDLE
    try:
        k32 = ctypes.windll.kernel32
        h = k32.CreateMutexW(None, True, MUTEX_NAME)
        err = k32.GetLastError()
        if h:
            _MUTEX_HANDLE = h
        return err != 183          # ERROR_ALREADY_EXISTS
    except Exception:
        return True                # 非 Windows 或调用失败：不做限制


def bind_available_socket() -> tuple[socket.socket | None, int]:
    """从 PORT 开始找一个能绑的端口，返回 (socket, port)

    找不到返回 (None, PORT)。不设 SO_REUSEADDR —— Windows 上它允许两个进程
    同时绑同一端口，双实例并存会让连接被随机分走、页面报 Failed to fetch。
    """
    for p in range(PORT, PORT + PORT_TRIES):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind(("127.0.0.1", p))
            s.listen(128)
            return s, p
        except OSError:
            s.close()
    return None, PORT


def start_server_thread(sock: socket.socket, port: int) -> bool:
    """在后台线程起 waitress（先 serve，再预热）；成功返回 True"""
    global _ACTUAL_PORT
    _ACTUAL_PORT = port

    # 延迟导入：yt-dlp 已改成 app 内延迟加载，这里只剩 flask + 少量模块
    try:
        import app as backend
    except Exception as e:
        _fatal(f"加载后端失败：{e}")
        return False

    def _run():
        # ① 先把 HTTP 服务跑起来 —— 端口立刻能响应，窗口可以马上加载
        try:
            from waitress import serve
            log(f"waitress 启动 port={port}")
            serve(backend.app, sockets=[sock], threads=8)
            return
        except ImportError:
            pass
        except Exception as e:
            log(f"waitress 失败: {e}")
        try:
            log("降级 flask 内置服务器")
            backend.app.run(host="127.0.0.1", port=port,
                            debug=False, threaded=True, use_reloader=False)
        except Exception as e2:
            log(f"flask 也失败: {e2}")
            _fatal(f"服务启动失败：{e2}")

    def _warm():
        # ② 错开首屏渲染再预热 numba：首屏要读文件列表、拉配置，别跟它抢 CPU
        time.sleep(2.5)
        try:
            import analyzer
            t0 = time.time()
            ok = analyzer.warmup()
            log(f"分析引擎预热{'完成' if ok else '失败'} {time.time() - t0:.1f}s")
        except Exception as e:
            log(f"分析引擎预热异常: {e}")

    threading.Thread(target=_run, daemon=True, name="wsgi").start()
    threading.Thread(target=_warm, daemon=True, name="warmup").start()
    return True


def wait_ready(seconds: float = 20.0) -> bool:
    deadline = time.time() + seconds
    while time.time() < deadline:
        if service_alive(timeout=0.8):
            return True
        time.sleep(0.15)
    return False


def _fatal(msg: str):
    """无控制台时用系统弹窗报错，否则 print"""
    print(msg, file=sys.stderr)
    try:
        ctypes.windll.user32.MessageBoxW(0, msg, APP_TITLE, 0x10)
    except Exception:
        pass


def icon_path() -> str | None:
    """窗口图标：打包后从解包目录取，源码运行时取同目录 app.ico"""
    for base in (Path(getattr(sys, "_MEIPASS", "")), APP_DIR):
        if not str(base):
            continue
        p = base / "app.ico"
        if p.exists():
            return str(p)
    return None


def open_window() -> bool:
    try:
        import webview
    except Exception as e:
        _fatal(f"缺少 webview 组件：{e}")
        return False
    try:
        webview.create_window(
            APP_TITLE,
            base_url(),
            width=1160,
            height=850,
            min_size=(880, 620),
            text_select=True,
            background_color="#0a0a0a",
        )
        webview.start(icon=icon_path())  # 阻塞直到窗口关闭
        return True
    except Exception as e:
        print(f"窗口打开失败，改用浏览器：{e}", file=sys.stderr)
        return False


def main():
    global _ACTUAL_PORT
    t_start = time.time()
    log("=" * 40)
    log(f"启动 APP_DIR={APP_DIR}")

    # ---- ① 抢单实例锁（几乎是瞬时的）----
    got_lock = acquire_mutex()

    # ---- ② 已有服务在跑？直接连上去 ----
    # 两种情况：①锁被别人拿着（另一个实例正在启动/已启动）
    #           ②锁拿得到，但旧版本实例还占着端口（没有互斥量的老程序）
    live_port = None
    if port_open(PORT) or not got_lock:
        live_port = find_running_instance()
    if live_port:
        _ACTUAL_PORT = live_port
        log(f"发现已在运行的服务 port={live_port}，直接开窗")
        if not open_window():
            import webbrowser
            webbrowser.open(base_url())
            time.sleep(1.2)
        log("退出")
        return

    # ---- ③ 锁抢不到、也没扫到服务：等另一个实例启动完成 ----
    if not got_lock:
        log("另一个实例正在启动，等它就绪后连上去")
        if wait_ready(seconds=30):
            _ACTUAL_PORT = find_running_instance() or PORT
            log(f"另一实例已就绪 port={_ACTUAL_PORT}")
            if not open_window():
                import webbrowser
                webbrowser.open(base_url())
                time.sleep(1.2)
        else:
            _fatal("另一个实例启动失败，请查看 desktop.log 后重试。")
        log("退出")
        return

    # ---- ④ 绑端口（8000 被占就顺延，不再弹错误框）----
    sock, port = bind_available_socket()
    if sock is None:
        _fatal(f"端口 {PORT}-{PORT + PORT_TRIES - 1} 全部被占用，无法启动服务。")
        return
    if port != PORT:
        log(f"端口 {PORT} 被其他程序占用，改用 {port}")
    _ACTUAL_PORT = port

    # ---- ⑤ 起服务（waitress 先行，预热后置）----
    if not start_server_thread(sock, port):
        return
    log("服务线程已起，等待就绪")
    if not wait_ready():
        _fatal("服务启动超时。请检查是否有杀毒软件拦截，或改用 启动服务.cmd 查看详细报错。")
        return
    log(f"服务就绪 {time.time() - t_start:.1f}s")

    # ---- ⑥ 开窗 ----
    log("打开窗口")
    if not open_window():
        log("窗口失败，降级浏览器")
        import webbrowser
        webbrowser.open(base_url())
        time.sleep(1.2)
    log("退出")


if __name__ == "__main__":
    main()

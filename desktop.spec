# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller 打包配置：音频下载器（单进程桌面程序）

产物：dist/音频下载器.exe
运行：build_exe.bat 或
      pyinstaller desktop.spec --noconfirm
"""
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH)  # noqa: F821  (SPECPATH 由 PyInstaller 注入)

datas = [
    (str(ROOT / "index.html"), "."),
    (str(ROOT / "app.ico"), "."),
]
# 注意：绝对不要把 cookies.txt 打进包里！
# 那是用户的账号凭证，泄露出去等于把账号送人。
# cookies 在运行时由用户自己放置（界面「自动获取」或手动上传）。
# yt-dlp-ejs 的挑战脚本是 .js 数据文件，必须一起打进去
datas += collect_data_files("yt_dlp_ejs")
# imageio-ffmpeg 的 ffmpeg 可执行文件
datas += collect_data_files("imageio_ffmpeg")
# soundfile 走 libsndfile_x64.dll 直读 mp3/wav/flac/ogg，是单文件模块 + 数据目录
datas += collect_data_files("_soundfile_data")
# Essentia 官方预编译二进制（算 BPM 与调式，最准的那条路）
for f in (ROOT / "tools" / "essentia").glob("*"):
    if f.is_file():
        datas.append((str(f), "tools/essentia"))
# ffmpeg + ffprobe 完整组合：处理 YouTube 的 webm/opus 必须有 ffprobe，
# imageio-ffmpeg 只给 ffmpeg 不给 ffprobe，会报 "unable to obtain codec"
for f in (ROOT / "tools" / "ffmpeg").glob("*"):
    if f.is_file():
        datas.append((str(f), "tools/ffmpeg"))

hiddenimports = [
    "waitress",
    "flask",
    "yt_dlp",
    "yt_dlp_ejs",
    "webview",
    "webview.platforms.edgechromium",
    "clr_loader",
    "pythonnet",
    "mutagen",
    "mutagen.id3",
    "mutagen.mp3",
    "mutagen.wave",
    "analyzer",
    "tagger",
    # soundfile 直读音频（analyzer 里按后缀动态 import，静态分析抓不到）
    "soundfile",
    "_soundfile_data",
    # get_cookies.py 用 CDP 读浏览器 cookie
    "get_cookies",
    "websocket",
    # SOCKS5 代理支持：yt-dlp 走 socks5:// 时需要 PySocks，
    # 不显式收集的话打包版会报 [Errno 22] Invalid argument
    "socks",
    "sockshandler",
    # librosa 分析链：numba/llvmlite 走 JIT，必须显式收集
    "librosa",
    "numba",
    "llvmlite",
    "scipy.signal",
    "scipy.fft",
    "scipy.ndimage",
    "scipy.interpolate",
    "scipy.sparse",
    "sklearn",
] + collect_submodules("yt_dlp.extractor") \
  + collect_submodules("librosa") \
  + collect_submodules("numba.core") \
  + collect_submodules("llvmlite")

excludes = [
    "tkinter", "pydoc_data", "test",
    # numpy 现在是 BPM/调式分析的核心依赖，不能排除
    "pandas", "matplotlib", "PIL.ImageQt",
    "PyQt5", "PyQt6", "PySide2", "PySide6", "wx",
    "IPython", "notebook", "jupyter",
    # 注意：scipy 子模块不能排除——numba 依赖 scipy.spatial，排除会导致运行时报错
    # librosa 的显示/示例数据模块
    "librosa.display", "librosa.util.example_data",
    # numba 的测试（注意：numba.cuda 不能排除，numba._devicearray 是核心导入路径）
    "numba.tests",
    # 环境里装了但本程序完全用不到的巨型包：
    # torch 会被 sklearn 的 hook 顺带拖进来（4.2GB），必须显式排除
    "torch", "torchvision", "torchaudio", "torchcrepe",
    "pyarrow", "polars", "_polars_runtime_32", "_polars_runtime_64",
    "onnxruntime", "onnx", "transformers",
    "boto3", "botocore", "s3transfer",
    "audio_separator", "rmvpe_onnx", "onnx2torch",
    "tensorflow", "keras",
    # ---- 以下为体积优化（已验证屏蔽后主链路正常）----
    # librosa 只有 segment.py / decompose.py 在「函数体内」才 import sklearn，
    # 本程序只调 beat_track / chroma / harmonic，永远走不到那些分支
    "sklearn",
    # PIL 只有 make_icon.py 生成图标时用，运行时完全不碰
    "PIL",
    # cryptography 只有 khanacademy 提取器用（且要显式 import 才触发）
    # 注意：cffi 绝对不能排除！clr_loader.ffi 的 import 链要它，
    # 排了之后 pythonnet 起不来 → WebView2 窗口创建失败 → 降级浏览器后进程立刻退出
    "cryptography",
    # lxml 在 yt-dlp 源码里零引用
    "lxml",
    # Cython 是编译期工具，运行时不需要
    "Cython", "pyximport",
    # secretstorage 是 Linux 的 keyring 后端，Windows 无关
    "secretstorage", "jeepney", "dbus",
    # 其它零碎
    # 注意：distutils 不能排除——PyInstaller 自己的 hook 会 target 它，
    # 排了会报 'Target module "distutils" already imported as ExcludedModule'
    "psutil", "paramiko", "nacl", "orjson",
]

a = Analysis(  # noqa: F821
    [str(ROOT / "desktop.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)

pyz = PYZ(a.pure)  # noqa: F821

exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="音频下载器",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon=str(ROOT / "app.ico") if (ROOT / "app.ico").exists() else None,
)

coll = COLLECT(  # noqa: F821
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="音频下载器",
)

# -*- coding: utf-8 -*-
"""音频下载器 安装程序（轻量版，不依赖 tkinter / Inno Setup）

用 Windows 原生 API（ctypes MessageBox）做交互，PyInstaller 打包后约 8MB。
数据在 data.zip 里，安装时解压。

安装到 %LOCALAPPDATA%\\Programs\\音频下载器，**不需要管理员权限**。

命令行：
    <本程序>.exe              图形安装
    <本程序>.exe --silent     静默安装
"""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import zipfile
from pathlib import Path

APP_NAME = "音频下载器"
APP_VERSION = "1.0.1"
APP_EXE = "音频下载器.exe"
UNINST_KEY = rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{APP_NAME}"

MB_OK = 0x0
MB_YESNO = 0x4
MB_ICONINFO = 0x40
MB_ICONWARNING = 0x30
MB_ICONERROR = 0x10
IDYES = 6


def msg(text: str, title: str = APP_NAME, flags: int = MB_OK | MB_ICONINFO) -> int:
    try:
        return ctypes.windll.user32.MessageBoxW(0, text, title, flags)
    except Exception:
        return 0


def base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def default_target() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData/Local")
    return Path(base) / "Programs" / APP_NAME


def find_data_zip() -> Path | None:
    # 1) 内嵌模式：PyInstaller --onefile 会把 data.zip 解到 _MEIPASS
    mp = getattr(sys, "_MEIPASS", None)
    if mp:
        p = Path(mp) / "data.zip"
        if p.exists():
            return p
    # 2) 外挂模式：和安装程序放同一目录
    for name in ("data.zip", f"{APP_NAME}_data.zip"):
        p = base_dir() / name
        if p.exists():
            return p
    return None


def make_shortcut(lnk: Path, target: Path, workdir: Path, desc: str) -> bool:
    ps = (
        f"$s=(New-Object -COM WScript.Shell).CreateShortcut('{lnk}');"
        f"$s.TargetPath='{target}';$s.WorkingDirectory='{workdir}';"
        f"$s.IconLocation='{target},0';$s.Description='{desc}';$s.Save()"
    )
    try:
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                       capture_output=True, creationflags=0x08000000, timeout=30)
        return lnk.exists()
    except Exception:
        return False


def write_uninstall(target: Path):
    bat = target / "卸载.bat"
    bat.write_text(
        "@echo off\r\n"
        "chcp 65001 >nul\r\n"
        f"echo 正在卸载 {APP_NAME}...\r\n"
        "timeout /t 2 >nul\r\n"
        f'reg delete "{UNINST_KEY}" /f >nul 2>nul\r\n'
        f'del "%USERPROFILE%\\Desktop\\{APP_NAME}.lnk" >nul 2>nul\r\n'
        f'del "%APPDATA%\\Microsoft\\Windows\\Start Menu\\Programs\\{APP_NAME}.lnk" >nul 2>nul\r\n'
        'cd /d "%TEMP%"\r\n'
        f'rmdir /s /q "{target}"\r\n',
        encoding="utf-8")

    try:
        import winreg
        size = sum(f.stat().st_size for f in target.rglob("*") if f.is_file())
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, UNINST_KEY) as k:
            winreg.SetValueEx(k, "DisplayName", 0, winreg.REG_SZ, APP_NAME)
            winreg.SetValueEx(k, "DisplayVersion", 0, winreg.REG_SZ, APP_VERSION)
            winreg.SetValueEx(k, "InstallLocation", 0, winreg.REG_SZ, str(target))
            winreg.SetValueEx(k, "UninstallString", 0, winreg.REG_SZ, str(bat))
            winreg.SetValueEx(k, "DisplayIcon", 0, winreg.REG_SZ, str(target / APP_EXE))
            try:
                winreg.SetValueEx(k, "EstimatedSize", 0, winreg.REG_DWORD, int(size // 1024))
            except Exception:
                pass
            winreg.SetValueEx(k, "NoModify", 0, winreg.REG_DWORD, 1)
            winreg.SetValueEx(k, "NoRepair", 0, winreg.REG_DWORD, 1)
    except Exception:
        pass


def do_install(target: Path, log: list[str]) -> bool:
    z = find_data_zip()
    log.append(f"data_zip={z}")
    if not z:
        return False
    target.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(z) as zf:
        zf.extractall(target)
    log.append("解压完成")
    exe = target / APP_EXE
    if not exe.exists():
        log.append("ERROR: 没找到主程序")
        return False

    desk = Path(os.environ.get("USERPROFILE", "")) / "Desktop" / f"{APP_NAME}.lnk"
    start = (Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu"
             f"/Programs/{APP_NAME}.lnk")
    start.parent.mkdir(parents=True, exist_ok=True)
    log.append(f"desktop_lnk={make_shortcut(desk, exe, target, APP_NAME)}")
    log.append(f"start_lnk={make_shortcut(start, exe, target, APP_NAME)}")

    (target / "downloads").mkdir(exist_ok=True)
    write_uninstall(target)
    log.append("注册表写入完成")
    return True


def silent_install() -> int:
    log = []
    ok = do_install(default_target(), log)
    try:
        (base_dir() / "install_log.txt").write_text("\n".join(log), encoding="utf-8")
    except Exception:
        pass
    return 0 if ok else 1


def gui_install() -> int:
    z = find_data_zip()
    if not z:
        msg(f"没找到 data.zip。\n请把安装程序和 data.zip 放在同一个目录：\n{base_dir()}",
            "缺少数据文件", MB_OK | MB_ICONERROR)
        return 1

    target = default_target()
    if not msg(f"将安装到：\n{target}\n\n"
               f"安装到当前用户目录，不需要管理员权限。\n"
               f"（约 357 MB，需要半分钟）\n\n继续吗？",
               f"{APP_NAME} {APP_VERSION} 安装", MB_YESNO | MB_ICONINFO) == IDYES:
        return 0

    if target.exists() and any(target.iterdir()):
        if msg(f"{target} 不是空目录，继续会覆盖同名文件。继续吗？",
               "目录非空", MB_YESNO | MB_ICONWARNING) != IDYES:
            return 0

    msg("正在安装，请稍候…（安装完会自动提示）", APP_NAME)
    log = []
    ok = do_install(target, log)
    try:
        (base_dir() / "install_log.txt").write_text("\n".join(log), encoding="utf-8")
    except Exception:
        pass

    if not ok:
        msg("安装失败。详情见安装程序目录下的 install_log.txt", "安装失败",
            MB_OK | MB_ICONERROR)
        return 1

    exe = target / APP_EXE
    if msg(f"安装完成。\n\n位置：{target}\n桌面和开始菜单已添加快捷方式。\n\n现在启动吗？",
           "安装完成", MB_YESNO | MB_ICONINFO) == IDYES:
        try:
            subprocess.Popen([str(exe)], cwd=str(target),
                             creationflags=0x00000008 | 0x00000200,
                             stdin=subprocess.DEVNULL)
        except Exception:
            pass
    return 0


def main() -> int:
    if "--silent" in sys.argv:
        return silent_install()
    return gui_install()


if __name__ == "__main__":
    raise SystemExit(main())

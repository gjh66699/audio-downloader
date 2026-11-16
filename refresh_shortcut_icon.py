# -*- coding: utf-8 -*-
"""把桌面快捷方式的图标指向 app.ico 本身，并强制 Shell 刷新

为什么不能只靠 exe 内嵌图标：
  Windows 的图标缓存是按「文件路径 + 图标索引」建索引的，**不看文件内容有没有变**。
  exe 路径没变、索引还是 0 → 命中 11-15 那份旧缓存，于是永远显示老图标。
  改 lnk 的 IconLocation 到一个新的路径（app.ico），缓存键就变了，必然重新读图。

用法：
  python refresh_shortcut_icon.py            # 默认改桌面的 音频下载器.lnk
"""
import ctypes
import os
import sys
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ICO = ROOT / "release" / "音频下载器" / "app.ico"
LNK = Path(os.path.expanduser("~")) / "Desktop" / "音频下载器.lnk"

SHCNE_ASSOCCHANGED = 0x08000000
SHCNF_IDLIST = 0x0000


def set_icon(lnk: Path, ico: Path) -> bool:
    import pythoncom
    from win32com.shell import shell

    sh = pythoncom.CoCreateInstance(
        shell.CLSID_ShellLink, None,
        pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink)
    p = sh.QueryInterface(pythoncom.IID_IPersistFile)
    p.Load(str(lnk), 0)
    sh.SetIconLocation(str(ico), 0)
    p.Save(str(lnk), 0)
    return True


def notify_shell():
    """告诉 Explorer 关联变了，重读图标"""
    ctypes.windll.shell32.SHChangeNotify(
        SHCNE_ASSOCCHANGED, SHCNF_IDLIST, None, None)


def main() -> int:
    lnk = Path(sys.argv[1]) if len(sys.argv) > 1 else LNK
    ico = Path(sys.argv[2]) if len(sys.argv) > 2 else ICO
    if not lnk.is_file():
        print(f"找不到快捷方式：{lnk}")
        return 1
    if not ico.is_file():
        print(f"找不到图标：{ico}")
        return 1

    set_icon(lnk, ico)
    notify_shell()
    print(f"已把 {lnk.name} 的图标改为 {ico}")

    # 读回来确认
    import pythoncom
    from win32com.shell import shell
    sh = pythoncom.CoCreateInstance(
        shell.CLSID_ShellLink, None,
        pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink)
    sh.QueryInterface(pythoncom.IID_IPersistFile).Load(str(lnk), 0)
    loc, idx = sh.GetIconLocation()
    print(f"  当前 IconLocation = {loc}, {idx}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

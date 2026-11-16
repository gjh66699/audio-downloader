# -*- coding: utf-8 -*-
"""创建桌面快捷方式（Shell Link COM 接口）

安装包会自动创建快捷方式，这个脚本是给"源码运行 / 绿色版"的用户用的。
"""
import os
import sys
from pathlib import Path


def main():
    exe = str(Path(__file__).resolve().parent / "音频下载器.exe")
    if not os.path.exists(exe):
        print("找不到 exe:", exe)
        return 1
    workdir = os.path.dirname(exe)
    desktop = os.path.join(os.path.expanduser("~"), "Desktop")
    lnk = os.path.join(desktop, "音频下载器.lnk")

    import pythoncom
    from win32com.shell import shell

    shortcut = pythoncom.CoCreateInstance(
        shell.CLSID_ShellLink, None,
        pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink)
    shortcut.SetPath(exe)
    shortcut.SetWorkingDirectory(workdir)
    shortcut.SetIconLocation(exe, 0)
    shortcut.SetDescription("本地音频下载器 - YouTube/B站/网易云/抖音 转 MP3")
    persist = shortcut.QueryInterface(pythoncom.IID_IPersistFile)
    persist.Save(lnk, 0)

    if os.path.exists(lnk):
        print("创建成功:", lnk)
        print("大小:", os.path.getsize(lnk), "字节")
        return 0
    print("创建失败")
    return 1


if __name__ == "__main__":
    sys.exit(main())

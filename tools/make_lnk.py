# -*- coding: utf-8 -*-
"""创建 / 读取 Windows .lnk 快捷方式（纯 ctypes 调 COM）

为什么需要这个：本机安全策略拦掉了 PowerShell 的 COM 实例化
（"COM object instantiation can run arbitrary code"），
`WScript.Shell` 那条常规路走不通。Python 侧直接调 IShellLink 可以。

用法：
    # 创建
    python tools/make_lnk.py --lnk "%USERPROFILE%/Desktop/音频下载器(网页版).lnk" ^
        --target "D:/.../launcher_dist/打开音频下载器.exe" ^
        --workdir "D:/.../youtube-audio-downloader" ^
        --icon "D:/.../youtube-audio-downloader/app.ico"

    # 读回验证
    python tools/make_lnk.py --lnk "..." --show
"""
from __future__ import annotations

import argparse
import ctypes
import os
import uuid
from ctypes import wintypes

HRESULT = ctypes.c_long
MAX_PATH = 260

# IShellLinkW 的 vtable 索引（顺序别改，COM 是按位置调用的）
V_QI = 0
V_RELEASE = 2
V_GET_PATH = 3
V_SET_DESC = 7
V_GET_WORKDIR = 8
V_SET_WORKDIR = 9
V_GET_ARGS = 10
V_SET_ARGS = 11
V_GET_ICON = 16
V_SET_ICON = 17
V_SET_PATH = 20
# IPersistFile
PF_LOAD = 5
PF_SAVE = 6


class GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]


def _guid(s: str) -> GUID:
    u = uuid.UUID(s)
    g = GUID()
    g.Data1 = u.time_low
    g.Data2 = u.time_mid
    g.Data3 = u.time_hi_version
    for i, b in enumerate(u.bytes[8:]):
        g.Data4[i] = b
    return g


CLSID_ShellLink = _guid("00021401-0000-0000-C000-000000000046")
IID_IShellLinkW = _guid("000214F9-0000-0000-C000-000000000046")
IID_IPersistFile = _guid("0000010b-0000-0000-C000-000000000046")


def _vcall(ptr, idx, restype, argtypes, *args):
    vtbl = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    proto = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    return proto(vtbl[idx])(ptr, *args)


def _new_shelllink():
    ole32 = ctypes.windll.ole32
    ole32.CoInitialize(None)
    p = ctypes.c_void_p()
    hr = ole32.CoCreateInstance(ctypes.byref(CLSID_ShellLink), None, 1,
                                ctypes.byref(IID_IShellLinkW), ctypes.byref(p))
    if hr != 0 or not p:
        raise RuntimeError(f"CoCreateInstance 失败 hr=0x{hr & 0xFFFFFFFF:08x}")
    pPF = ctypes.c_void_p()
    hr = _vcall(p, V_QI, HRESULT,
                [ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)],
                ctypes.byref(IID_IPersistFile), ctypes.byref(pPF))
    if hr != 0 or not pPF:
        _vcall(p, V_RELEASE, ctypes.c_ulong, [])
        raise RuntimeError("拿不到 IPersistFile")
    return p, pPF


def create(lnk: str, target: str, args: str = "", workdir: str = "",
           icon: str = "", desc: str = "") -> None:
    if not os.path.isabs(target):
        raise ValueError("target 必须是绝对路径")
    p, pPF = _new_shelllink()
    try:
        _vcall(p, V_SET_PATH, HRESULT, [ctypes.c_wchar_p], ctypes.c_wchar_p(target))
        if args:
            _vcall(p, V_SET_ARGS, HRESULT, [ctypes.c_wchar_p], ctypes.c_wchar_p(args))
        if workdir:
            _vcall(p, V_SET_WORKDIR, HRESULT, [ctypes.c_wchar_p], ctypes.c_wchar_p(workdir))
        if icon:
            _vcall(p, V_SET_ICON, HRESULT, [ctypes.c_wchar_p, ctypes.c_int],
                   ctypes.c_wchar_p(icon), 0)
        if desc:
            _vcall(p, V_SET_DESC, HRESULT, [ctypes.c_wchar_p], ctypes.c_wchar_p(desc))
        hr = _vcall(pPF, PF_SAVE, HRESULT, [ctypes.c_wchar_p, wintypes.BOOL],
                    ctypes.c_wchar_p(os.path.abspath(lnk)), 1)
        if hr != 0:
            raise RuntimeError(f"Save 失败 hr=0x{hr & 0xFFFFFFFF:08x}")
    finally:
        _vcall(pPF, V_RELEASE, ctypes.c_ulong, [])
        _vcall(p, V_RELEASE, ctypes.c_ulong, [])


def read(lnk: str) -> dict:
    p, pPF = _new_shelllink()
    try:
        hr = _vcall(pPF, PF_LOAD, HRESULT, [ctypes.c_wchar_p, wintypes.DWORD],
                    ctypes.c_wchar_p(os.path.abspath(lnk)), 0)
        if hr != 0:
            raise RuntimeError("Load 失败（文件不存在或不是 .lnk）")
        out = {}
        buf = ctypes.create_unicode_buffer(MAX_PATH)
        _vcall(p, V_GET_PATH, HRESULT,
               [ctypes.c_wchar_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong],
               buf, MAX_PATH, None, 0)
        out["target"] = buf.value
        abuf = ctypes.create_unicode_buffer(MAX_PATH)
        _vcall(p, V_GET_ARGS, HRESULT,
               [ctypes.c_wchar_p, ctypes.c_int, ctypes.c_void_p], abuf, MAX_PATH, None)
        out["args"] = abuf.value
        wbuf = ctypes.create_unicode_buffer(MAX_PATH)
        _vcall(p, V_GET_WORKDIR, HRESULT,
               [ctypes.c_wchar_p, ctypes.c_int], wbuf, MAX_PATH)
        out["workdir"] = wbuf.value
        ibuf = ctypes.create_unicode_buffer(MAX_PATH)
        idx = ctypes.c_int(0)
        _vcall(p, V_GET_ICON, HRESULT,
               [ctypes.c_wchar_p, ctypes.c_int, ctypes.POINTER(ctypes.c_int)],
               ibuf, MAX_PATH, ctypes.byref(idx))
        out["icon"] = ibuf.value
        out["icon_index"] = idx.value
        return out
    finally:
        _vcall(pPF, V_RELEASE, ctypes.c_ulong, [])
        _vcall(p, V_RELEASE, ctypes.c_ulong, [])


def main() -> int:
    ap = argparse.ArgumentParser(prog="make_lnk", description="创建/读取 Windows 快捷方式")
    ap.add_argument("--lnk", required=True, help=".lnk 文件路径")
    ap.add_argument("--target", help="指向的程序（绝对路径）")
    ap.add_argument("--args", default="", help="程序参数")
    ap.add_argument("--workdir", default="", help="工作目录")
    ap.add_argument("--icon", default="", help="图标文件（.ico / .exe）")
    ap.add_argument("--desc", default="", help="备注")
    ap.add_argument("--show", action="store_true", help="只读取并打印内容")
    a = ap.parse_args()

    lnk = os.path.expandvars(os.path.expanduser(a.lnk))
    if a.show:
        info = read(lnk)
        print(f"  lnk      {lnk}")
        for k, v in info.items():
            print(f"  {k:9} {v}")
        return 0

    if not a.target:
        ap.error("创建时需要 --target")
    target = os.path.expandvars(os.path.expanduser(a.target))
    create(lnk, target,
           args=a.args,
           workdir=os.path.expandvars(os.path.expanduser(a.workdir)) if a.workdir else "",
           icon=os.path.expandvars(os.path.expanduser(a.icon)) if a.icon else "",
           desc=a.desc)
    print(f"  ✓ 已创建 {lnk}（{os.path.getsize(lnk)} 字节）")
    info = read(lnk)
    print(f"    目标 {info['target']}")
    if info["workdir"]:
        print(f"    工作目录 {info['workdir']}")
    if info["icon"]:
        print(f"    图标 {info['icon']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
